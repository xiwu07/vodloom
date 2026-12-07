# -*- coding: utf-8 -*-
"""把 corrections_rules 里的规则应用到全部已有转写（逐句稿 + 云端粗稿）。

为什么单独写一个：规则库一直是「边聊边加」，却只有一个历史批量脚本能落地，
新增的规则永远碰不到旧稿，下次审计又把同一批变体报一遍。
这个脚本是幂等的——规则是「错写法 → 正确写法」，正确写法不会再被命中。

    python apply_terms.py --dry     # 只统计会改多少，不落盘
    python apply_terms.py           # 执行，备份到 _corrections_backup/<时间>/
"""
import argparse
import json
import shutil
import time
from pathlib import Path

import corrections_rules as CR
from cloud_clean import clean
from terms_rules import CONTEXTUAL, RULES, _mask, _unmask

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
CLOUD = TRANS / "_cloud"
BACKUP = ROOT / "_corrections_backup"
LOG = ROOT / "_corrections.log"


def rule_hits(text, counter):
    # 保护片段先摘出来，否则「张心 → 张昕」会连带改掉三字名「张心怡」
    text, holes = _mask(text)
    for a, b in sorted(list(RULES.items()) + list(CONTEXTUAL.items()),
                       key=lambda kv: -len(kv[0])):
        n = text.count(a)
        if n:
            counter[a] = counter.get(a, 0) + n
            text = text.replace(a, b)
    return _unmask(text, holes)


def fmt(t):
    t = int(t or 0)
    return "%02d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def srt_time(t):
    t = max(0.0, float(t or 0))        # 有的旧行没有 end 字段
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return ("%02d:%02d:%06.3f" % (h, m, s)).replace(".", ",")


def dump_sidecars(f, rows):
    """json 改了，txt / srt 必须一起重写——Word 是用 txt 生成的，漏掉就不一致。"""
    f.with_suffix(".txt").write_text(
        "".join("[%s] %s\n" % (fmt(r.get("start", 0)), r.get("text", "")) for r in rows),
        encoding="utf-8")
    f.with_suffix(".srt").write_text(
        "".join("%d\n%s --> %s\n%s\n\n"
                % (i, srt_time(r.get("start", 0)), srt_time(r.get("end", 0)), r.get("text", ""))
                for i, r in enumerate(rows, 1)),
        encoding="utf-8")


def dump_cloud_txt(f, rows):
    """云端粗稿的 .txt：每 5 分钟一行，`[时:分:秒] 文本`。

    出口只有这一处和 _rebuild_cloud_txt.py，两边都要过 cloud_clean，
    否则换个脚本重写，假名碎片又回来了。
    """
    f.with_suffix(".txt").write_text(
        "".join("[%s] %s\n" % (fmt(r.get("start", 0)), clean(r.get("text", ""))) for r in rows),
        encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    files = sorted(TRANS.glob("*.json")) + sorted(CLOUD.glob("*.json"))
    files = [f for f in files if f.name != ".json"]
    hits, changed_files, changed_rows = {}, 0, 0

    if not args.dry:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for f in files:
            dst = BACKUP / stamp / f.parent.name
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / f.name)

    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        rows = d["segments"] if isinstance(d, dict) and "segments" in d else d
        if not isinstance(rows, list):
            continue
        n_file = 0
        for r in rows:
            t = r.get("text", "")
            if not t:
                continue
            nt = rule_hits(t, hits)
            if nt != t:
                n_file += 1
                r["text"] = nt
        if n_file:
            changed_files += 1
            changed_rows += n_file
            if not args.dry:
                f.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                             encoding="utf-8")
                if f.parent == TRANS:          # 本地稿：txt + srt
                    dump_sidecars(f, rows)
                else:
                    # 云端粗稿只留 txt（[时:分:秒] 文本），没有 srt。
                    # 原来这行写的是「云端粗稿没有 txt」，是错的：_cloud 下确实有
                    # 每期一个 .txt，结果 json 改了、txt 没改，检索时会翻出旧写法。
                    dump_cloud_txt(f, rows)

    tag = "预览" if args.dry else "已改"
    print("%s：%d 个文件、%d 段" % (tag, changed_files, changed_rows))
    for a, n in sorted(hits.items(), key=lambda kv: -kv[1]):
        print("  %-14s → %-10s %d 处" % (a, (RULES.get(a) or CONTEXTUAL[a]), n))

    if not args.dry and hits:
        with LOG.open("a", encoding="utf-8") as fp:
            fp.write("\n## %s apply_terms\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            for a, n in sorted(hits.items(), key=lambda kv: -kv[1]):
                fp.write("- %s → %s：%d\n" % (a, RULES.get(a) or CONTEXTUAL[a], n))


if __name__ == "__main__":
    main()
