# -*- coding: utf-8 -*-
"""把「双轨对照」页导出的逐句修改写回转写稿。

为什么不做成全局替换规则
  页面里改的是**某一句**。把「程度→成都」这种改动升成全局规则，
  会把所有本来就该是「成都」的地方一起改坏。
  所以这里只按 (期次, 时间点) 精确定位到那一行，一条一条改，
  改不中就报出来，绝不做模糊匹配。

  只有重复出现 ≥3 次的同一个改法，才在末尾列成「可考虑升为全局规则」，
  由人来决定，不自动应用——这条是之前踩过坑定下的规矩。

用法：
    python apply_fixes.py 纠错_2026-11-10.json
    python apply_fixes.py 纠错_2026-11-10.json --dry
"""
import argparse
import json
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
BACKUP = ROOT / "_fixes_backup"
LOG = ROOT / "_fixes.log"
TOL = 0.8          # start 允许的误差（秒），页面存的是两位小数


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("json_file")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    src = Path(args.json_file)
    if not src.exists():
        raise SystemExit("找不到 %s" % src)
    payload = json.loads(src.read_text(encoding="utf-8"))
    items = payload.get("items") or []
    if not items:
        raise SystemExit("文件里没有 items")

    # 按文件归组，一次读写一个文件
    by_file = {}
    for it in items:
        by_file.setdefault("%s_%s" % (it["date"], it["bvid"]), []).append(it)

    BACKUP.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    done = miss = 0
    pairs = Counter()
    log_lines = []

    for stem, group in by_file.items():
        p = TRANS / (stem + ".json")
        if not p.exists():
            print("跳过 %s（没有逐句稿）" % stem)
            continue
        rows = json.loads(p.read_text(encoding="utf-8"))
        hit = 0
        for it in group:
            target = float(it["start"])
            best, bestd = None, 1e9
            for r in rows:
                d = abs(float(r.get("start", 0)) - target)
                if d < bestd:
                    best, bestd = r, d
            if best is None or bestd > TOL:
                miss += 1
                log_lines.append("未命中 %s @%.2fs 应为「%s」" % (stem, target, it.get("new")))
                continue
            if best.get("text") == it["new"]:
                continue
            log_lines.append("%s @%.2fs 「%s」→「%s」" % (stem, target, best.get("text"), it["new"]))
            best["text"] = it["new"]
            pairs[(it.get("old", ""), it["new"])] += 1
            hit += 1
            done += 1
        if hit and not args.dry:
            bk = BACKUP / (stem + ".json")
            if not bk.exists():
                shutil.copy2(p, bk)
            p.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            # txt / srt 必须一起重写：Word 文档是拿 txt 生成的，检索和四个页面也读它们。
            # 2026-11-18 踩过——这里原来只写 json，BV14BMB6gEKt 的 json 里「无锡」已经改成
            # 某个专名，txt 和 Word 里还留着旧字，重跑下游也改不回来。
            from apply_terms import dump_sidecars
            dump_sidecars(p, rows)
        if hit:
            print("%s：改 %d 处" % (stem, hit))

    print("\n合计改 %d 处，未命中 %d 处%s" % (done, miss, "（预览，未写盘）" if args.dry else ""))
    if not args.dry and log_lines:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("\n== %s ==\n" % stamp + "\n".join(log_lines) + "\n")

    # 只提示，不自动升级成全局规则
    freq = [(o, n, c) for (o, n), c in pairs.most_common() if c >= 3]
    if freq:
        md = ROOT / "可升级为全局规则的改法.md"
        lines = ["# 可考虑升为全局规则的改法", "",
                 "同一句内改法重复出现 ≥3 次。**没有自动应用**——",
                 "要写成 `rules_reviewed.py` 里的全局替换，得先确认它在别处不会误伤。", ""]
        lines.append("| 原写法 | 改为 | 次数 |")
        lines.append("|---|---|---|")
        for o, n, c in freq:
            lines.append("| %s | %s | %d |" % (o, n, c))
        md.write_text("\n".join(lines), encoding="utf-8")
        print("另有 %d 种改法重复出现，已列到 %s（未自动应用）" % (len(freq), md.name))

    if done and not args.dry:
        print("下一步：跑 refresh.py 把改动并进页面")


if __name__ == "__main__":
    main()
