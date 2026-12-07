# -*- coding: utf-8 -*-
"""把 B 站 DASH 音频流完整落到本地（支持断点续传、末尾校验）。

为什么要自己下：直接让 ffmpeg 读流地址，CDN 中途断流时 ffmpeg 会「成功」退出，
只留下前 N 分钟的音频，转写出来就是半期内容。这里下载完比对 Content-Range 总长，
不一致就继续续传，直到字节数对齐。

用法：python fetch_audio.py --bvid BV1P5GU63E5S --out transcripts/xxx.m4a
"""
import argparse
import importlib.util
import sys
import time
from pathlib import Path

import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
_HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("bili_client", _HERE / "bili_client.py")
bili = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bili)


def total_size(url, referer):
    h = {"Referer": referer, "User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
        cr = r.headers.get("Content-Range") or ""
        if "/" in cr:
            try:
                return int(cr.rsplit("/", 1)[1])
            except ValueError:
                return 0
        return int(r.headers.get("Content-Length") or 0)


def download(url, dst: Path, referer: str, tries: int = 8) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    expect = 0
    try:
        expect = total_size(url, referer)
    except Exception as e:
        print("取总长失败：%s" % e, flush=True)

    for attempt in range(tries):
        have = dst.stat().st_size if dst.exists() else 0
        if expect and have >= expect:
            break
        h = {"Referer": referer, "User-Agent": "Mozilla/5.0"}
        if have:
            h["Range"] = "bytes=%d-" % have
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
                if r.status == 200 and have:      # 服务端不认 Range，重头来
                    have = 0
                mode = "ab" if have else "wb"
                if mode == "wb":
                    dst.write_bytes(b"")
                with open(dst, mode) as f:
                    while True:
                        chunk = r.read(1 << 18)
                        if not chunk:
                            break
                        f.write(chunk)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            print("  第 %d 次中断：%s" % (attempt + 1, e), flush=True)
            time.sleep(1.5)
            continue
        have = dst.stat().st_size
        if expect and have >= expect:
            break
        print("  已下 %.1f/%.1f MB" % (have / 1048576, (expect or 0) / 1048576), flush=True)

    got = dst.stat().st_size if dst.exists() else 0
    if expect and got < expect:
        print("  警告：只拿到 %.1f MB，共应 %.1f MB" % (got / 1048576, expect / 1048576), flush=True)
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bvid", required=True)
    ap.add_argument("--cid", type=int, help="分P 的 cid；不给就取第 1 P")
    ap.add_argument("--duration", type=float, default=0, help="该 P 时长（秒），仅用于估算")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    b = bili.Bili()
    cid = args.cid
    if not cid:
        pages = b.get("https://api.bilibili.com/x/player/pagelist",
                      {"bvid": args.bvid, "jsonp": "jsonp"}).get("data") or []
        if not pages:
            print("取不到分P列表")
            return 1
        cid = pages[0]["cid"]
        args.duration = args.duration or pages[0]["duration"]
    a = b.dash(args.bvid, cid, 80, args.duration)["audio"]
    ref = "https://www.bilibili.com/video/%s/" % args.bvid
    dst = Path(args.out)
    for i, url in enumerate([a["url"]] + (a.get("backup") or [])[:1]):
        try:
            got = download(url, dst, ref)
            print("音频已落盘 %.1f MB（%s）" % (got / 1048576, dst.name), flush=True)
            return 0
        except Exception as e:
            print("地址 %d 失败：%s" % (i + 1, e), flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
