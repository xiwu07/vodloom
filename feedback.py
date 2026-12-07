# -*- coding: utf-8 -*-
"""看一眼意见箱收到了什么。

页面上的意见箱把内容写进 logs/feedback.json，界面上故意没有「查看」入口——
那是给自己看的东西，摆在页面上只会多一个没人点的按钮。

    python feedback.py            # 最近 20 条
    python feedback.py --all      # 全部
    python feedback.py --open     # 只看还没处理过的（读过就记一笔）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FB = ROOT / "logs" / "feedback.json"
SEEN = ROOT / "logs" / "feedback_seen.json"


def load() -> list[dict]:
    if not FB.exists():
        return []
    try:
        data = json.loads(FB.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit("logs/feedback.json 坏了（第 %d 行）：%s" % (e.lineno, e.msg))
    return data if isinstance(data, list) else []


def main() -> int:
    argv = sys.argv[1:]
    items = load()
    if not items:
        print("还没有意见。")
        return 0

    if "--open" in argv:
        seen = []
        if SEEN.exists():
            try:
                seen = json.loads(SEEN.read_text(encoding="utf-8"))
            except Exception:
                seen = []
        fkey = lambda x: x.get("t", "") + "|" + x.get("text", "")[:30]
        fresh = [x for x in items if fkey(x) not in set(seen)]
        show = fresh
        print("未处理 %d 条（共 %d）\n" % (len(fresh), len(items)))
    else:
        show = items if "--all" in argv else items[-20:]
        if len(show) != len(items):
            print("最近 %d 条（共 %d，--all 看全部）\n" % (len(show), len(items)))

    for x in show:
        print("%s  [%s]  %s" % (x.get("t", "?"), x.get("kind", "?"), x.get("page", "")))
        body = (x.get("text") or "").strip().replace("\n", "\n    ")
        print("    " + body)
        if x.get("contact"):
            print("    回：%s" % x["contact"])
        print()

    if "--open" in argv and show:
        # 读过就记下来，下次 --open 不会再冒出来
        keys = [fkey(x) for x in items]
        SEEN.write_text(json.dumps(keys[-500:], ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
