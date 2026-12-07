# -*- coding: utf-8 -*-
"""把逐句转写压成「粗读稿」：按时间窗合并，方便快速归纳。

2000 行碎句直接读很费 token；60 秒合成一行后大致省一半，且不丢时间定位。

用法：
    python 50_condense.py --input asr_ep.json --window 60 --out asr_ep_粗读.md
    python 50_condense.py --input asr_ep.txt --window 30 --out 粗读.md --gaps 20
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


# 三个小工具原来在技能的 _common.py 里。为了不背一个 250 行的依赖，
# 内联进来——它们各自只有几行，不值得为它们维护一层模块。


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

LINE_RE = re.compile(r"^\[(\d+(?::\d+)*)\]\s*(.*)$")


def parse_time(s: str) -> float:
    parts = [int(x) for x in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def load_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            rows.append({"start": parse_time(m.group(1)), "end": parse_time(m.group(1)), "text": m.group(2).strip()})
    # 没有 end 字段时，用下一句起点补
    for i in range(len(rows) - 1):
        if rows[i]["end"] <= rows[i]["start"]:
            rows[i]["end"] = rows[i + 1]["start"]
    return rows


def main() -> int:
    setup_stdout()
    ap = argparse.ArgumentParser(description="转写稿压缩成粗读稿")
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--window", type=int, default=60, help="每段多少秒，默认 60")
    ap.add_argument("--gaps", type=int, default=0, help="列出超过多少秒的静音段")
    args = ap.parse_args()

    src = Path(args.input)
    rows = load_rows(src)
    if not rows:
        log("没读到内容：%s" % src)
        return 1

    total_end = max(r["end"] for r in rows)
    speech = sum(max(0.0, r["end"] - r["start"]) for r in rows)
    chars = sum(len(r["text"]) for r in rows)

    buckets: dict[int, list[str]] = {}
    for r in rows:
        k = int(r["start"] // args.window) * args.window
        buckets.setdefault(k, []).append(r["text"])

    lines = ["# 粗读稿（%d 秒 / 段）" % args.window, "",
             "> 源文件：%s ｜ 总长 %s ｜ 有效语音约 %s（%.0f%%）｜ 约 %d 字 ｜ %d 段" % (
                 src.name, fmt_time(total_end), fmt_time(speech),
                 speech * 100.0 / max(total_end, 1), chars, len(rows)), ""]
    for k in sorted(buckets):
        seg = "".join(buckets[k])
        # 只把换行/制表符归并成空格，再压掉多余空格。
        # 原来的写法是 re.sub(r"\s+", "", seg) —— 把所有空白都删了。
        # 纯中文素材那样更紧凑，但一遇到英文专名就会粘成 "HiUka"，
        # 既难读，也会让「Hi + 昵称」这类词表规则匹配不上。
        # 想要更紧凑的话，把这行换成 re.sub(r"\s+", "", seg) 即可。
        seg = re.sub(r"[\r\n\t]+", " ", seg)
        seg = re.sub(r" {2,}", " ", seg).strip()
        lines.append("- **[%s–%s]** %s" % (fmt_time(k), fmt_time(min(k + args.window, total_end)), seg))
    lines.append("")

    if args.gaps:
        gaps = []
        for a, b in zip(rows, rows[1:]):
            g = b["start"] - a["end"]
            if g >= args.gaps:
                gaps.append((a["end"], g))
        if gaps:
            lines.append("## 长静音（≥%d 秒）" % args.gaps)
            for t, g in gaps:
                lines.append("- %s 起，静了 %.0f 秒" % (fmt_time(t), g))
            lines.append("")

    out = Path(args.out)
    out.write_text("\n".join(lines), encoding="utf-8")
    log("粗读稿：%s" % out)
    log("总长 %s ｜ 有效语音 %s（%.0f%%）｜ %d 字 ｜ 压缩成 %d 段" % (
        fmt_time(total_end), fmt_time(speech), speech * 100.0 / max(total_end, 1), chars, len(buckets)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
