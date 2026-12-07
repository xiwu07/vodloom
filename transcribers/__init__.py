# -*- coding: utf-8 -*-
"""转写后端。对外只暴露 get_transcriber() 和两个数据类。

    from transcribers import get_transcriber
    tr = get_transcriber(cfg)
    segs = tr.transcribe(wav_path, duration)

想加自己的后端：继承 `base.Transcriber`，实现 `transcribe()`，
然后 `"backend": "你的模块:类名"` 即可，不用改这里。
"""
from transcribers.base import BUILTIN, Segment, Transcriber, get_transcriber

__all__ = ["BUILTIN", "Segment", "Transcriber", "get_transcriber"]
