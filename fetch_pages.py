# -*- coding: utf-8 -*-
"""抓每期的分P表（cid + 时长），存 pages.json。

为什么要有这一步：
  转写把一期的所有 P 按先后拼成一条时间轴，start 是「累计秒」；
  B站播放器的 t 是「当前这一 P 内的秒」。不换算，多 P 的期就会跳错位置。
  05-27、05-31 都是两段直播拼的，所以这张表必须准。

用法：
    python fetch_pages.py            # 只补还没抓过的期
    python fetch_pages.py --force    # 全部重抓
"""
import importlib.util
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HERE = Path(__file__).resolve().parent

spec = importlib.util.spec_from_file_location("bili_client", HERE / "bili_client.py")
bili = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bili)

_EPS_PATH = ROOT / "episodes.json"
out_path = ROOT / "pages.json"


def load_eps():
    """惰性读 episodes.json。放在顶层会让 `--help` 也报文件不存在。"""
    if not _EPS_PATH.exists():
        raise SystemExit(
            "还没有 episodes.json。先跑一次：\n"
            "    python classify.py\n"
            "这一步会拉作品列表并生成期次表，之后的抓取才有东西可抓。"
        )
    return json.loads(_EPS_PATH.read_text(encoding="utf-8"))
data = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}


def fetch(bvid, tries=4):
    last = None
    for i in range(tries):
        try:
            d = bili.Bili().get("https://api.bilibili.com/x/player/pagelist",
                               {"bvid": bvid, "jsonp": "jsonp"})
            return d.get("data") or []
        except Exception as e:          # 接口偶发 412/超时，退避重试
            last = e
            time.sleep(3 * (i + 1))
    print("  取分P失败：%s" % last)
    return []


def main():
    argv = __import__("sys").argv[1:]
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return
    force = "--force" in argv
    # 全量抓：这张表现在不只给播放器跳转用，还要算每期时长（排工期）、
    # 以及把云端的累计秒换算成当前 P 内秒。所以没转写的期也要有。
    # --all 从 classify.json 取 175 条全量清单（含不在 episodes.json 里的 107 条）。
    if "--all" in argv and (ROOT / "classify.json").exists():
        cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
        wanted = [{"bvid": k, "date": v.get("date", "")} for k, v in cat.items()]
    else:
        wanted = load_eps()
    n = 0
    for e in wanted:
        b = e["bvid"]
        if b in data and not force:
            continue
        pgs = fetch(b)
        if not pgs:
            continue
        data[b] = {"date": e["date"],
                   "pages": [{"page": x["page"], "cid": x["cid"], "duration": x["duration"],
                              "part": x.get("part", "")} for x in pgs]}
        n += 1
        print("%s %s：%d P，合计 %d 秒" % (e["date"], b, len(pgs), sum(x["duration"] for x in pgs)))
        time.sleep(0.8)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("新增 %d 期，已存 %d 期 → %s" % (n, len(data), out_path.name))


if __name__ == "__main__":
    main()
