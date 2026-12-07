# -*- coding: utf-8 -*-
"""B站适配器：已实测（分P表、音频直链、稿件列表）。

B站 的 web 接口分两类：
  - **不签名**就能调：`x/player/pagelist`（分P表）、`x/web-interface/nav`（取 wbi 密钥）；
  - **必须签名**：`x/space/wbi/arc/search`（某人的稿件列表）、`x/player/wbi/playurl`（音频直链）。

签名算法（wbi）：
  1. 先从 `/x/web-interface/nav` 拿到两个图片名 `img_url` / `sub_url`，各取文件名去掉扩展名；
  2. 拼起来按 `MIXIN_TAB` 重排，取前 32 位得到 `mixin_key`；
  3. 请求参数加上 `wts=<秒级时间戳>`，按 key 排序拼成 query；
  4. `w_rid = md5(query + mixin_key)`，一起带上。

  这套表会随 B站 更新，失效时表现为 `code=-403` 或 `-352`（风控）。
  `-352` 多半是缺 cookie 或被限流，不是算法错。
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request

from .base import Item, Page, Source, SourceError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
    "Accept": "application/json, text/plain, */*",
}

MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62,
    11, 36, 20, 34, 44, 52,
]


def _http(url: str, params: dict | None = None, timeout: int = 12) -> dict:
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        raise SourceError("返回的不是 JSON，可能被风控拦了：%s" % url)


_cache: dict = {}


def _mixin_key() -> str:
    """img_key + sub_key 按表重排取前 32 位。nav 接口一次能拿到两个。"""
    if "key" in _cache and time.time() - _cache["t"] < 3600:
        return _cache["key"]
    d = _http("https://api.bilibili.com/x/web-interface/nav")
    wbi = (d.get("data") or {}).get("wbi_img") or {}
    img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    if not img or not sub:
        raise SourceError("拿不到 wbi 密钥，nav 接口返回异常")
    raw = img + sub
    key = "".join(raw[i] for i in MIXIN_TAB if i < len(raw))[:32]
    _cache.update(key=key, t=time.time())
    return key


def sign(params: dict) -> dict:
    """给参数补上 wts 与 w_rid。"""
    p = dict(params)
    p["wts"] = int(time.time())
    q = urllib.parse.urlencode(sorted(p.items()))
    p["w_rid"] = hashlib.md5((q + _mixin_key()).encode()).hexdigest()
    return p


def _dur(s) -> float:
    """'12:34' / '1:02:03' / '45' → 秒。空间接口的长度字段两种格式都出现过。"""
    try:
        bits = [float(x) for x in str(s or 0).split(":")]
    except ValueError:
        return 0.0
    sec = 0.0
    for b in bits:
        sec = sec * 60 + b
    return sec


class BilibiliSource(Source):
    name = "bilibili"
    verified = True

    def __init__(self, mid: int = 0, cookie: str = ""):
        self.mid = int(mid or 0)
        if cookie:
            HEADERS["Cookie"] = cookie

    # ── 稿件列表 ────────────────────────────────────────────────
    def list_items(self, limit: int | None = None) -> list[Item]:
        if not self.mid:
            raise SourceError("config.json 里 bilibili.mid 还没填")
        out: list[Item] = []
        pn = 1
        while True:
            params = sign({"mid": self.mid, "ps": 30, "pn": pn,
                           "order": "pubdate", "platform": "web", "web_location": "1550101"})
            d = _http("https://api.bilibili.com/x/space/wbi/arc/search", params)
            if d.get("code") != 0:
                raise SourceError("取稿件列表失败（code=%s）：%s"
                                  % (d.get("code"), d.get("message")))
            vlist = ((d.get("data") or {}).get("list") or {}).get("vlist") or []
            for v in vlist:
                out.append(Item(
                    id=v["bvid"],
                    title=v.get("title", ""),
                    url="https://www.bilibili.com/video/%s/" % v["bvid"],
                    # created 是发布时间戳，不是开播时间；这里只用来排序，够用
                    date=time.strftime("%Y-%m-%d", time.localtime(v.get("created", 0))),
                    duration=_dur(v.get("length", "0")),
                    cover=("https:" + v["pic"]) if v.get("pic", "").startswith("//") else v.get("pic", ""),
                ))
                if limit and len(out) >= limit:
                    return out
            if len(vlist) < 30 or pn > 60:
                break
            pn += 1
            time.sleep(0.8)
        return out

    # ── 分P表 ───────────────────────────────────────────────────
    def pages(self, item: Item) -> list[Page]:
        if item.pages:
            return item.pages
        d = _http("https://api.bilibili.com/x/player/pagelist",
                  {"bvid": item.id, "jsonp": "jsonp"})
        if d.get("code") != 0:
            raise SourceError("取分P表失败（code=%s）" % d.get("code"))
        pages = [Page(index=x["page"], duration=float(x.get("duration", 0)),
                      cid=str(x.get("cid", "")), title=x.get("part", ""))
                 for x in (d.get("data") or [])]
        item.pages = pages
        item.duration = sum(p.duration for p in pages)
        return pages

    # ── 音频直链 ────────────────────────────────────────────────
    def audio_url(self, item: Item, page: Page) -> str:
        """fnval=16 要 DASH 流，音频单独一条，比整段 flv 小一个量级。"""
        if not page.cid:
            self.pages(item)
        d = _http("https://api.bilibili.com/x/player/wbi/playurl",
                  sign({"bvid": item.id, "cid": page.cid, "fnval": 16, "fourk": 1}))
        if d.get("code") != 0:
            raise SourceError("取播放地址失败（code=%s）：没登录时高码率会被拒"
                              % d.get("code"))
        dash = (d.get("data") or {}).get("dash") or {}
        audios = dash.get("audio") or []
        if not audios:
            raise SourceError("这条没有 DASH 音频轨，改用 durl 的整段流")
        audios.sort(key=lambda a: a.get("bandwidth", 0))
        return audios[0]["baseUrl"]
