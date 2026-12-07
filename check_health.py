# -*- coding: utf-8 -*-
"""体检：每期转写是否真的完整、断句是否正常。

为什么需要：`.done` 标记只说明「跑完了」，不说明「跑对了」。
早期 VAD 参数有问题时，一期 90 分钟能被切成 4 段，但照样写出 .done。
这个脚本用两个客观指标把关：

  1. 覆盖率 = 转写末尾时间 / pages.json 里各 P 时长之和
  2. 平均段长 = 覆盖时间 / 段数（正常 2~3 秒，超过 8 秒说明 VAD 没切）

    python check_health.py            # 只报告问题
    python check_health.py --all      # 全部列出
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
T = ROOT / "transcripts"

COV_MIN = 0.92          # 覆盖率低于 92% 视为缺内容
SEG_MAX = 8.0           # 平均段长超过 8 秒视为没切


def load_pages():
    p = ROOT / "pages.json"
    out = {}
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        rows = d if isinstance(d, list) else list(d.values())
        for e in rows:
            b = e.get("bvid")
            if not b:
                continue
            out[b] = sum(float(x.get("duration") or 0) for x in (e.get("pages") or []))

    # 回退：扩量队列那 105 条集外稿不在 pages.json 里。缺了标称时长，
    # main() 里 `cov = end/total if total else 1.0` 就会把缺失当成 100% 及格，
    # 于是整批新稿子一条都没被体检过——2026-06-03 那期只转出 77 分钟/119 分钟，
    # 却报「健康」。这里用 classify.json 的标称时长兜底（它覆盖全部 175 条）。
    c = ROOT / "classify.json"
    if c.exists():
        d = json.loads(c.read_text(encoding="utf-8"))
        for b, e in (d.items() if isinstance(d, dict) else []):
            if not b or b in out or not isinstance(e, dict):
                continue
            mins = float(e.get("minutes") or 0)
            if not mins and e.get("length"):
                parts = [int(x) for x in str(e["length"]).split(":")]
                while len(parts) < 3:
                    parts.insert(0, 0)
                mins = parts[0] * 60 + parts[1] + parts[2] / 60.0
            if mins > 0:
                out[b] = mins * 60
    return out


def load_waivers():
    """已人工核对、确认「音频完整但片尾没人声」的期次。

    没有这份清单，那几条覆盖率 80-92% 的稿子会每次体检都报一次，
    报久了就没人看报告了——真出问题那次也会被当成老噪音跳过。
    豁免只对「覆盖率」生效，段长异常不豁免。
    """
    p = ROOT / "health_waivers.json"
    if not p.exists():
        return {}
    try:
        return {k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items()
                if not k.startswith("_")}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    pages = load_pages()
    waivers = load_waivers()
    bad = []
    waived = []
    ok = 0
    for js in sorted(T.glob("*.json")):
        stem = js.stem
        rows = json.loads(js.read_text(encoding="utf-8"))
        if not rows:
            bad.append((stem, "空文件", 0, 0, 0))
            continue
        end = float(rows[-1].get("end") or 0)
        n = len(rows)
        bvid = stem.split("_")[-1]
        total = pages.get(bvid) or 0
        cov = (end / total) if total else 1.0
        avg = end / n if n else 0
        prob = []
        seg_bad = avg > SEG_MAX
        if cov < COV_MIN:
            prob.append("覆盖 %.0f%%" % (cov * 100))
        if seg_bad:
            prob.append("平均 %.1fs/段" % avg)
        if prob:
            if not seg_bad and stem in waivers:
                waived.append((stem, prob[0], waivers[stem].get("reason") or ""))
            else:
                bad.append((stem, "、".join(prob), end, total, avg))
        else:
            ok += 1
            if a.all:
                print("OK   %-34s %5.0fmin  %5d段  %.1fs" % (stem, end / 60, n, avg))
    print("\n健康 %d 期，有问题 %d 期，已确认豁免 %d 期" % (ok, len(bad), len(waived)))
    for s, p, end, tot, avg in bad:
        print("  问题 %-34s %s（覆盖 %.0f/%0.0fs）" % (s, p, end, tot))
    for s, p, why in waived:
        print("  豁免 %-34s %s —— %s" % (s, p, why))


if __name__ == "__main__":
    main()
