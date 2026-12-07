# -*- coding: utf-8 -*-
"""本地播放服务：把 B站直链代理给页面里的原生 <video>。

为什么需要它：
  B站嵌入播放器是跨域的黑盒——倍速、清晰度、跳转都在它手里，
  页面既改不了也读不到播放状态。走本地代理拿到 mp4 后，
  seek / 倍速 / 播放进度全部归页面自己控制。

跑起来之后，watch/*.html 会自动切到「本地播放器」模式；
没跑着就退回 B站 iframe，不影响打开页面。

    python serve_player.py          # 默认 8752
    python serve_player.py 8760
"""
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"
PORT = 8752

_cache = {}          # (bvid, cid, qn) -> (url, expire_ts)
_lock = threading.Lock()


def playurl(bvid, cid, qn=64):
    """取 mp4 单文件直链（durl），带缓存；qn 拿不到就往下降。"""
    key = (bvid, cid, qn)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[1] - time.time() > 180:
            return hit[0]
    for q in ([qn, 32, 16] if qn > 16 else [qn]):
        api = ("https://api.bilibili.com/x/player/playurl"
               f"?bvid={bvid}&cid={cid}&fnval=1&qn={q}")
        req = urllib.request.Request(api, headers={"Referer": REFERER, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            print("  playurl 请求失败 %s: %s" % (bvid, e), flush=True)
            continue
        if d.get("code") != 0 or not (d.get("data") or {}).get("durl"):
            continue
        data = d["data"]
        url = data["durl"][0]["url"]
        m = re.search(r"[?&]deadline=(\d+)", url)
        expire = int(m.group(1)) if m else time.time() + 600
        with _lock:
            _cache[key] = (url, expire)
        print("  直链 %s cid=%s 画质=%s 时长=%ds" % (
            bvid, cid, data.get("quality"), data["timelength"] // 1000), flush=True)
        return url
    raise RuntimeError("取不到可播放的直链")


def audiourl(bvid, cid):
    """取纯音频 DASH 流（m4a）。听写只要声音，没必要拉整条视频。

    用 fnval=16 才会返回 dash 结构；视频流动辄 1000+ kbps，
    音频流通常一百多 kbps，边听边改时省流量也起播更快。
    """
    key = ("audio", bvid, cid)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[1] - time.time() > 180:
            return hit[0]
    api = ("https://api.bilibili.com/x/player/playurl"
           f"?bvid={bvid}&cid={cid}&fnval=16&fourk=0")
    req = urllib.request.Request(api, headers={"Referer": REFERER, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("code") != 0:
        raise RuntimeError("playurl 返回 %s" % d.get("message"))
    audio = ((d.get("data") or {}).get("dash") or {}).get("audio") or []
    if not audio:
        raise RuntimeError("没有音频流")
    best = max(audio, key=lambda a: a.get("bandwidth") or 0)
    url = best.get("baseUrl") or best.get("base_url")
    m = re.search(r"[?&]deadline=(\d+)", url)
    expire = int(m.group(1)) if m else time.time() + 600
    with _lock:
        _cache[key] = (url, expire)
    print("  音频 %s cid=%s %dkbps" % (bvid, cid, (best.get("bandwidth") or 0) // 1000), flush=True)
    return url


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass        # 客户端中途断开不必打堆栈


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)

        if u.path == "/ping":
            body = b'{"ok":true}'
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if u.path == "/v":
            bvid = q.get("bvid", [""])[0]
            cid = q.get("cid", [""])[0]
            qn = int(q.get("qn", ["64"])[0] or 64)
            if not bvid or not cid:
                self.send_error(400, "缺少 bvid / cid")
                return
            try:
                src = playurl(bvid, cid, qn)
            except Exception as e:
                self.send_error(502, str(e))
                return
            self.proxy(src, "video/mp4")
            return

        if u.path == "/a":
            bvid = q.get("bvid", [""])[0]
            cid = q.get("cid", [""])[0]
            if not bvid or not cid:
                self.send_error(400, "缺少 bvid / cid")
                return
            try:
                src = audiourl(bvid, cid)
            except Exception as e:
                self.send_error(502, str(e))
                return
            self.proxy(src, "audio/mp4")
            return

        self.send_error(404)

    def proxy(self, src, ctype="video/mp4"):
        """转发媒体流，补 Referer 过防盗链，透传 Range 支持随意拖动。"""
        hdrs = {"Referer": REFERER, "User-Agent": UA, "Accept": "*/*"}
        rng = self.headers.get("Range")
        if rng:
            hdrs["Range"] = rng
        req = urllib.request.Request(src, headers=hdrs)
        try:
            r = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as e:
            print("  上游 %s" % e.code, flush=True)
            self.send_error(e.code, "上游拒绝")
            return
        except Exception as e:
            self.send_error(502, str(e))
            return

        self.send_response(206 if r.status == 206 else 200)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        for k in ("Content-Length", "Content-Range"):
            v = r.headers.get(k)
            if v:
                self.send_header(k, v)
        self.end_headers()
        try:
            while True:
                chunk = r.read(131072)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except OSError:
            pass        # 拖动进度条时浏览器会主动断开旧请求，正常
        finally:
            r.close()


def main():
    global PORT
    if len(sys.argv) > 1:
        PORT = int(sys.argv[1])
    srv = Server(("127.0.0.1", PORT), Handler)
    print("本地播放服务已启动：http://127.0.0.1:%d/ping" % PORT, flush=True)
    print("对照页会自动检测到它，用原生播放器播放。关掉这个窗口即停止。", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
