# -*- coding: utf-8 -*-
"""转写后端的统一接口。

为什么要这一层：转写有三类完全不同的实现——本地 whisper、OpenAI 兼容的 HTTP 接口、
各家的私有协议。它们速度差 200 倍、价格差 10 倍、时间码精度也不一样。
如果让 `advance.py` 直接调某一家的 SDK，换后端就要改主循环，而主循环里
还管着切片、续跑、预算、原子落盘——那些跟转写无关，不该跟着一起动。

所以这里只约定一件事：**给一段音频，还一串带时间的句子**。

    segs = get_transcriber(cfg).transcribe(wav_path, duration)
    # -> [{"start": 0.0, "end": 3.4, "text": "..."}, ...]

硬约定：

1. `start` / `end` 是**这一段音频内**的相对秒，不是整期的累计秒。
   累计由调用方按切片偏移加，别在这里算——切片是调用方切的，只有它知道偏了多少。
2. `text` 原样返回，不做繁简转换、不做词表纠正。那些是管线层的事，
   放在后端里会导致「换个后端，同一个词改法不一样」。
3. 后端不负责下载、切片、重试、落盘。它只做一件事，输入一段音频，输出文字。
4. 能力不一致的地方用属性声明，不要假装都能做到：

       granularity = "segment"   每句的时间码是模型给的，精确
       granularity = "chunk"     只有整段文本，时间按字数比例估的
       supports_hotwords         能不能注入专名提示

   上层靠这两个属性决定「对照页要不要标『时间为估算』」，
   而不是靠猜服务商是谁。
"""
from __future__ import annotations

import importlib
from typing import TypedDict


class Segment(TypedDict):
    start: float
    end: float
    text: str


class Transcriber:
    """转写后端的基类。继承它，实现 transcribe()，就够了。"""

    #: 显示用的名字，出现在日志里
    name = "unknown"

    #: segment = 有真实句级时间码；chunk = 只有整段文本，时间是估的
    granularity = "segment"

    #: 能不能把专名热词喂给模型
    supports_hotwords = False

    def transcribe(self, wav, duration: float) -> list[Segment]:
        """把一段音频转成句子列表。

        wav       音频路径（16 kHz 单声道 wav 或 m4a，由调用方保证格式）
        duration  这段音频的秒数，用于在没有时间码时兜底

        返回的 start/end 是**这段音频内**的相对秒。
        """
        raise NotImplementedError

    def warmup(self) -> None:
        """可选：加载模型、建连接。留给第一次调用前预热，不实现也行。"""


#: 后端名 -> 模块内类名。加新后端在这里挂一行就够了。
#: `cloud` 是 `openai_http` 的别名：config 里原来写的是 local / cloud 两档，
#: 保留这个名字，老配置不用改也能跑。
BUILTIN = {
    "local": ("transcribers.local", "LocalWhisper"),
    "openai_http": ("transcribers.openai_http", "OpenAICompatibleHTTP"),
    "cloud": ("transcribers.openai_http", "OpenAICompatibleHTTP"),
}


def get_transcriber(cfg: dict | None = None) -> Transcriber:
    """按配置造一个后端。

    cfg 是 config.json 的 asr 段。也可以写成 `"backend": "my.module:MyClass"`，
    指向一个自己的实现——放在项目里任意位置，只要能 import。

        {"backend": "local"}                         本地 whisper，零配置
        {"backend": "openai_http", "http": {...}}    任何 OpenAI 兼容接口
        {"backend": "my_asr:MyBackend", ...}         自己写的
    """
    cfg = cfg or {}
    name = (cfg.get("backend") or "local").strip()

    # 自定义模块：包里有冒号就是 "模块:类名"，否则查内置表
    if ":" in name:
        mod_name, _, cls_name = name.partition(":")
        mod = importlib.import_module(mod_name.strip())
        cls = getattr(mod, cls_name.strip())
        return cls(cfg)

    if name not in BUILTIN:
        raise SystemExit(
            "未知的转写后端：%s\n可选：%s\n也可以写成 \"模块:类名\" 指向自己实现的后端。"
            % (name, " / ".join(sorted(BUILTIN)))
        )

    mod_name, cls_name = BUILTIN[name]
    mod = importlib.import_module(mod_name)
    return getattr(mod, cls_name)(cfg)
