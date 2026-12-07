# -*- coding: utf-8 -*-
"""一条命令把「转写结果」同步到四个页面，或者只报一句进度。

为什么需要它：`.done` 一变，得按顺序跑
`classify.py --no-segments` → `make_page` → `make_catalog` → `make_site` → `make_watch --all`。
漏掉第一步，三个页面的「待转写」数就互相打架 —— 11-14 已经踩过一次，
主索引写 37、全量清单写 34，原因就是 `has_transcript` 是扫 `.done` 算出来的、不会自己更新。

    python sync_all.py            # 跑完整同步链
    python sync_all.py --status   # 只看进度，不动文件
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
LOGS = ROOT / "logs"

from config import CFG  # noqa: E402  首页文件名跟着配置走，别写死

STEPS = [
    ("重算分类与 has_transcript", ["classify.py", "--no-segments"]),
    ("期次索引", ["make_page.py"]),
    ("全量清单", ["make_catalog.py"]),
    ("双轨总览", ["make_site.py"]),
    ("逐句对照页", ["make_watch.py", "--all"]),
    ("源码页与源码包", ["make_source.py"]),
]


def done_count() -> int:
    return len(list(TRANS.glob("*.done")))


def last_activity() -> tuple[float, str]:
    """最近一次转写日志的 (距今秒数, 最后一行)。没日志就返回 (-1, '')。"""
    logs = sorted(LOGS.glob("run_*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return -1.0, ""
    p = logs[-1]
    age = time.time() - p.stat().st_mtime
    try:
        tail = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        return age, (tail[-1].strip() if tail else "")
    except OSError:
        return age, ""


def status() -> int:
    # 口径按全量 175 条算，不再只看 episodes.json 的 68 期：
    # 云端批次跑完后，105 条「其他投稿」也有稿了，只报 68 期会让人以为还有一半没做。
    try:
        cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
    except Exception:
        cat = {}
    total = len(cat) or 175
    n_line = sum(1 for v in cat.values() if v.get("has_transcript"))
    n_cloud = sum(1 for v in cat.values() if v.get("has_cloud") and not v.get("has_transcript"))
    n_none = total - n_line - n_cloud
    age, line = last_activity()

    print("逐句稿 %d / %d ｜ 云端粗稿 %d ｜ 待转写 %d"
          % (n_line, total, n_cloud, n_none))
    if age < 0:
        print("还没跑过本地转写")
    elif age < 600:
        print("本地转写日志 %d 秒前还在动 —— 在跑" % age)
    elif age < 3600:
        print("本地转写日志 %.0f 分钟没动 —— 可能停了，去查进程" % (age / 60))
    else:
        print("本地转写日志 %.1f 小时没动（云端批次已跑完时这是正常状态）" % (age / 3600))
    if line:
        print("最后一行：%s" % line[:90])

    # 页面是不是落后于数据：比 mtime，不用解析 HTML
    idx = ROOT / CFG["files"]["index"]
    srcs = [p for p in (TRANS.glob("*.done"))] + list((TRANS / "_cloud").glob("*.json"))
    if idx.exists() and srcs:
        newest = max(p.stat().st_mtime for p in srcs)
        if idx.stat().st_mtime < newest:
            print("页面比最新的稿子旧 —— 跑一次 `python sync_all.py` 补上")
        else:
            print("页面已是同步后的版本")
    return 0


def main() -> int:
    if "--status" in sys.argv:
        return status()

    for name, args in STEPS:
        cmd = [sys.executable] + args
        t0 = time.time()
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        tail = (r.stdout or r.stderr or "").strip().splitlines()
        tail = tail[-1] if tail else ""
        print("[%s] %-22s %5.1fs  %s"
              % ("OK " if r.returncode == 0 else "FAIL", name, time.time() - t0, tail[:70]))
        if r.returncode != 0:
            print("      命令：%s" % " ".join(args))
            return r.returncode
    print("\n完成。%d 期有逐句稿。" % done_count())
    return 0


if __name__ == "__main__":
    sys.exit(main())
