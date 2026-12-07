# -*- coding: utf-8 -*-
"""B站稿件：取元数据 / 播放直链 / 热门评论 / UP 主视频列表。

用法：
    python 10_bili.py --bvid BV1B7Mh66EDi --meta-only
    python 10_bili.py --bvid BV1B7Mh66EDi --out meta.json
    python 10_bili.py --url "https://www.bilibili.com/video/BV1B7Mh66EDi/" --out meta.json
    python 10_bili.py --bvid BV... --comments 20
    python bili_client.py --space <mid> --keyword <系列名> --out list.json
"""
from __future__ import annotations


# ── 原来在 _common.py 里的三个小工具，内联进来省掉一层依赖 ──────────
def setup_stdout() -> None:
    """Windows 控制台默认 GBK，中文日志会炸。强制 UTF-8。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def log(msg: str) -> None:
    print(msg, flush=True)


def fmt_time(sec: float, sep: str = ":") -> str:
    """秒 -> 时分秒。不足一小时只出分秒。"""
    sec = int(round(float(sec or 0)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return ("%d%s%02d%s%02d" % (h, sep, m, sep, s)) if h else ("%02d%s%02d" % (m, sep, s))


import argparse
import hashlib
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# wbi 混淆表（B站前端固定值）
MIXIN = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
         33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
         26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
         20, 34, 44, 52]


def parse_bvid(text: str) -> str:
    m = re.search(r"(BV[0-9A-Za-z]{10})", text or "")
    if not m:
        raise SystemExit("没找到 BV 号：%s" % text)
    return m.group(1)


class Bili:
    def __init__(self, cookie_file: str | None = None):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
        spi = self.s.get("https://api.bilibili.com/x/frontend/finger/spi", timeout=20).json()
        data = spi.get("data") or {}
        if data.get("b_3"):
            self.s.cookies.set("buvid3", data["b_3"], domain=".bilibili.com")
        if data.get("b_4"):
            self.s.cookies.set("buvid4", data["b_4"], domain=".bilibili.com")
        if cookie_file and Path(cookie_file).exists():
            raw = Path(cookie_file).read_text(encoding="utf-8").strip()
            for part in re.split(r"[;\n]", raw):
                if "=" in part:
                    k, v = part.split("=", 1)
                    self.s.cookies.set(k.strip(), v.strip(), domain=".bilibili.com")
        # 先访问一次首页把 b_nut 等风控 cookie 补齐，否则接口容易 412
        try:
            self.s.get("https://www.bilibili.com/", timeout=20)
        except Exception:
            pass
        self._mixin_key = None

    def _wbi_key(self) -> str:
        if self._mixin_key:
            return self._mixin_key
        nav = self.s.get("https://api.bilibili.com/x/web-interface/nav", timeout=20).json()
        img = (nav.get("data") or {}).get("wbi_img") or {}
        raw = ""
        for k in ("img_url", "sub_url"):
            u = img.get(k, "")
            raw += u.rsplit("/", 1)[-1].split(".")[0]
        self._mixin_key = "".join(raw[i] for i in MIXIN if i < len(raw))[:32]
        return self._mixin_key

    def sign(self, params: dict) -> str:
        p = dict(params)
        p["wts"] = int(time.time())
        p = {k: str(v) for k, v in sorted(p.items())}
        clean = {k: "".join(ch for ch in v if ch not in "!'()*") for k, v in p.items()}
        q = urllib.parse.urlencode(clean)
        p["w_rid"] = hashlib.md5((q + self._wbi_key()).encode()).hexdigest()
        return urllib.parse.urlencode(p)

    def get(self, url: str, params: dict | None = None, signed: bool = False) -> dict:
        if signed:
            full = url + "?" + self.sign(params or {})
        else:
            full = url if not params else url + "?" + urllib.parse.urlencode(params)
        for attempt in (1, 2):
            r = self.s.get(full, timeout=25)
            if r.status_code == 200 and "json" in (r.headers.get("content-type") or ""):
                return r.json()
            if r.status_code == 412 and attempt == 1:
                # 风控了：补一次首页再试
                self.s.get("https://www.bilibili.com/", timeout=20)
                time.sleep(1.5)
                continue
            raise SystemExit("接口返回异常：HTTP %s %s" % (r.status_code, r.text[:120]))
        return {}

    # ---- 具体接口 ----
    def view(self, bvid: str) -> dict:
        # 关键：Referer 必须是稿件页，只给站内首页会被 412 风控拦掉
        self.s.headers["Referer"] = "https://www.bilibili.com/video/%s/" % bvid
        d = self.get("https://api.bilibili.com/x/web-interface/view", {"bvid": bvid})
        if d.get("code") != 0:
            raise SystemExit("取稿件信息失败：%s %s" % (d.get("code"), d.get("message")))
        return d["data"]

    def playurl(self, bvid: str, cid: int, qn: int = 16) -> dict:
        p = {"bvid": bvid, "cid": cid, "qn": qn, "fnval": 0, "fnver": 0,
             "fourk": 0, "platform": "html5", "high_quality": 1}
        d = self.get("https://api.bilibili.com/x/player/wbi/playurl", p, signed=True)
        if d.get("code") != 0:
            raise SystemExit("取播放地址失败：%s %s" % (d.get("code"), d.get("message")))
        return d["data"]

    def dash(self, bvid: str, cid: int, qn: int = 80, duration: float = 0) -> dict:
        """取 DASH 流：音视频分开，音频只有几十 MB，看内容时不用下整片。"""
        p = {"bvid": bvid, "cid": cid, "fnval": 4048, "fnver": 0, "qn": qn,
             "fourk": 1, "platform": "pc"}
        d = self.get("https://api.bilibili.com/x/player/wbi/playurl", p, signed=True)
        if d.get("code") != 0:
            raise SystemExit("取 DASH 流失败：%s %s" % (d.get("code"), d.get("message")))
        dash = (d.get("data") or {}).get("dash") or {}
        audios, videos = dash.get("audio") or [], dash.get("video") or []
        if not audios and not videos:
            raise SystemExit("这个稿件没有 DASH 流（可能是番剧/付费内容）")

        def pack(x, kind):
            bw = x.get("bandwidth") or 0
            item = {
                "kind": kind,
                "id": x.get("id"),
                "codec": x.get("codecs"),
                "bandwidth": bw,
                "size_est": int(bw * duration / 8) if duration else None,
                "width": x.get("width"),
                "height": x.get("height"),
                "url": x.get("baseUrl"),
                "backup": (x.get("backupUrl") or [])[:2],
            }
            return item

        audio = pack(max(audios, key=lambda a: a.get("bandwidth") or 0), "audio") if audios else None
        video = pack(max(videos, key=lambda v: v.get("bandwidth") or 0), "video") if videos else None
        return {"audio": audio, "video": video,
                "note": "直链约 2 小时失效；请求必须带 Referer"}

    def replies(self, aid: int, ps: int = 20) -> dict:
        return self.get("https://api.bilibili.com/x/v2/reply",
                        {"type": 1, "oid": aid, "sort": 2, "ps": ps, "pn": 1})

    def space_videos(self, mid: int, keyword: str = "", pages: int = 6) -> list:
        out, seen = [], set()
        for pn in range(1, pages + 1):
            p = {"mid": mid, "ps": 30, "pn": pn, "order": "pubdate", "keyword": keyword}
            d = self.get("https://api.bilibili.com/x/space/wbi/arc/search", p, signed=True)
            if d.get("code") != 0:
                break
            vlist = ((d.get("data") or {}).get("list") or {}).get("vlist") or []
            if not vlist:
                break
            for v in vlist:
                if v["bvid"] in seen:
                    continue
                seen.add(v["bvid"])
                out.append({
                    "bvid": v["bvid"],
                    "title": v["title"],
                    "pubdate": time.strftime("%Y-%m-%d %H:%M", time.localtime(v["created"])),
                    "length": v.get("length", ""),
                    "play": v.get("play", 0),
                    "url": "https://www.bilibili.com/video/%s/" % v["bvid"],
                })
            time.sleep(0.4)
        return out


def build_meta(b: Bili, bvid: str) -> dict:
    v = b.view(bvid)
    dim = v.get("dimension") or {}
    return {
        "bvid": bvid,
        "aid": v["aid"],
        "cid": v["cid"],
        "title": v["title"],
        "desc": v.get("desc", ""),
        "pubdate": time.strftime("%Y-%m-%d %H:%M", time.localtime(v["pubdate"])),
        "duration": v.get("duration", 0),
        "duration_text": fmt_time(v.get("duration", 0)),
        "owner": {"mid": v["owner"]["mid"], "name": v["owner"]["name"]},
        "stat": {k: v["stat"].get(k) for k in ("view", "danmaku", "reply", "favorite", "coin", "share", "like")},
        "pages": len(v.get("pages") or []),
        "dimension": {"width": dim.get("width"), "height": dim.get("height"), "rotate": dim.get("rotate", 0)},
        "portrait": bool(dim.get("height") and dim.get("width") and dim["height"] > dim["width"]),
    }


def main() -> int:
    setup_stdout()
    ap = argparse.ArgumentParser(description="B站稿件元数据 / 直链 / 评论 / UP主列表")
    ap.add_argument("--bvid", help="BV 号")
    ap.add_argument("--url", help="稿件链接（可替代 --bvid）")
    ap.add_argument("--meta-only", action="store_true", help="只打印元数据")
    ap.add_argument("--out", help="把完整结果写成 JSON")
    ap.add_argument("--dash", action="store_true", help="取 DASH 音视频分流直链（音频小得多）")
    ap.add_argument("--comments", type=int, default=0, help="顺带抓多少条热门评论")
    ap.add_argument("--space", type=int, help="改为抓某个 UP 主的视频列表（mid）")
    ap.add_argument("--keyword", default="", help="配合 --space 过滤标题关键词")
    ap.add_argument("--pages", type=int, default=6, help="配合 --space，最多翻几页")
    ap.add_argument("--quality", type=int, default=16, help="qn：16=360p 32=480p 64=720p 80=1080p")
    ap.add_argument("--cookie-file", help="需要更高画质时，放 SESSDATA 等 cookie 的文本文件")
    args = ap.parse_args()

    b = Bili(args.cookie_file)

    if args.space:
        lst = b.space_videos(args.space, args.keyword, args.pages)
        log("抓到 %d 条" % len(lst))
        for v in lst[:20]:
            log("  %s  %s  %s  %s" % (v["pubdate"], v["length"], v["bvid"], v["title"]))
        if args.out:
            Path(args.out).write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")
            log("已写入 %s" % args.out)
        return 0

    if not (args.bvid or args.url):
        ap.error("要给 --bvid 或 --url")
    bvid = args.bvid or parse_bvid(args.url)
    meta = build_meta(b, bvid)

    log("《%s》" % meta["title"])
    log("  %s ｜ %s ｜ %s" % (bvid, meta["duration_text"], "竖屏" if meta["portrait"] else "横屏"))
    log("  UP：%s（mid %s）｜ 发布 %s" % (meta["owner"]["name"], meta["owner"]["mid"], meta["pubdate"]))
    st = meta["stat"]
    log("  播放 %s ｜ 弹幕 %s ｜ 评论 %s" % (st["view"], st["danmaku"], st["reply"]))
    log("  简介：%s" % (meta["desc"][:160].replace("\n", " ") or "（空）"))

    result = {"meta": meta}
    if not args.meta_only:
        data = b.playurl(bvid, meta["cid"], args.quality)
        durl = data.get("durl") or []
        log("  直链：画质 qn=%s ｜ 体积 %.1f MB ｜ 分段 %d" % (
            data.get("quality"), sum(d.get("size", 0) for d in durl) / 1048576, len(durl)))
        result["playurl"] = {
            "quality": data.get("quality"),
            "accept": data.get("accept_description"),
            "durl": [{"url": d["url"], "size": d["size"], "length": d.get("length")} for d in durl],
            "referer": "https://www.bilibili.com/video/%s/" % bvid,
            "ua": UA,
        }

    if args.dash:
        dd = b.dash(bvid, meta["cid"], 80, meta["duration"])
        if dd.get("audio"):
            a = dd["audio"]
            log("  音频流 %s ｜ %.0f kbps ｜ 约 %.1f MB" % (
                a["id"], a["bandwidth"] / 1000, (a["size_est"] or 0) / 1048576))
        if dd.get("video"):
            vd = dd["video"]
            log("  视频流 %s ｜ %dx%d ｜ %.0f kbps ｜ 约 %.1f MB" % (
                vd["id"], vd["width"], vd["height"], vd["bandwidth"] / 1000, (vd["size_est"] or 0) / 1048576))
        log("  提示：%s" % dd["note"])
        result["dash"] = dd

    if args.comments:
        rep = b.replies(meta["aid"], args.comments)
        replies = ((rep.get("data") or {}).get("replies") or [])[: args.comments]
        log("  评论 %d 条" % len(replies))
        for c in replies:
            log("    [赞%s] %s" % (c["like"], c["content"]["message"][:100].replace("\n", " ")))
        result["comments"] = [{"like": c["like"], "ctime": c["ctime"], "text": c["content"]["message"]} for c in replies]

    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        log("已写入 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
