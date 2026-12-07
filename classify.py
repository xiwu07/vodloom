# -*- coding: utf-8 -*-
"""全量回放的「自动发现 + 自动分类」。

判据来自实测：稿件**原始尺寸**是干净的二分信号，不是分辨率标签。
  竖屏 9:16（如 1088x1920）      → 聊天直播：单机位人脸近景
  近方形（如 1920x1810，游戏+摄像头）→ 游戏直播
  横屏 16:9（如 1920x1080）      → 游戏直播
标题**不能**当依据：主播忘改直播介绍时标题会写错，实测抓到过标题写聊天、
画面其实是游戏的稿件。判尺寸零流量，抽帧判形态要几分钟一期——先判尺寸。

    python classify.py              # 用本地缓存重算分类，出清单
    python classify.py --refresh    # 先重新抓 UP 主投稿列表，再补抓新稿元数据

产物（都不碰 episodes.json、不启动转写）：
    classify.json       全量分类结果
    分类清单.md         人可读清单
    pending_queue.json  待转写队列（按类分组、按日期排序）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
S = Path(__file__).resolve().parent   # B 站客户端就在同目录

# 号与系列名从 config.json 来。写死在这里的后果不是报错，是「换源后
# 页面都换好了，唯独发现新稿这一层还在抓别人」——最难发现的那种错。
from config import CFG, full_title

MID = int((CFG.get("bilibili") or {}).get("mid") or 0)
PREFIX = (CFG.get("bilibili") or {}).get("title_prefix") or ""
ACCOUNT_RE = re.compile(r"^【?\s*%s\s*】?\s*" % re.escape(CFG["brand"]), re.I) if CFG["brand"] else None

ALL = ROOT / "all_videos.json"
META = ROOT / "video_meta.json"
CLASSIFY = ROOT / "classify.json"
QUEUE = ROOT / "pending_queue.json"
REPORT = ROOT / "分类清单.md"
EPS = ROOT / "episodes.json"
TRANS = ROOT / "transcripts"
CLOUD = TRANS / "_cloud"

# 抽图策略：聊天是静止机位，稀疏取样即可；游戏画面场景变化多，按时间格密集取样。
SHOTS_POLICY = {"聊天": 6, "游戏": 18, "存疑": 12}

# 期内分段用的游戏术语（只作辅助，不单独定案；ASR 对术语识别有限）。
# 从 config.json 的 classify.game_words 读。换游戏只改配置，不动代码。
# 下面这份缺省值是一套通用的射击/竞技类术语，不含任何具体游戏名和角色名——
# 那种词换成别的游戏就全废，而且会让人误以为它在判什么。
_DEFAULT_GAME_WORDS = [
    "竞技场", "大乱斗", "拆包", "下包", "安包", "包点", "A点", "B点",
    "经济局", "ECO", "eco", "起枪", "买枪", "长枪", "手枪局", "爆头",
    "报点", "残局", "打野", "队友", "对面", "技能", "大招", "封烟",
    "拉枪", "预瞄", "准星", "回合", "赛点", "加时", "击杀", "阵亡",
    "复活", "上分", "段位", "排位", "定级", "炸鱼", "开黑", "内战",
]
GAME_WORDS = (CFG.get("classify") or {}).get("game_words") or _DEFAULT_GAME_WORDS
GAME_RE = re.compile("|".join(re.escape(w) for w in GAME_WORDS))


def load_bili():
    sys.path.insert(0, str(S))
    spec = importlib.util.spec_from_file_location("bili_client", S / "bili_client.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.Bili()


def series_of(title: str) -> str:
    s = (ACCOUNT_RE.sub("", title or "") if ACCOUNT_RE else (title or ""))
    s = re.sub(r"[🩵❤️💙💜✨🩷💖]", "", s)
    s = re.sub(r"\s*20\d\d[.\-]\d\d?[.\-]\d\d?.*$", "", s).strip()
    return s


def label_of(w, h) -> tuple[str, str]:
    if not w or not h:
        return "存疑", "缺尺寸元数据"
    r = h / w
    if r > 1.5:
        return "聊天", "竖屏 %.3f（1088x1920 类，单机位人脸近景）" % r
    if r <= 1.12:
        return "游戏", "近方/横屏 %.3f（1920x1810 或 1920x1080，游戏画面＋摄像头）" % r
    return "存疑", "比例 %.3f 落在中间地带，需抽帧复核" % r


def mins(length) -> float:
    p = str(length or "0:0").split(":")
    try:
        return int(p[0]) + (int(p[1]) / 60 if len(p) > 1 else 0)
    except Exception:
        return 0.0


def video_url(v: dict) -> str:
    """这条投稿的原始地址。

    接口返回里没有 url 字段，得自己拼——但拼法属于「数据源」的知识，不该散在
    各个页面的模板里。原来全量清单、双轨总览、对照页各自写死了一次
    `https://www.bilibili.com/video/<bvid>/`，接抖音之后那些链接会带着抖音的
    id 跳到 B站 的 404。所以在这里算一次，存进 classify.json，页面直接用。
    """
    u = v.get("url") or v.get("share_url") or ""
    if u:
        return u
    bv = v.get("bvid") or ""
    return ("https://www.bilibili.com/video/%s/" % bv) if bv else ""


def date_of(x: dict) -> str:
    t = x.get("title") or ""
    m = re.search(r"(20\d\d)[.\-](\d\d?)[.\-](\d\d?)", t)
    if m:
        return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
    if x.get("created"):
        return datetime.fromtimestamp(x["created"]).strftime("%Y-%m-%d")
    return ""


def transcript_path(date: str, bvid: str):
    for p in (TRANS / ("%s_%s.json" % (date, bvid)),
              CLOUD / ("%s_%s.json" % (date, bvid))):
        if p.exists():
            return p
    # 日期可能带不同写法，按 BV 兜底找
    for p in list(TRANS.glob("*%s.json" % bvid)) + list(CLOUD.glob("*%s.json" % bvid)):
        return p
    return None


def segments_of(path: Path, window: int = 300) -> list[dict]:
    """已有转写稿时，按 5 分钟窗算游戏术语密度，给出期内时间轴。

    这不是分类主判据：整期标签一律以画面尺寸为准。分段只用来回答
    「这期里哪一段在打游戏」——聊天直播也常常后半段开一局。
    """
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = d["segments"] if isinstance(d, dict) and "segments" in d else d
    if not isinstance(rows, list):
        return []
    buckets = defaultdict(lambda: [0, 0])
    for r in rows:
        t = float(r.get("start") or 0)
        text = r.get("text") or ""
        k = int(t // window)
        buckets[k][0] += len(GAME_RE.findall(text))
        buckets[k][1] += len(text)
    out = []
    for k in sorted(buckets):
        g, n = buckets[k]
        if n < 100:
            continue
        out.append({"start": k * window, "game_per_1k": round(g / n * 1000, 2),
                    "hint": "游戏段" if g / n * 1000 >= 1.0 else "聊天段"})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="重新抓 UP 主投稿列表")
    ap.add_argument("--no-segments", action="store_true", help="跳过期内分段计算")
    args = ap.parse_args()

    vids = json.loads(ALL.read_text(encoding="utf-8")) if ALL.exists() else []
    if args.refresh:
        b = load_bili()
        fresh = b.space_videos(MID, PREFIX, 12)
        print("抓到 %d 条（原 %d 条）" % (len(fresh), len(vids)), flush=True)
        if fresh:
            by = {v["bvid"]: v for v in vids}
            for v in fresh:
                by[v["bvid"]] = {**by.get(v["bvid"], {}), **v}
            vids = sorted(by.values(), key=lambda x: -(x.get("created") or 0))
            ALL.write_text(json.dumps(vids, ensure_ascii=False, indent=1), encoding="utf-8")

    cats = [v for v in vids if PREFIX in (v.get("title") or "")]
    meta = json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}

    need = [v for v in cats if v["bvid"] not in meta]
    if need:
        b = load_bili()
        print("补抓 %d 条新稿元数据" % len(need), flush=True)
        for i, v in enumerate(need, 1):
            try:
                d = b.view(v["bvid"])
                dim = d.get("dimension") or {}
                meta[v["bvid"]] = {
                    "title": d.get("title"), "cid": d.get("cid"),
                    "duration": d.get("duration"),
                    "width": dim.get("width"), "height": dim.get("height"),
                    "rotate": dim.get("rotate", 0),
                    "pages": len(d.get("pages") or []),
                    "created": v.get("created"), "length": v.get("length"),
                }
            except Exception as e:
                print("  %s 失败：%s" % (v["bvid"], e), flush=True)
            if i % 20 == 0:
                META.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(0.25)
        META.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    eps = json.loads(EPS.read_text(encoding="utf-8")) if EPS.exists() else []
    have = {e["bvid"] for e in eps}
    no_of = {e["bvid"]: e.get("no") for e in eps}
    done_bv = {"_".join(f.stem.split("_")[1:]) for f in TRANS.glob("*.done")}
    cloud_bv = {"_".join(f.stem.split("_")[1:]) for f in CLOUD.glob("*.json")}

    out = {}
    for v in cats:
        bv = v["bvid"]
        c = meta.get(bv) or {}
        label, reason = label_of(c.get("width"), c.get("height"))
        date = date_of({**v, **c})
        tp = transcript_path(date, bv)
        item = {
            "bvid": bv, "title": c.get("title") or v.get("title"),
            "url": video_url({**v, **c}),
            "date": date, "series": series_of(c.get("title") or v.get("title")),
            "length": c.get("length") or v.get("length"),
            "minutes": round(mins(c.get("length") or v.get("length")), 1),
            "width": c.get("width"), "height": c.get("height"),
            "cid": c.get("cid"), "pages": c.get("pages"),
            "label": label, "basis": reason,
            "shots": SHOTS_POLICY[label],
            "in_episodes": bv in have, "no": no_of.get(bv),
            "has_transcript": bv in done_bv, "has_cloud": bv in cloud_bv,
            # 当前批次 = 已在 68 期清单里、正由 advance.py 转写；
            # 范围外新增 = 不在清单里，是否纳入需人工确认（442 小时，代价很大）。
            "scope": "current_batch" if bv in have else "extra",
        }
        if not args.no_segments and tp:
            item["segments"] = segments_of(tp)
            segs = item["segments"]
            item["game_segments"] = sum(1 for s in segs if s["hint"] == "游戏段")
            item["segment_count"] = len(segs)
        out[bv] = item

    CLASSIFY.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    # 待办：未收录 + 未转写的，按类分组
    pending = [x for x in out.values() if not x["has_transcript"]]
    pending.sort(key=lambda x: (x["date"], x["bvid"]))
    QUEUE.write_text(json.dumps({
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": "待转写队列。范围与优先级需人工确认后才启动；当前批次 14-66 跑完前不要并行起第二个模型。",
        "total": len(pending),
        "by_label": dict(Counter(x["label"] for x in pending)),
        "by_scope": dict(Counter(x["scope"] for x in pending)),
        "hours": {k: round(sum(x["minutes"] for x in pending if x["label"] == k) / 60, 1)
                  for k in ("聊天", "游戏", "存疑")},
        "hours_by_scope": {
            s: round(sum(x["minutes"] for x in pending if x["scope"] == s) / 60, 1)
            for s in ("current_batch", "extra")},
        "items": pending,
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    # 人可读清单
    cnt = Counter(x["label"] for x in out.values())
    mismatch = [x for x in out.values()
                if CFG["series"] in x["title"] and x["label"] != "聊天"]
    lines = [
        "# %s 回放自动分类清单" % full_title(),
        "",
        "生成时间：%s ｜ 共 %d 条" % (datetime.now().strftime("%Y-%m-%d %H:%M"), len(out)),
        "",
        "## 判据（不靠标题）",
        "",
        "| 原始尺寸 | 形状 | 判定 | 画面 |",
        "| --- | --- | --- | --- |",
        "| 1088×1920 | 竖屏 9:16 | 聊天 | 单机位人脸近景 |",
        "| 1920×1810 | 近方形 | 游戏 | 上半游戏画面＋下方摄像头小窗 |",
        "| 1920×1080 | 横屏 16:9 | 游戏 | 标准横屏游戏画面 |",
        "",
        "判定用 `高 ÷ 宽`：> 1.5 判聊天，≤ 1.12 判游戏，中间地带需抽帧复核。",
        "",
        "实测 175 条**零存疑**，没有落在中间地带的样本。",
        "抽图密度按类定：聊天 %d 张、游戏 %d 张（按场景切分）。" % (
            SHOTS_POLICY["聊天"], SHOTS_POLICY["游戏"]),
        "",
        "## 结果",
        "",
        "| 分类 | 条数 | 已收录 | 已有逐句稿 |",
        "| --- | --- | --- | --- |",
    ]
    for k in ("聊天", "游戏", "存疑"):
        g = [x for x in out.values() if x["label"] == k]
        lines.append("| %s | %d | %d | %d |" % (
            k, len(g), sum(1 for x in g if x["in_episodes"]),
            sum(1 for x in g if x["has_transcript"])))
    lines += ["", "## 标题与画面不一致（主播忘改直播介绍）", ""]
    if mismatch:
        for x in mismatch:
            lines.append("- **%s** %s ｜ %s×%s ｜ %s ｜ 判定 **%s** ｜ 已收录：%s" % (
                x["bvid"], x["date"], x["width"], x["height"], x["title"],
                x["label"], "是（第 %s 期）" % x["no"] if x["in_episodes"] else "否"))
    else:
        lines.append("- 无")
    lines += ["", "## 待转写队列", "",
              "分两种范围，别混算：",
              "",
              "| 范围 | 条数 | 小时 | 说明 |",
              "| --- | --- | --- | --- |"]
    for s, desc in (("current_batch", "已在 68 期清单里，当前后台批次正在跑"),
                    ("extra", "清单外新增，是否纳入需确认")):
        g = [x for x in pending if x["scope"] == s]
        lines.append("| %s | %d | %.1f | %s |" % (
            s, len(g), sum(x["minutes"] for x in g) / 60, desc))
    lines += ["", "### 按类（含两种范围）", ""]
    for k in ("聊天", "游戏", "存疑"):
        g = [x for x in pending if x["label"] == k]
        lines += ["#### %s：%d 条，%.1f 小时" % (
            k, len(g), sum(x["minutes"] for x in g) / 60), ""]
        if g:
            lines.append("| 日期 | BV | 时长 | 标题 |")
            lines.append("| --- | --- | --- | --- |")
            for x in g[:200]:
                lines.append("| %s | %s | %s | %s |" % (
                    x["date"], x["bvid"], x["length"], x["title"]))
        lines.append("")
    REPORT.write_text("\n".join(lines), encoding="utf-8")

    print("分类完成：%d 条 ｜ 聊天 %d / 游戏 %d / 存疑 %d" % (
        len(out), cnt["聊天"], cnt["游戏"], cnt["存疑"]), flush=True)
    print("标题不一致 %d 条；待转写 %d 条（%s）" % (
        len(mismatch), len(pending),
        {k: v for k, v in Counter(x["label"] for x in pending).items()}), flush=True)
    print("→ %s / %s / %s" % (CLASSIFY.name, QUEUE.name, REPORT.name), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
