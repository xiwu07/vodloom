# -*- coding: utf-8 -*-
"""本地后端：faster-whisper 跑在 CPU 上。

这是默认实现，也是唯一一个完全不依赖网络的。代价是慢：
4 核 CPU 上 large-v3-turbo 约 1–4 倍速，3 小时素材要跑一小时以上。
要快就换后端，别在这里调参数——int8 + beam=1 已经是最快的合法配置了。

参数全部从 config 的 asr 段读，代码里不留这个号的具体值。
"""
from __future__ import annotations

import os
from pathlib import Path

from transcribers.base import Transcriber


class LocalWhisper(Transcriber):
    name = "local"
    granularity = "segment"        # whisper 给的是真实句级时间码
    supports_hotwords = True       # 通过 hotwords 参数重注入，每个窗口都生效

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._model = None
        self._model_path = None

    # ── 参数 ──────────────────────────────────────────────────────
    def _resolve_model_path(self) -> str:
        """模型目录优先级：config 的 model_path > 项目 models/ > 环境变量。

        路径不存在时不在这里抛错，交给 warmup() 报——那时才真正需要它，
        构造阶段抛会让「只想看看状态」的调用也炸掉。
        """
        explicit = (self.cfg.get("model_path") or "").strip()
        if explicit:
            return explicit
        root = Path(__file__).resolve().parent.parent
        # models_dir 是「放模型的目录」，换 large/small 时不用改它；
        # model_path 是「直接指定某一个模型目录」，设了就不再看 local_model。
        base = self.cfg.get("models_dir") or os.environ.get("VODLOOM_MODELS")
        base = Path(base) if base else (root / "models")
        return str(base / (self.cfg.get("local_model") or "large-v3-turbo"))

    def warmup(self) -> None:
        if self._model is not None:
            return
        path = self._resolve_model_path()
        if not Path(path).exists():
            raise SystemExit(
                "本地模型没找到：%s\n"
                "三种办法：\n"
                "  1) 把模型放到项目 models/ 下（目录名与 asr.local_model 一致）\n"
                "  2) 在 config.json 里把 asr.model_path 指向已有模型目录\n"
                "  3) 换后端：asr.backend 改成 openai_http，走云端接口" % path
            )
        from faster_whisper import WhisperModel

        # 默认 4 线程。实测 8 线程反而更慢：内存带宽和磁盘被一起抢，
        # 同一条素材从 0.5–0.7 倍速掉到 0.4。核多不等于该开满。
        # cpu_threads 是旧键名，留着是为了老 config.json 不用改。
        threads = int(os.environ.get("ASR_THREADS")
                      or self.cfg.get("threads")
                      or self.cfg.get("cpu_threads") or 4)
        self._model = WhisperModel(path, device="cpu", compute_type="int8",
                                   cpu_threads=threads)
        self._model_path = path

    # ── 转写 ──────────────────────────────────────────────────────
    def transcribe(self, wav, duration: float):
        self.warmup()
        segs, _info = self._model.transcribe(
            str(wav),
            language=(self.cfg.get("language") or "zh"),
            beam_size=1,
            vad_filter=True,
            # max_speech_duration_s 必须设：不设的话遇到持续人声或背景音乐，
            # VAD 会把整片当一段一直解码，单片能跑十几小时。
            vad_parameters=dict(min_silence_duration_ms=500,
                                max_speech_duration_s=30,
                                threshold=0.5),
            condition_on_previous_text=False,
            # hotwords 走 sot_prev 通道，每窗口重注入；
            # initial_prompt 只在第一个窗口有效（previous_tokens 恒空），
            # 所以专名一律放 hotwords，提示词只留风格指令。
            hotwords=(self.cfg.get("hotwords") or "").strip() or None,
            initial_prompt=(self.cfg.get("prompt") or "").strip() or None,
        )
        # 不在这里做繁简转换和词表纠正——那是管线层的事。
        # 后端只管「听出什么」，不管「写成哪个字」。
        return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                for s in segs]
