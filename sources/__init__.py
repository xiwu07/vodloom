# -*- coding: utf-8 -*-
"""按 config.json 的 `source` 取适配器。"""
from __future__ import annotations

from .base import Item, Page, Source, SourceError


def get(name: str | None = None, **kw) -> Source:
    """get('bilibili', mid=...) / get() 读配置里的默认源。"""
    from config import CFG

    name = name or CFG.get("source", "bilibili")
    if name == "bilibili":
        from .bilibili import BilibiliSource
        b = CFG.get("bilibili") or {}
        return BilibiliSource(mid=kw.get("mid", b.get("mid", 0)),
                              cookie=kw.get("cookie", b.get("cookie", "")))
    if name == "douyin":
        from .douyin import DouyinSource
        d = CFG.get("douyin") or {}
        return DouyinSource(sec_uid=kw.get("sec_uid", d.get("sec_uid", "")),
                            cookie=kw.get("cookie", d.get("cookie", "")))
    raise SourceError("config.json 的 source 只能是 bilibili 或 douyin，收到：%r" % name)


__all__ = ["Item", "Page", "Source", "SourceError", "get"]
