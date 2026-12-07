# -*- coding: utf-8 -*-
"""任务状态探针：只读，不写任何东西。给「任务看板」回答「现在跑到哪了」。

为什么不做成「让转写脚本自己写状态文件」：
  1. 正在跑的 asr_cloud 进程加载的是旧代码，改 .py 对它们没有影响，
     要等下一次重启才生效——而现在恰好有 4 个在跑，改代码只会白等；
  2. 多写一个状态文件就多一个出错点。转写任务动辄跑几个小时，
     为一个看板把主流程弄挂，不划算。
  所以这里全部从**已有产物**反推，对老进程新进程一视同仁。

三层数据源，可靠性和时效各不相同，交叉验证：
  1. 切片缓存 work_audio/cloud_<bvid>/*.txt —— 每转完一片落一个，
     mtime 就是心跳。这是最准的一层（不需要脚本配合）。
  2. 日志 logs/cloud_w*.log —— 给「总片数」和「已用秒数」，才能算倍速和 ETA。
     print 都带 flush=True，滞后最多一行。
  3. classify.json —— 日期/BV/期次的对照表。

判据一律用「片数」和「mtime」，不用文件大小：
  2026-11-16 的 2026-06-03 期就是栽在「按大小判音频完整」，10 MiB 残片被
  当成好素材，切 2 片就写 .done，后半期 98 分钟全丢。这里不重蹈覆辙。

    from task_probe import probe
    probe()["workers"]      # 正在跑的任务
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
CLOUD = TRANS / "_cloud"
TMP = ROOT / "work_audio"
LOGS = ROOT / "logs"

CHUNK_CLOUD = 300.0        # asr_cloud.py 的 CHUNK
CHUNK_LOCAL = 600.0        # advance.py 的 PIECE

# 活跃判定：多久没写盘就算「没在动」。
# 云端一片 5 分钟音频要 5-30 秒（视网络），本地一片 10 分钟音频要 8 分钟。
STALL_CLOUD = 180
STALL_LOCAL = 900

RE_EP = re.compile(r"^(集外|期\s*\d+)\s+(\d{4}-\d{2}-\d{2})\s*$")
RE_DUR = re.compile(r"时长\s+(\d+):(\d+):(\d+)")
RE_CHUNK = re.compile(r"(\d+)/(\d+)\s*片[，,]\s*已用\s*(\d+)s")
RE_CDONE = re.compile(r"完成：(\d+)\s*片")
RE_LPIECE = re.compile(r"P(\d+)\s*片\s*(\d+)/(\d+)[：:]\s*(\d+)\s*段[，,]\s*([\d.]+)s[（(]([\d.]+)\s*倍速")
RE_ERR = re.compile(r"(出错|失败|异常|中断|超时|timed out|timeout|Traceback|连续 \d+ 次重下)")


# ── 小工具 ────────────────────────────────────────────────────────────
def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _age(p: Path) -> float:
    m = _mtime(p)
    return (time.time() - m) if m else 1e9


def fmt_dur(t: float) -> str:
    """把秒数写成 1:02:03 / 12:03。看板上全是这个格式。"""
    t = int(max(0, t))
    if t >= 3600:
        return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)
    return "%d:%02d" % (t // 60, t % 60)


def _tail(path: Path, nlines: int = 220) -> list:
    """只读文件尾部。cloud_w3.log 已经 5 KB，但跑一夜能到几 MB，别整份读进来。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 96 * 1024))
            raw = f.read()
        return raw.decode("utf-8", "replace").splitlines()[-nlines:]
    except OSError:
        return []


def _bvid_of(p: Path) -> str:
    """2026-11-02_BV1oP4P6gEbw.done -> BV1oP4P6gEbw"""
    return p.stem.split("_")[-1]


def load_classify() -> dict:
    try:
        d = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _by_date(cat: dict, date: str):
    for bv, c in cat.items():
        if c.get("date") == date:
            return bv, c
    return "", {}


def _ep_name(c: dict) -> str:
    no = c.get("no")
    return ("第 %d 期" % no) if no else "集外"


# ── 日志 → 当前期次进度 ───────────────────────────────────────────────
def _parse_cloud_log(path: Path, label: str, cat: dict):
    lines = _tail(path)
    if not lines:
        return None
    # 从后往前找最后一个「集外/期 NN + 日期」标记，它之后的内容才是当前这一期
    head = None
    for i in range(len(lines) - 1, -1, -1):
        if RE_EP.match(lines[i].strip()):
            head = i
            break
    if head is None:
        return None
    date = RE_EP.match(lines[head].strip()).group(2)
    seg = lines[head:]

    dur, done, total, elapsed, finished = 0.0, 0, 0, 0.0, False
    for ln in seg:
        m = RE_DUR.search(ln)
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        m = RE_CHUNK.search(ln)
        if m:
            done, total, elapsed = int(m.group(1)), int(m.group(2)), float(m.group(3))
        if RE_CDONE.search(ln):
            finished = True

    bvid, c = _by_date(cat, date)
    tdir = TMP / ("cloud_%s" % bvid) if bvid else None
    if not total:
        total = int(round((c.get("minutes") or 0) * 60 / CHUNK_CLOUD)) or 0

    age = _age(path)
    running = age < STALL_CLOUD
    # 只数**本轮**产生的切片。同一 bvid 重跑时目录里会留着上一轮的 .txt，
    # 全数进来就出现「日志才 20/76、这里显示 76/76」的假完成。
    # 本轮起点 = 最后一行日志的写入时刻 - 那一行自己声明的已用秒数。
    log_done = done
    if tdir and tdir.is_dir() and elapsed > 0:
        start = _mtime(path) - elapsed
        fresh = sum(1 for t in tdir.glob("*.txt") if _mtime(t) >= start - 5)
    else:
        # elapsed == 0 表示本轮还没打印过任何片进度（还在下载音频）。
        # 这时目录里的 .txt 全是上一轮遗留的，一个都不能算——
        # 否则刚开局就会显示「75/75 片」，和「正在下载」自相矛盾。
        fresh = 0
    # 两个口径都只反映本轮，取大的：日志是循环真实位置（含缓存命中），
    # 目录更新得更勤（每片都写），日志每 10 片才刷一行。
    done = max(log_done, fresh)
    if total:
        done = min(done, total)
    if finished:
        done = total or done

    # elapsed 是「打印那一行时的已用秒数」，日志每 10 片才一行，
    # 直接拿它算倍速会低估。补上从那次打印到现在的时间，才是此刻的真实速度。
    elapsed_eff = elapsed + (age if running and elapsed > 0 else 0)
    audio_done = done * CHUNK_CLOUD
    speed = (audio_done / elapsed_eff) if elapsed_eff > 5 and audio_done else 0.0
    eta = max(0.0, (total - done) * CHUNK_CLOUD / speed) if speed > 0 else 0.0

    # 阶段：download 阶段（下 4 小时音频、拼多P）会几分钟不写一行日志，
    # 按 STALL_CLOUD 判就会误报「卡住」。日志里「准备音频」出现、
    # 但「时长」还没出现，就是在下载，给一个更宽的阈值。
    phase = "asr"
    if any("准备音频" in x for x in seg) and not any("时长" in x for x in seg):
        phase = "fetch"

    recent_err = ""
    for ln in reversed(seg[-10:]):
        if RE_ERR.search(ln):
            recent_err = ln.strip()[:180]
            break
    # finished 优先于 fetch：刚转完一期时，日志里已经开始打下一期的「准备音频」，
    # 但卡片上的 total/done 还是这一期的。不先判 finished，就会出现
    # 「25/25 片已满、状态却写正在下载音频」这种自相矛盾的卡。
    if finished:
        state = "idle"          # 这一期已出稿，等下一轮
    elif phase == "fetch" and age < 1800:
        state = "fetch"
    elif not running:
        state = "stall"
    elif recent_err:
        state = "retry"
    else:
        state = "run"
    err = recent_err if state in ("retry", "stall") else ""
    # 本轮已经放弃过几期。asr_cloud 里 post() 重试 4 次仍失败就抛错，
    # run_episode 整期放弃、main 只 print 一行「出错」就开下一期——
    # 已转的那几十片全丢，这一期回到待办，不留任何标记。
    # 所以「重试中」有时候其实是「已经丢了 3 期」，得数出来。
    lost = sum(1 for ln in seg if "出错" in ln)

    return {
        "kind": "cloud", "label": label, "log": str(path.relative_to(ROOT).as_posix()),
        "date": date, "bvid": bvid, "ep": _ep_name(c),
        "title": c.get("title", ""), "label_media": c.get("label", ""),
        "done": done, "total": total, "chunk": CHUNK_CLOUD,
        "audio_done": audio_done, "audio_total": total * CHUNK_CLOUD,
        "speed": round(speed, 2), "eta": eta,
        "age": round(age), "state": state, "err": err, "lost": lost,
        "logtail": [x.rstrip() for x in seg[-6:]],
    }


def _parse_local_log(path: Path, label: str, cat: dict):
    lines = _tail(path)
    if not lines:
        return None
    ep_i = None
    for i in range(len(lines) - 1, -1, -1):
        if RE_EP.match(lines[i].strip()):
            ep_i = i
            break
    if ep_i is None:
        return None
    date = RE_EP.match(lines[ep_i].strip()).group(2)
    seg = lines[ep_i:]
    pno, done, total, nseg, secs, speed = 0, 0, 0, 0, 0.0, 0.0
    for ln in seg:
        m = RE_LPIECE.search(ln)
        if m:
            pno, done, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
            nseg, secs, speed = int(m.group(4)), float(m.group(5)), float(m.group(6))
    bvid, c = _by_date(cat, date)
    age = _age(path)
    state = "run" if age < STALL_LOCAL else "stall"
    if not total:
        return None
    return {
        "kind": "local", "label": label, "log": str(path.relative_to(ROOT).as_posix()),
        "date": date, "bvid": bvid, "ep": _ep_name(c),
        "title": c.get("title", ""), "label_media": c.get("label", ""),
        "pno": pno, "done": done, "total": total, "chunk": CHUNK_LOCAL,
        "audio_done": done * CHUNK_LOCAL, "audio_total": total * CHUNK_LOCAL,
        "speed": round(speed, 2),
        "eta": ((total - done) * CHUNK_LOCAL / speed) if speed > 0 else 0.0,
        "age": round(age), "state": state, "err": "",
        "logtail": [x.rstrip() for x in seg[-6:]],
    }


def workers(cat: dict) -> list:
    out = []
    # 云端：logs/cloud_w1..w6.log，和 _loop_cloud.sh 的 worker 编号对齐
    for i in range(1, 7):
        p = LOGS / ("cloud_w%d.log" % i)
        if p.exists() and _age(p) < 6 * 3600:
            w = _parse_cloud_log(p, "云端 %d" % i, cat)
            if w:
                out.append(w)
    # 本地：名字不固定，扫一遍挑能解析出片进度的
    for p in sorted(LOGS.glob("*.log")):
        if p.name.startswith("cloud_"):
            continue
        if _age(p) > 12 * 3600:
            continue
        w = _parse_local_log(p, p.stem, cat)
        if w:
            out.append(w)
    # 顺序按「用户此刻最该看谁」：卡住的排第一，其次真正在转的，
    # 然后重试和下载（都在等外部），出稿的沉底。
    # 只按 age 排会让「正在下载」压住「正在转写」——后者才是真的在推进。
    order = {"stall": -1, "run": 0, "retry": 1, "fetch": 2, "idle": 3}
    out.sort(key=lambda w: (order.get(w["state"], 2), w["age"]))
    return out


# ── 最近转出的内容 ────────────────────────────────────────────────────
def live_lines(cat: dict, limit: int = 10) -> list:
    """取最近写盘的那几个切片，按片号给时间码。

    注意这里给的是**未过词表**的原始转写：cache 里存的就是 post() 的原样返回，
    纠正在 asr_cloud.run_episode 里才做、且只进 rows 不回头改 cache。
    保留原始文本反而有用——错字一眼能看出词表还缺什么。
    """
    dirs = [(m, d) for d in TMP.glob("cloud_*")
            if d.is_dir() and (m := _mtime(d)) and time.time() - m < 6 * 3600]
    dirs.sort(reverse=True)
    items = []
    for _m, d in dirs[:3]:
        bv = d.name[6:]
        c = cat.get(bv, {})
        txs = sorted(d.glob("*.txt"), key=_mtime, reverse=True)[:4]
        for t in txs:
            try:
                txt = t.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if not txt:
                continue
            try:
                idx = int(t.stem)
            except ValueError:
                idx = 0
            items.append({
                "bvid": bv, "ep": _ep_name(c), "date": c.get("date", ""),
                "t": idx * CHUNK_CLOUD, "tlabel": fmt_dur(idx * CHUNK_CLOUD),
                "text": txt[:1200], "age": round(time.time() - _mtime(t)),
            })
    items.sort(key=lambda x: x["age"])
    return items[:limit]


# ── 队列总览 ──────────────────────────────────────────────────────────
def queue(cat: dict) -> dict:
    loc = {_bvid_of(p) for p in TRANS.glob("*.done")}
    cld = {_bvid_of(p) for p in CLOUD.glob("*.txt")}
    rows = {"both": 0, "local": 0, "cloud": 0, "none": 0}
    by_label = {"聊天": {"all": 0, "done": 0}, "游戏": {"all": 0, "done": 0}}
    minutes = {"all": 0.0, "done": 0.0}
    for bv, c in cat.items():
        has_l, has_c = bv in loc, bv in cld
        if has_l and has_c:
            rows["both"] += 1
        elif has_l:
            rows["local"] += 1
        elif has_c:
            rows["cloud"] += 1
        else:
            rows["none"] += 1
        lab = c.get("label") or "聊天"
        if lab in by_label:
            by_label[lab]["all"] += 1
            if has_l or has_c:
                by_label[lab]["done"] += 1
        m = float(c.get("minutes") or 0)
        minutes["all"] += m
        if has_l or has_c:
            minutes["done"] += m
    total = len(cat)
    done = total - rows["none"]
    return {
        "total": total, "done": done, "left": rows["none"],
        "pct": round(done * 100.0 / total, 1) if total else 0.0,
        "rows": rows, "by_label": by_label,
        "minutes_all": round(minutes["all"]), "minutes_done": round(minutes["done"]),
        # 剩余音频时长。用户真正要回答的是「今晚能跑完吗」，
        # 只给条数（还剩 83 条）答不了这个问题——83 条可能是 40 小时也可能是 300 小时。
        "hours_left": round(max(0.0, minutes["all"] - minutes["done"]) / 60, 1),
        # 三个口径分开给，别在页面上合成一个数：
        # 逐句稿是交付物，云端粗稿只是 300 秒一段的草稿，两者混算会让人以为快做完了
        # （70 + 87 直接相加得 157，其中 66 条同时有两种稿，被重复计了一次）。
        "done_local": len(loc), "done_cloud": len(cld),
        "cloud_only": rows["cloud"], "none": rows["none"],
    }


def heartbeat() -> dict:
    """整条流水线的心跳：最近一次真正落盘的产出有多久，以及还有没有待办。

    为什么要单独一个函数：三个 worker 各自跑完一期之后都会进入 idle，
    页面上就是三张灰卡「本期已出稿」，看起来一切正常——
    但 _loop_cloud.sh 连续两轮零产出会 break，那时整条线其实是死的。
    只看单个 worker 的状态永远看不出来，只有「有没有新切片落盘」能回答。

    性能：原来是 `for f in d.glob("*.txt"): f.stat()`——云端全量跑完后
    work_audio 下有上万个切片，逐个 stat 在这台机器上要几十秒（杀毒实时扫描
    每个文件的打开），看板因此一直停在骨架屏。切片的生命周期是「新建」，
    新建必然改动所在目录的 mtime，所以看目录 mtime 就够，
    一次 stat 取代一万次。
    """
    ts = 0.0
    for d in TMP.glob("cloud_*"):
        if d.is_dir():
            ts = max(ts, _mtime(d))
    for f in TRANS.glob("*.done"):
        ts = max(ts, _mtime(f))
    pending = 0
    for i in range(1, 4):
        p = ROOT / ("_cloud_todo_%d.txt" % i)
        if p.exists():
            try:
                ids = [x for x in p.read_text(encoding="utf-8").split() if x]
            except OSError:
                ids = []
            if ids:
                pending += len(ids)
    return {
        "last_output_age": round(time.time() - ts) if ts else None,
        "pending": pending,
    }


# ── 健康 ──────────────────────────────────────────────────────────────
def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.12)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _tree_bytes(root: Path) -> int:
    """递归统计目录字节数。要比 rglob+stat 快，避免接口被大目录拖慢。"""
    total = 0
    stack = [str(root)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def health(cat: dict) -> dict:
    loop = LOGS / "cloud_loop.log"
    tail = [x.rstrip() for x in _tail(loop, 8)] if loop.exists() else []
    du = shutil.disk_usage(str(ROOT))
    # 缓存不及时清会堆到几十上百 G。
    # 原来只数 cloud_*/ 下的 wav，漏了根目录的 *_full.wav（合并音频）和 .m4a，
    # 实际 137 G 只报出 47 G——看板把这个数报小了近三倍，会误导清理决策。
    # 用 scandir 递归（entry.stat 走目录项缓存），1600 个文件约 0.2 秒。
    cache_bytes = _tree_bytes(TMP)
    return {
        "loop_age": round(_age(loop)) if loop.exists() else None,
        "loop_tail": tail,
        "disk_free_gb": round(du.free / 2**30, 1),
        "disk_total_gb": round(du.total / 2**30, 1),
        "cache_gb": round(cache_bytes / 2**30, 2),
        "svc": {"8800": _port_open(8800), "8811": _port_open(8811), "8752": _port_open(8752)},
    }


def _waivers() -> set:
    """人工核对过的低覆盖期次。键是 `日期_BV`，和 transcripts 的文件名 stem 一致。

    health_waivers.json 里记着：音频实测一秒不差，短的只是片尾道别/静音/纯音乐，
    VAD 找不到可识别语音。这些期不该被完整度检查标出来——
    否则看板会去催一件已经确认过没问题的事（第 56 期就是这种情况）。
    """
    try:
        w = json.loads((ROOT / "health_waivers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {k for k in w if not str(k).startswith("_")}


# 完整度要读全部 158 个转写 JSON（约 19 MB），一次 0.9 秒左右。
# 它衡量的是历史稿件，两分钟内不会变——缓存住，别每 3 秒轮询都重读一遍。
_INT_CACHE = {"t": 0.0, "v": None}
_INT_TTL = 120


def integrity(cat: dict) -> list:
    """找「写了完成、但内容对不上时长」的稿。

    云端对空文本/静音片是**静默跳过**的：is_noise 判空就不 append 进 rows，
    可 .txt 照写、仍然打印「完成：76 片」。所以片数 100% 不等于内容完整。
    只在覆盖率低于 85% 时才报——正常的全部不显示，
    否则每条都一样，这一栏就成了噪音（这一页只为「出问题」而长）。
    """
    now = time.time()
    if _INT_CACHE["v"] is not None and now - _INT_CACHE["t"] < _INT_TTL:
        return _INT_CACHE["v"]
    bad = []
    waive = _waivers()
    for f in CLOUD.glob("*.json"):
        if f.stem in waive:
            continue
        bv = _bvid_of(f)
        c = cat.get(bv) or {}
        m = float(c.get("minutes") or 0)
        if not m:
            continue
        try:
            n = len(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        exp = max(1, int(round(m * 60 / CHUNK_CLOUD)))
        if n / exp < 0.85:
            bad.append({"bvid": bv, "kind": "云端", "date": c.get("date", ""),
                        "ep": _ep_name(c), "have": n, "expect": exp,
                        "ratio": round(n / exp, 2)})
    for f in TRANS.glob("*.json"):
        if f.stem in waive:
            continue
        bv = _bvid_of(f)
        c = cat.get(bv) or {}
        m = float(c.get("minutes") or 0)
        if not m:
            continue
        try:
            segs = json.loads(f.read_text(encoding="utf-8"))
            end = float(segs[-1].get("end") or 0) if segs else 0.0
        except (OSError, ValueError, IndexError, TypeError):
            continue
        ratio = end / (m * 60)
        if ratio < 0.85:
            bad.append({"bvid": bv, "kind": "逐句", "date": c.get("date", ""),
                        "ep": _ep_name(c), "have": int(end), "expect": int(m * 60),
                        "ratio": round(ratio, 2)})
    bad.sort(key=lambda x: x["ratio"])
    _INT_CACHE["t"] = now
    _INT_CACHE["v"] = bad
    return bad


def probe() -> dict:
    cat = load_classify()
    return {
        "now": int(time.time()),
        "now_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        "workers": workers(cat),
        "live": live_lines(cat),
        "queue": queue(cat),
        "health": health(cat),
        "heartbeat": heartbeat(),
        "integrity": integrity(cat),
    }


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, indent=1))
