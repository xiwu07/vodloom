# -*- coding: utf-8 -*-
"""用 HTTP 打开这套页面（比 file:// 靠谱：相对路径、图片、iframe 都是同源的）。

为什么不能直接双击 html：
  - `file://` 下 watch 页的 iframe 拿不到 B站播放器，且部分浏览器的
    「来源」判定更严，容易直接报「已阻止此内容」；
  - 本地播放器（serve_player.py 8752）和页面不同源时，虽然加了 CORS，
    但 `file://` 的 Origin 是 null，某些版本的 Chrome 会拒绝。

    python serve_site.py            # 默认 8800
    python serve_site.py 8930
"""
import functools
import hmac
import http.server
import json
import os
import re
import socketserver
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _arg_port(argv):
    """第一个纯数字参数当端口。

    原来是 int(sys.argv[1])，于是 `serve_site.py --local` 会 int("--local") 直接
    ValueError——加参数的那天就会踩，只是没人加过参数。
    """
    for a in argv[1:]:
        if a.isdigit():
            return int(a)
    return 8800


PORT = _arg_port(sys.argv)
# 对外的 key。设了它，非回环请求必须带 Authorization: Bearer <key>；
# 不设，则只认回环——即使绑了 0.0.0.0，局域网也只能看页面、调不动数据接口。
TOKEN = os.environ.get("DIGEST_TOKEN", "").strip()

# 首页文件名接配置：换源时四个页面会改名，这里写死就会 302 到一个不存在的文件。
from config import CFG
HOME = CFG["files"]["index"]
# 全文检索索引（make_page.py 产出）。服务端读它，不下发给浏览器。
INDEX_PATH = ROOT / "data" / "search_index.json"


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        p = self.path.split("?")[0]
        # 数据接口先过鉴权。页面本身不拦——手机连着 WiFi 翻页面不该被 key 挡住，
        # 但 /api/* 和 /mcp 能一次把全部转写捞走，必须拦。
        if (p.startswith("/api/") or p == "/mcp") and not self._authorized():
            return self._unauthorized()
        # 浏览器总会来要 favicon；给个 204 省得日志里挂一串 404
        if p == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        # 任务看板的数据口。只读，探测失败也回 200（带 ok:false），
        # 让页面能把「探测失败」画出来，而不是卡在转圈。
        if p == "/api/board":
            return self._api_board()
        if p == "/api/search":
            return self._api_search()
        if p == "/api/segs":
            return self._api_segs()
        # MCP 客户端会先发 GET 想建 SSE 流。本项目只做 POST + JSON 响应，
        # 明确回 405 并给出 Allow，别让它以为端点不存在。
        if p == "/mcp":
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.end_headers()
            return
        # 根路径原来是 SimpleHTTPRequestHandler 的目录列表——一堆 .py 和 wav 文件名，
        # 打开来完全不像个网页。直接跳到主索引，这个端口只服务这一套页面。
        if p == "/":
            self.send_response(302)
            self.send_header("Location", "/" + urllib.parse.quote(HOME))
            self.end_headers()
            return
        super().do_GET()

    def end_headers(self):
        # 原来是整站 no-store——图片、css、js 也跟着不缓存，于是每次刷新
        # 都要把 204 张缩略图重新走一遍 HTTP（本地也要 60-80ms 一张，
        # 首屏灰块要等三秒多）。
        # 现在按类型分：页面和检索索引不缓存（改完立刻生效），
        # 静态资源按 mtime 带 ETag 长缓存（第二次打开是内存命中）。
        p = self.path.split("?")[0].lower()
        # /api/ 下的响应必须显式 no-store：下面那条 else 分支会把任何不以
        # .json 结尾的路径设成 max-age=86400，接口一旦被浏览器缓存一天，
        # 看板就会一直显示打开那一刻的进度，而且刷新也不动——查起来极费劲。
        if p.startswith("/api/") or p == "/mcp":
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        elif p.endswith((".html", ".htm", ".json")) or p == "/":
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    # ── 写接口：逐句对照页双击改错字，直接改 transcripts/*.json ──────
    # 只开这一个口子，且只认 transcripts/<date>_<bvid>.json 这一个形状的路径。
    # date 和 bvid 都跑正则卡死，别让请求体拼出 ../ 跑到别处去。
    def do_POST(self):
        p = self.path.split("?")[0]
        if (p.startswith("/api/") or p == "/mcp") and not self._authorized():
            return self._unauthorized()
        if p == "/api/seg":
            return self._api_seg()
        if p == "/api/rebuild":
            return self._api_rebuild()
        if p == "/api/feedback":
            return self._api_feedback()
        if p == "/mcp":
            return self._mcp()
        self.send_error(404, "只有 /api/seg、/api/rebuild、/api/feedback、/mcp")

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ── 鉴权：回环一律放行，外部必须有 DIGEST_TOKEN ────────────────
    # 分级是刻意的两层：
    #   · 页面（几 MB 的静态 HTML）不拦——手机连同一个 WiFi 翻页面不该被 key 挡住；
    #   · 数据接口（/api/* 与 /mcp）拦——那里能一次把全部转写捞走，
    #     还有 site_rebuild 这种会重写页面和 Word 的。
    # 所以「绑 0.0.0.0 但没设 TOKEN」的实际效果 = 局域网只能看页面，调不动接口。
    def _authorized(self):
        if self.client_address[0] in ("127.0.0.1", "::1"):
            return True
        if not TOKEN:
            return False
        auth = self.headers.get("Authorization") or ""
        got = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not got:                      # 浏览器里直接点链接的场景，允许 ?key=
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got = (qs.get("key") or [""])[0]
        # 定长比较：普通 == 会在第一个不同的字节停下，长度和前缀都能被时序探出来
        return hmac.compare_digest(got, TOKEN)

    def _unauthorized(self):
        body = json.dumps({"ok": False, "err": "需要 key：Authorization: Bearer <DIGEST_TOKEN>"},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Bearer realm="transcript-site"')
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ── MCP 接口：JSON-RPC 2.0 over POST /mcp ────────────────────
    # 只做协议适配，取数一律回落到本站已有 /api/：那边已经把 22 MB 检索索引、
    # classify.json 的 mtime 重载、云端粗稿的取舍、跨 P 时间换算都做对了。
    # 在这里复制一份判据，两个口迟早给出不一样的答案。
    def _mcp(self):
        import mcp_site
        n = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._json(400, {"jsonrpc": "2.0", "id": None,
                                    "error": {"code": -32700,
                                              "message": "请求体不是合法 JSON"}})
        base = "http://127.0.0.1:%d" % self.server.server_address[1]
        # 批量请求：逐条处理，通知（无 id）不产生响应帧
        if isinstance(payload, list):
            out = [r for r in (mcp_site.handle(x, base) for x in payload) if r]
            if not out:
                self.send_response(202)
                self.end_headers()
                return
            return self._json(200, out)
        resp = mcp_site.handle(payload, base)
        if resp is None:
            # 通知/响应帧：规范要求 202 且无体，回 JSON 会让客户端以为是结果
            self.send_response(202)
            self.end_headers()
            return
        return self._json(200, resp)

    # 任务看板的数据：交给 task_probe 现场算，不落盘。
    # 探针本身约 0.7 秒（扫 175 个目录 + 读日志尾），前端 3 秒轮询一次，
    # 加 2.5 秒缓存——不重复算，也不会让数据看起来比实际旧太多。
    _board_cache = {"t": 0.0, "v": None}

    def _api_board(self):
        import time as _t
        now = _t.time()
        cls = self.__class__
        # 缓存 8 秒：探针要读几十个日志尾和 175 个 .done，实测 1.3 秒。
        # 页面 3 秒轮询一次，缓存太短等于每两次就整算一遍。
        if cls._board_cache["v"] is not None and now - cls._board_cache["t"] < 8:
            return self._json(200, cls._board_cache["v"])
        try:
            from task_probe import probe
            _t0 = _t.time()
            data = probe()
            # 探针本身耗时写进日志：这页打开要等十几秒时，先分清是探针慢还是传输慢
            print("[board] probe %.2fs, %d 字节" %
                  (_t.time() - _t0, len(json.dumps(data, ensure_ascii=False))), flush=True)
            data["ok"] = True
        except Exception as e:
            # 探针挂了不该让整页变白：把异常原文带回去，页面上直接显示
            return self._json(200, {"ok": False, "err": "%s: %s" % (type(e).__name__, e)})
        cls._board_cache = {"t": now, "v": data}
        return self._json(200, data)

    # 全文检索：索引 22 MB / 50 万句，塞给浏览器下载一遍是几秒的首屏代价，
    # 而且每次搜索都要在前端遍历一遍。放到这里做——一份索引留在进程内存里
    # （首次查询时载入，约 0.6 秒），之后每次查询 0.1 秒量级。
    _search_cache = {"rows": None, "t": 0.0}

    def _api_search(self):
        import time as _t
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        q = (qs.get("q") or [""])[0].strip().lower()
        if not q:
            return self._json(200, {"ok": True, "n": 0, "items": []})
        cls = self.__class__
        try:
            # 索引被重建后要重新载入：比 mtime，不一致就丢缓存
            idx = INDEX_PATH
            mt = idx.stat().st_mtime if idx.exists() else 0
            if cls._search_cache["rows"] is None or cls._search_cache["t"] != mt:
                raw = json.loads(idx.read_text(encoding="utf-8"))
                rows = []
                for ep in raw:
                    d, b = ep.get("d", ""), ep.get("b", "")
                    n, u, p = ep.get("n"), ep.get("u", ""), ep.get("p") or []
                    w, k = ep.get("w", 0), ep.get("k", 0)
                    for s, txt in ep.get("s", []):
                        rows.append((d, b, n, u, p, w, k, s, txt.lower(), txt))
                cls._search_cache = {"rows": rows, "t": mt}
        except Exception as e:
            return self._json(200, {"ok": False, "err": "%s: %s" % (type(e).__name__, e)})

        toks = q.split()
        hits = []
        for d, b, n, u, p, w, k, s, low, txt in cls._search_cache["rows"]:
            if all(t in low for t in toks):
                hits.append({"d": d, "b": b, "n": n, "u": u, "p": p, "w": w, "k": k,
                             "t": s, "x": txt})
        total = len(hits)
        # 新的在前；同一期内后来先说的在前（和原来前端那两趟 sort 一致）
        hits.sort(key=lambda h: (h["d"], h["t"]), reverse=True)
        hits = hits[:300]
        # 顺手把「累计秒」换算成「第几P + P内秒」：两个页面都要这个数去跳 B 站，
        # 各自实现一遍 page_map 迟早会算错一头。
        from page_map import to_player
        for h in hits:
            doc = {"pages": [{"page": a, "duration": b} for a, b in (h.get("p") or [])]}
            pp, pt = to_player(doc, h["t"])
            h["pp"], h["pt"] = pp, pt
        # 一次只回前 300 条：再多也没人翻，传输反而变慢
        return self._json(200, {"ok": True, "n": total,
                                "items": hits, "more": max(0, total - 300)})

    # 单条的完整句子：双轨页的抽屉要点开某一期才需要，
    # 175 条全量塞进 site_data.json 是 19 MB，每次刷新都白等。
    _segs_cat = {"t": 0.0, "v": None}

    def _api_segs(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        bv = (qs.get("bv") or [""])[0]
        if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bv):
            return self._json(400, {"ok": False, "err": "bvid 格式不对"})
        cls = self.__class__
        try:
            cat_path = ROOT / "classify.json"
            mt = cat_path.stat().st_mtime
            if cls._segs_cat["v"] is None or cls._segs_cat["t"] != mt:
                cls._segs_cat = {"t": mt, "v": json.loads(cat_path.read_text(encoding="utf-8"))}
            info = cls._segs_cat["v"].get(bv)
        except Exception as e:
            return self._json(200, {"ok": False, "err": "%s: %s" % (type(e).__name__, e)})
        if not info:
            return self._json(404, {"ok": False, "err": "没有这个条目"})

        import page_map
        import cloud_split
        from corrections_rules import is_noise
        date = info.get("date", "")
        stem = "%s_%s" % (date, bv)
        local = ROOT / "transcripts" / (stem + ".json")
        kind, segs = "none", []
        if local.exists() and local.with_suffix(".done").exists():
            try:
                raw = json.loads(local.read_text(encoding="utf-8"))
            except Exception:
                raw = []
            segs = [[round(float(x.get("start", 0)), 1), x.get("text", "")]
                    for x in raw if x.get("text") and not is_noise(x.get("text"))]
            kind = "line" if segs else "none"
        if kind == "none":
            segs = [[x["s"], x["t"]] for x in
                    cloud_split.load(ROOT / "transcripts" / "_cloud" / (stem + ".json"))]
            kind = "cloud" if segs else "none"
        segs = page_map.annotate(segs, page_map.load().get(bv), bv)
        return self._json(200, {"ok": True, "kind": kind, "segs": segs})

    def _api_seg(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._json(400, {"ok": False, "err": "请求体不是合法 JSON"})
        date, bvid = str(req.get("date", "")), str(req.get("bvid", ""))
        idx, text = req.get("i"), req.get("t")
        # n = 这一句在页面上是几段原始转写拼起来的。页面的合并逻辑会把
        # 「但是」「所以」这种碎片并进上一句，所以页面第 900 句和文件里
        # 第 900 句并不是同一句。改的时候要把那几段一起合成一条。
        span = req.get("n", 1)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid):
            return self._json(400, {"ok": False, "err": "date / bvid 格式不对"})
        if not isinstance(idx, int) or isinstance(idx, bool) or not isinstance(text, str):
            return self._json(400, {"ok": False, "err": "缺 i（整数）或 t（字符串）"})
        if not isinstance(span, int) or isinstance(span, bool) or span < 1:
            return self._json(400, {"ok": False, "err": "n 必须是 >=1 的整数"})
        text = text.strip()
        if not text:
            return self._json(400, {"ok": False, "err": "不能存成空句"})
        f = ROOT / "transcripts" / ("%s_%s.json" % (date, bvid))
        if not f.exists():
            return self._json(404, {"ok": False, "err": "没有这一期的转写文件"})
        try:
            segs = json.loads(f.read_text(encoding="utf-8"))
            if not 0 <= idx < len(segs) or idx + span > len(segs):
                return self._json(400, {"ok": False, "err": "句子序号越界"})
            old = segs[idx].get("text", "")
            if old == text and span == 1:
                return self._json(200, {"ok": True, "changed": False, "removed": 0})
            segs[idx]["text"] = text
            removed = 0
            if span > 1:
                # 合并后的那句话在时间轴上覆盖到最后一段的结尾
                segs[idx]["end"] = segs[idx + span - 1].get("end", segs[idx].get("end"))
                del segs[idx + 1: idx + span]
                removed = span - 1
            # 直接覆盖原文件，中途被杀就是半个 json。写同目录临时文件再原子替换。
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, f)
        except Exception as e:
            return self._json(500, {"ok": False, "err": "%s: %s" % (type(e).__name__, e)})
        print("改句 %s %s #%d（并 %d 条）：%s" % (date, bvid, idx, span, text[:40]), flush=True)
        return self._json(200, {"ok": True, "changed": True, "old": old, "removed": removed})

    # 改完字，检索索引 / Word / 三张页面还是旧的。跑一遍 sync_all.py 补齐。
    # 十几秒，同步跑完再回包——前端那边显示「重建中」就够了，不用轮询。
    def _api_rebuild(self):
        import subprocess
        try:
            r = subprocess.run([sys.executable, str(ROOT / "sync_all.py")],
                               cwd=str(ROOT), capture_output=True, timeout=900)
        except subprocess.TimeoutExpired:
            return self._json(504, {"ok": False, "err": "重建超时（15 分钟）"})
        except Exception as e:
            return self._json(500, {"ok": False, "err": "%s: %s" % (type(e).__name__, e)})
        if r.returncode != 0:
            tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-4:]
            return self._json(500, {"ok": False, "err": "重建失败：" + " / ".join(tail)})
        print("重建完成（sync_all.py）", flush=True)
        return self._json(200, {"ok": True})

    # 意见箱：落到 logs/feedback.json。没有数据库、没有第三方，收到就是收到。
    # 只收四样东西（类型/正文/联系方式/来源页），正文限 2000 字。
    def _api_feedback(self):
        import time as _t
        now = _t.time()
        # 同一进程里限流：一小时 30 条。本地服务本来就是一个人在点，
        # 这个阈值只用来挡误触和脚本刷。
        self.__class__._fb_times = [t for t in getattr(self.__class__, "_fb_times", [])
                                    if now - t < 3600]
        if len(self.__class__._fb_times) >= 30:
            return self._json(429, {"ok": False, "err": "一小时最多 30 条，过会儿再发"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 64 * 1024:
                return self._json(413, {"ok": False, "err": "内容太长了"})
            req = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._json(400, {"ok": False, "err": "请求体不是合法 JSON"})
        if not isinstance(req, dict):
            return self._json(400, {"ok": False, "err": "请求体必须是对象"})
        kind = str(req.get("kind") or "建议")[:20]
        text = str(req.get("text") or "").strip()
        contact = str(req.get("contact") or "").strip()[:120]
        page = str(req.get("page") or "")[:200]
        if not text:
            return self._json(400, {"ok": False, "err": "正文不能为空"})
        if len(text) > 2000:
            return self._json(400, {"ok": False, "err": "正文超过 2000 字"})
        f = ROOT / "logs" / "feedback.json"
        f.parent.mkdir(exist_ok=True)
        try:
            items = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
            if not isinstance(items, list):
                items = []
        except Exception:
            items = []
        items.append({"t": _t.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind,
                      "text": text, "contact": contact, "page": page})
        items = items[-500:]          # 只留最近 500 条，别让它无限长
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, f)
        self.__class__._fb_times.append(now)
        print("收到意见（%s）：%s" % (kind, text[:40].replace("\n", " ")), flush=True)
        return self._json(200, {"ok": True, "n": len(items)})

    def log_message(self, fmt, *args):
        # 只记错误，别把每个图片请求都刷到日志里
        if str(args[1] if len(args) > 1 else "")[:1] in ("4", "5"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


Handler.extensions_map.update({
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".srt": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    # 没有这一行，下载源码包时是 application/octet-stream，某些浏览器会当二进制打开
    ".zip": "application/zip",
})

class _QuietServer(socketserver.ThreadingTCPServer):
    """只改一处：客户端提前断开不当作错误。

    浏览器刷新、切标签、关页面都会掐断连接，socketserver 在写响应时抛
    ConnectionAbortedError(WinError 10053)，默认会打一整段 traceback。
    那不是服务故障，但会把日志刷满，真正的问题反而被淹掉。
    """
    daemon_threads = True

    def handle_error(self, request, client_address):
        import sys
        if sys.exc_info()[0] in (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    os.chdir(ROOT)
    handler = functools.partial(Handler, directory=str(ROOT))
    # 两个都踩过的坑：
    # 1) 绑 127.0.0.1 时，手机连同一个 WiFi 打开「电脑IP:8800」必然是「无法访问此网站」，
    #    因为服务根本没监听对外网卡；可绑 0.0.0.0 又等于把 175 期转写摊给整个局域网。
    #    默认值应该是安全的那一侧——现在是回环，要给手机看就显式加 --lan。
    # 2) Windows 上 allow_reuse_address=True 会让**第二个进程也能绑同一端口**
    #    （不是排队，是两个都在 LISTENING，请求随机落到其中一个）。
    #    结果就是：旧进程半死不活占着 8800，新起的服务"启动成功"却时好时坏。
    #    Windows 必须关掉它，端口被占就明确报错。
    # 绑哪个地址：默认回环；显式 --lan，或者设了 DIGEST_TOKEN，才对外。
    # 设了 key 就自动对外是刻意的——「设 key」这个动作本身就是「要给别的设备用」的声明，
    # 再让主人记一个 --lan，只会落到「设了 key 却还是连不上」。
    # 反过来 --lan 但没设 key：页面能看，/api/* 与 /mcp 一律 401。
    host = "0.0.0.0" if ("--lan" in sys.argv or TOKEN) else "127.0.0.1"
    if sys.platform != "win32":
        socketserver.TCPServer.allow_reuse_address = True
    try:
        httpd = _QuietServer((host, PORT), handler)
    except OSError as e:
        print("端口 %d 起不来：%s" % (PORT, e), flush=True)
        print("多半是上一个服务还占着。查占用：netstat -ano | findstr :%d" % PORT, flush=True)
        print("杀掉再试：taskkill /PID <上面的PID> /F", flush=True)
        raise SystemExit(1)
    with httpd:
        print("页面服务已启动：http://127.0.0.1:%d/" % PORT, flush=True)
        if TOKEN:
            print("接口 key：已启用（外部请求带 Authorization: Bearer <DIGEST_TOKEN>）", flush=True)
        else:
            print("接口 key：未设置——/api/* 与 /mcp 只认本机，外部一律 401", flush=True)
        if host == "0.0.0.0":
            import socket
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(("223.5.5.5", 80))
                lan = s.getsockname()[0]
                s.close()
                print("手机同 WiFi 用：http://%s:%d/" % (lan, PORT), flush=True)
            except Exception:
                pass
        for label, key in (("主索引", "index"), ("全量清单", "catalog"),
                           ("双轨总览", "site"), ("项目源码", "source")):
            print("%s：http://127.0.0.1:%d/%s"
                  % (label, PORT, urllib.parse.quote(CFG["files"][key])), flush=True)
        httpd.serve_forever()
