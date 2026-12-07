# -*- coding: utf-8 -*-
"""把云端粗稿（300 秒一块）切成可读句子。

为什么需要：云端 SenseVoice 的输出是按音频切片给的整块文本，一块约 900 字，
中间没有时间点。直接铺到页面上就是「五大段文字」，不能定位、不能复读、
也没法像逐句稿那样一句句看。而 105 条集外稿只有这一份稿子——
不切句，它们在站上就等于没有内容。

切法：
  1. 每块先过 cloud_clean.clean()（去掉假名碎片）与 corrections_rules.apply()（专名纠正）；
  2. 按中文句末标点切句；太长的句子再在逗号处断开（手机上 40 字以上的行很难跟读）；
  3. 时间用块内字符比例估算 —— 云端没有词级时间戳，只能估算。

**估算就是估算**：误差随句子在块内位置累积，块尾可能差几十秒。
页面上必须标明「时间为估算」，否则用户会以为跳转不准是 bug。
"""
from __future__ import annotations

import json
from pathlib import Path

import cloud_clean
import corrections_rules

# 句末标点：这三类之后一定是新句子
_END = "。！？!?"
# 句内停顿：长句在这里再切一刀，切点落在逗号之后
_COMMA = "，、；,;"
# 超过这个字数就断行。手机竖屏约 18 字/行，40 字是两行多，再长就难跟读
MAX_LEN = 40


def _pieces(text: str) -> list[str]:
    """先按句末标点切，再按逗号把长句切短。"""
    out: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in _END:
            out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)

    final: list[str] = []
    for s in out:
        if len(s) <= MAX_LEN:
            final.append(s)
            continue
        # 长句：积累到 MAX_LEN 附近的逗号处断开，别把词切断
        cur = ""
        for ch in s:
            cur += ch
            if ch in _COMMA and len(cur) >= MAX_LEN * 0.6:
                final.append(cur)
                cur = ""
        if cur:
            if final and len(cur) < 6:
                final[-1] += cur      # 尾巴太短并回上一句，避免出现「好。」这种孤零零一行
            else:
                final.append(cur)
    return final


def split_block(start: float, end: float, text: str, max_len: int = MAX_LEN) -> list[dict]:
    """把一块切成 [{s, e, t}]，时间按字符数比例分。"""
    t = corrections_rules.apply(cloud_clean.clean(text or ""))
    if not t.strip():
        return []
    parts = _pieces(t)
    total = sum(len(p) for p in parts) or 1
    span = max(0.0, float(end) - float(start))
    out, acc = [], 0
    for p in parts:
        s = float(start) + span * acc / total
        acc += len(p)
        e = float(start) + span * acc / total
        body = p.strip()
        if len(body) < 2:            # 纯标点或单字，不单独成句
            continue
        out.append({"s": round(s, 1), "e": round(e, 1), "t": body})
    return out


def load(path: Path | str, max_len: int = MAX_LEN) -> list[dict]:
    """读云端 json，返回切好的句子；文件坏了就返回空表（调用方按「无稿」处理）。"""
    p = Path(path)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = d.get("segments") if isinstance(d, dict) else d
    if not isinstance(rows, list):
        return []
    out: list[dict] = []
    prev_end = 0.0
    for r in rows:
        try:
            s = float(r.get("start") or 0)
        except (TypeError, ValueError):
            s = prev_end
        try:
            e = float(r.get("end") or (s + 300))
        except (TypeError, ValueError):
            e = s + 300
        if e <= s:
            e = s + 300
        out.extend(split_block(s, e, r.get("text", ""), max_len))
        prev_end = e
    return out


def digest(path: Path | str, n: int = 110) -> str:
    """取开头一段当摘要。云端稿开头就是主播刚开口，比任何摘要算法都准。"""
    for seg in load(path):
        t = seg["t"]
        if len(t) >= 12:
            return t[:n] + ("…" if len(t) > n else "")
    return ""


if __name__ == "__main__":
    import sys
    f = sys.argv[1] if len(sys.argv) > 1 else "transcripts/_cloud/2026-11-11_BV1ecWV6pEE2.json"
    segs = load(f)
    print("句数 %d ｜ 首句 %s ｜ 末句 %.0fs" % (len(segs), segs[0]["t"][:30], segs[-1]["e"]))
    for s in segs[3:9]:
        print("  %6.0fs  %s" % (s["s"], s["t"][:60]))
