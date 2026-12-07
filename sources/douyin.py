# -*- coding: utf-8 -*-
"""抖音适配器 —— **未实测**。

这个文件里的接口形状来自公开的 web 端路由，不是跑通的结论。写在这里是为了把
「换成抖音」的落点定下来：只要把下面四个方法填实，整条流水线（分P → 音频 → ASR →
三个页面）不用动一行。**别把 verified=False 当成「差不多能用」。**

已知的三道坎（按踩坑顺序）：

1. **签名**。web 接口要 `a_bogus`（老版本是 `X-Bogus`）和 `msToken`，由页面里的
   JS 现算。缺了不是报错，是返回空 `aweme_list` 或一张验证码页——看起来像「这个号没作品」。
2. **cookie**。不带 `sessionid` 基本拿不到列表；带了也可能因为设备指纹被判异常。
3. **地址时效**。`play_addr.url_list` 里的地址带签名和过期时间，几小时后失效，
   不能存进 pages.json 复用，每次下载前现取。

实测过的只有一件事（2026-11-15）：`www.douyin.com/note/<id>` 在真实浏览器里能渲染，
图片直链用 urllib 直接取会 403，**必须让浏览器自己下载再截获响应**。所以真要抓图，
靠 requests 这条路走不通，得 playwright 挂 `page.on("response")`。

替代路线：`yt-dlp` 支持抖音且自带签名与 cookie 处理，比手写便宜得多。见 README。
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from .base import Item, Page, Source, SourceError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

BASE = "https://www.douyin.com/aweme/v1/web"
COMMON = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "platform": "PC",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "131.0.0.0",
}


class DouyinSource(Source):
    name = "douyin"
    verified = False

    def __init__(self, sec_uid: str = "", cookie: str = ""):
        self.sec_uid = sec_uid
        self.cookie = cookie

    def _get(self, path: str, params: dict) -> dict:
        """签名没做，所以这里大概率拿到验证码页——失败要说清是哪一步。"""
        q = dict(COMMON)
        q.update(params)
        url = "%s/%s/?%s" % (BASE, path, urllib.parse.urlencode(q))
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": "https://www.douyin.com/",
            "Cookie": self.cookie or "",
            "Accept": "application/json, text/plain, */*",
        })
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read()
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            # 抖音风控会返回 HTML 验证页，content-type 却是 text/html
            raise SourceError(
                "抖音返回的不是 JSON（多半是验证页或空响应）。"
                "这个适配器还没做 a_bogus 签名，先按 README 的 yt-dlp 路线走。")

    # ── 作品列表 ────────────────────────────────────────────────
    def list_items(self, limit: int | None = None) -> list[Item]:
        if not self.sec_uid:
            raise SourceError("config.json 里 douyin.sec_uid 还没填（主页地址里那串 MS4wLjAB…）")
        out: list[Item] = []
        cursor = 0
        while True:
            d = self._get("aweme/post", {
                "sec_user_id": self.sec_uid, "count": 18,
                "max_cursor": cursor, "locate_query": "false",
                "show_live_replay_strategy": "1",
            })
            lst = d.get("aweme_list") or []
            for a in lst:
                out.append(Item(
                    id=a.get("aweme_id", ""),
                    title=(a.get("desc") or "").strip(),
                    url="https://www.douyin.com/video/%s" % a.get("aweme_id", ""),
                    date=time.strftime("%Y-%m-%d",
                                       time.localtime(a.get("create_time", 0))),
                    # 图集没有时长，取 0；音频后续从视频轨或 bgm 里取
                    duration=((a.get("video") or {}).get("duration") or 0) / 1000.0,
                    cover=(((a.get("video") or {}).get("cover") or {})
                           .get("url_list") or [""])[0],
                ))
                if limit and len(out) >= limit:
                    return out
            if not d.get("has_more"):
                break
            cursor = d.get("max_cursor", 0)
            time.sleep(1.0)
        return out

    # ── 分P ─────────────────────────────────────────────────────
    def pages(self, item: Item) -> list[Page]:
        """抖音没有分P概念，一条作品就是一页。时长在 detail 里才准。"""
        if item.pages:
            return item.pages
        d = self._get("aweme/detail", {"aweme_id": item.id})
        a = (d.get("aweme_detail") or {})
        if not a:
            raise SourceError("取作品详情为空（作品可能已删，或签名/cookie 被拒）")
        ms = ((a.get("video") or {}).get("duration")
              or (a.get("music") or {}).get("duration") or 0)
        item.pages = [Page(index=1, duration=ms / 1000.0)]
        item.duration = item.pages[0].duration
        item.title = item.title or (a.get("desc") or "").strip()
        return item.pages

    # ── 音频 ────────────────────────────────────────────────────
    def audio_url(self, item: Item, page: Page) -> str:
        """图集作品没有独立音轨，只能取背景音乐——那通常不是原声，别拿来转写。"""
        d = self._get("aweme/detail", {"aweme_id": item.id})
        a = (d.get("aweme_detail") or {})
        play = ((a.get("video") or {}).get("play_addr") or {})
        urls = play.get("url_list") or []
        if not urls:
            raise SourceError(
                "这条没有视频音轨（可能是图文作品）。图文要转写只能换思路："
                "先抓图，再用 OCR，而不是 ASR。")
        # 地址几小时后过期，调用方要现取现用，别缓存到 pages.json 里
        return urls[0]
