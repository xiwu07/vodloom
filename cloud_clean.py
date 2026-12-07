# -*- coding: utf-8 -*-
"""云端粗稿的展示层清理：删掉 SenseVoice 在纯音乐段吐出来的假名碎片。

为什么需要：SenseVoice 不是中文专用模型，碰到长段伴奏会切到日语模式，
把气声、和声、混响写成「あ」「し」「うん」「はい」这种孤立音节。
它不是人说的话，留着会变成「そ。なん当。はい。い？7。」这种碎渣，
把正文的句子切得七零八落。本地 whisper 不会这样，所以只清理云端稿。

只做展示层：json 里的原文不动（方便回查），只影响重建出来的 .txt。
判据：按中文标点切段，整段都是假名且长度 ≤ 6 的丢掉；
更长的假名段可能是真的日语歌词，保留。
"""
import re

_KANA = re.compile(r"^[\u3040-\u30ff]{1,6}$")
_SEP = "。！？，、；："
_SPLIT = re.compile(r"([%s])" % _SEP)
_LEAD = re.compile(r"^[%s]+" % _SEP)
_DUP = re.compile(r"([%s])\1+" % _SEP)


def clean(text: str) -> str:
    """去掉整段纯假名碎片，顺带收掉留下的空标点。"""
    if not text:
        return text
    toks = _SPLIT.split(text)
    out = []
    for i in range(0, len(toks), 2):
        piece = toks[i]
        sep = toks[i + 1] if i + 1 < len(toks) else ""
        if piece and _KANA.match(piece.strip()):
            continue
        out.append(piece + sep)
    s = _LEAD.sub("", "".join(out))
    return _DUP.sub(r"\1", s).strip()


def clean_rows(rows):
    """就地把 [{start,end,text}, ...] 的 text 清理一遍。"""
    for r in rows:
        r["text"] = clean(r.get("text", ""))
    return rows


if __name__ == "__main__":
    import glob
    from pathlib import Path

    tot = removed = 0
    demo = None
    for f in glob.glob("transcripts/_cloud/*.txt"):
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            if "] " not in line:
                continue
            head, body = line.split("] ", 1)
            c = clean(body)
            tot += len(body)
            removed += len(body) - len(c)
            if demo is None and len(body) - len(c) > 30:
                demo = (head, body[:120], c[:120])
    print("逐行清理：%d 字里去掉 %d 字（%.2f%%）" % (tot, removed, 100 * removed / max(tot, 1)))
    if demo:
        print("示例 %s\n  前：%s\n  后：%s" % demo)
