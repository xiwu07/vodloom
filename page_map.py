# -*- coding: utf-8 -*-
"""把「整期累计秒」换算成「第几 P + 该 P 内的秒」。

为什么必须换算：
  转写把一期里所有分 P 的音频按先后拼成一条时间轴，start 是累计秒。
  但 B 站播放器的 t 参数是「当前这一 P 内的秒」。
  多 P 的期（这个系列 62 期云端稿里有 46 期是多 P，B 站把每个 P 卡在 90 分钟）
  直接拿累计秒去跳，会落到完全不相干的位置。

两者唯一的依据是 pages.json 里每个 P 的 duration，所以它必须全量抓过。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PAGES = ROOT / "pages.json"


def load(path: Path = PAGES) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def to_player(doc: dict, sec: float):
    """累计秒 -> (P 号, P 内秒)。超出末尾就夹到最后一个 P 的末尾。"""
    if not doc or not doc.get("pages"):
        return 1, max(0, int(sec))
    cum = 0.0
    for p in doc["pages"]:
        dur = float(p.get("duration") or 0)
        if sec < cum + dur:
            return int(p["page"]), max(0, int(sec - cum))
        cum += dur
    last = doc["pages"][-1]
    return int(last["page"]), max(0, int(float(last.get("duration") or 0)))


def bili_url(bvid: str, page: int, sec: int) -> str:
    return "https://www.bilibili.com/video/%s/?p=%d&t=%d" % (bvid, page, sec)


def url_for(doc: dict, bvid: str, sec: float) -> str:
    p, t = to_player(doc, sec)
    return bili_url(bvid, p, t)


def annotate(segs: list, doc: dict, bvid: str) -> list:
    """给每段补上 [p, t]，供页面直接拼跳转链接。segs 每项是 [start, text]。"""
    out = []
    for s in segs:
        p, t = to_player(doc, float(s[0]))
        out.append([s[0], s[1], p, t])
    return out


def self_check():
    pages = load()
    # 1) 单 P：累计秒应原样落在 P1
    assert to_player({"pages": [{"page": 1, "duration": 100}]}, 42) == (1, 42)
    # 2) 跨 P：P1 90 分钟，累计 5500 秒 -> P2 内 100 秒
    doc = {"pages": [{"page": 1, "duration": 5400}, {"page": 2, "duration": 2400}]}
    assert to_player(doc, 5500) == (2, 100), to_player(doc, 5500)
    # 3) 边界：正好等于 P1 时长，应进 P2 的第 0 秒
    assert to_player(doc, 5400) == (2, 0)
    # 4) 超出末尾：夹到最后
    assert to_player(doc, 99999) == (2, 2400)
    # 5) 真实数据抽验：期 65 有两 P
    real = pages.get("BV1PZ486FEmF")
    if real:
        n = len(real["pages"])
        p, t = to_player(real, 5450)
        assert p <= n and t >= 0
    print("page_map 自检通过（%d 期分P表）" % len(pages))


if __name__ == "__main__":
    self_check()
