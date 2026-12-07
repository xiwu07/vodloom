# -*- coding: utf-8 -*-
"""数据源适配器。

为什么要抽这一层：
  抓取逻辑原来和「B站」焊死在一起——分P表、音频地址、封面全部直接拼
  `api.bilibili.com`。想换成抖音，等于把 fetch_pages / fetch_audio / 60_faces
  三个脚本重写一遍。

  这里只定义「一个源必须能回答什么」，具体怎么拿是各适配器自己的事：
    list_items()  —— 这个号下有哪些作品（标题、日期、时长、地址）
    pages()       —— 一个作品由几个分P组成，每个多长
    audio_url()   —— 某个分P的音频直链（送进 ASR 的那条）
    cover()       —— 封面图（抽帧之前先给个占位）

  接口只有四个方法，是因为整条流水线只需要这四件事。多一个都用不上。

已有的两个实现：
    bilibili.py  —— 完整实现，已实测（分P表、音频直链）
    douyin.py    —— **未实测**，见文件头的说明
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Page:
    """一个分P。index 从 1 开始，和播放器的 page 参数一致。"""
    index: int
    duration: float          # 秒
    cid: str = ""
    title: str = ""


@dataclass
class Item:
    """一条作品（一期直播 / 一条抖音作品）。"""
    id: str                  # bvid 或 aweme_id
    title: str
    url: str
    date: str = ""           # YYYY-MM-DD，用于排序和文件名
    duration: float = 0.0    # 秒；未知就留 0
    cover: str = ""
    pages: List[Page] = field(default_factory=list)

    @property
    def stem(self) -> str:
        """写文件时用的名字：<日期>_<id>。两个源都按这个约定走。"""
        return ("%s_%s" % (self.date, self.id)) if self.date else self.id


class Source:
    """适配器基类。子类至少要能列出作品、给出音频地址。"""

    name = "base"
    # 这个适配器有没有被真实数据验证过。未验证的会在源码页上挂一个「未实测」标记，
    # 免得别人以为拿来就能跑。
    verified = False

    def list_items(self, limit: Optional[int] = None) -> List[Item]:
        """这个号下的作品，按发布日期倒序。"""
        raise NotImplementedError

    def pages(self, item: Item) -> List[Page]:
        """分P表。单P作品返回一页即可。"""
        raise NotImplementedError

    def audio_url(self, item: Item, page: Page) -> str:
        """分P的音频直链。带 referer 的下载由调用方负责。"""
        raise NotImplementedError

    def cover(self, item: Item) -> str:
        return item.cover


class SourceError(RuntimeError):
    """适配器自己抛的错，带一句能照做的说明。"""
