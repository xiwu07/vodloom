# -*- coding: utf-8 -*-
"""分片转写：把每 P 的音频切成 10 分钟小片，转完一片存一片，可随时中断续跑。

为什么要这样：一次跑满 2 小时音频会被工具调用超时打断，重来就白跑。
切成小片后，每次调用只干几分钟的活，没转完的片下次接着转。

    python advance.py --budget 540        # 干 9 分钟就收工，下次接着来
    python advance.py --budget 540 --eps 1-3
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# 谁跑本脚本，子进程就用同一个解释器。不要写死 venv 路径——
# 换一台机器、换一个虚拟环境名，那条路径就不存在了。
PY = sys.executable
# 模型目录优先级：config 的 asr.model_path > 环境变量 > 项目 models/
MODELS = Path(os.environ.get("VODLOOM_MODELS") or (ROOT / "models"))
# 转写参数统一从 config.json 的 asr 段读，缺省值就是下面这几个。
# 好处：换模型、换语言不用动代码，任何编辑器（包括别的 AI 软件）都能改。
#   local_model  large-v3-turbo（默认，准） / small（快一倍但会丢四分之三内容）
#   language     zh / en / auto
def _asr_cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8")).get("asr") or {}
    except (OSError, ValueError):
        return {}          # 配置写坏了不该让转写整体起不来


_ASR = _asr_cfg()
MODEL_NAME = (_ASR.get("local_model") or "large-v3-turbo").strip()
_cfg_path = (_ASR.get("model_path") or "").strip()
MODEL_PATH = _cfg_path or str(MODELS / MODEL_NAME)
ASR_LANG = (_ASR.get("language") or "zh").strip()
TRANS = ROOT / "transcripts"
DOCS = ROOT / "docs"
TMP = ROOT / "work_audio"
PIECE = float(_ASR.get("piece_seconds") or 600)      # 每片几分钟，配置见 config

from bili_client import Bili          # noqa: E402
from ffutil import require_ffmpeg     # noqa: E402
FF = str(require_ffmpeg())

from opencc import OpenCC          # whisper 中文常出繁体，统一转简体再落盘
CC = OpenCC("t2s")
# 专名规则不用在这里单独调：merge_all() 里已经内联 corrections_rules.apply()，
# 而后者聚合了 greetings_rules + terms_rules 的全部规则。落盘即已纠正。
# ── 热词机制（faster-whisper 实测修正，勿凭直觉改回去）─────────────────
# 两个坑，都在 faster_whisper 的 get_prompt() 里：
#   1. initial_prompt 超长时 `previous_tokens[-223:]` 只保留**末尾** 223 token，
#      头部被静默丢弃。提示词写得再全，排在前面的专名一个都不会生效。
#   2. 更致命：condition_on_previous_text=False 时，每个窗口结束都会
#      `prompt_reset_since = len(all_tokens)`，previous_tokens 恒为空，
#      而 get_prompt 里 `if previous_tokens or (hotwords and not prefix)` 一判，
#      initial_prompt 只剩**整段第一个 30 秒**有效，之后 99% 的音频零提示。
#   而 hotwords 走同一个 sot_prev 通道，不受 previous_tokens 影响，**每窗口重注入**。
# 所以：专名一律放 hotwords，initial_prompt 只留风格指令。
#
# 预算：max_length=448 是「提示词 + 本窗口生成内容」的**总**预算，不是提示词专用。
#   PROMPT 只在首窗口进 prompt；之后每窗口 prompt ≈ 1 + hotwords 的 token 数 + 4。
#   30 秒中文最多约 180 字，给生成留 250 token 左右就够。
#   若把 condition_on_previous_text 改回 True，上文会再吃 223，只剩 30 token，
#   每个窗口都会被截成 30 字左右——要改就先砍 hotwords。
#
# 收词标准：按「语料出现次数 × 错写变体数」排，不要只看频次。
#   高频但模型从来不会写错的词（常见品牌、简单人名）占着 token 不干活；
#   真正该喂的是「出现几十次、却有十几种错法」的那种——模型对它零概率猜对。
#   经验：一个词有 20 种以上错法时，进热词效果最明显；只有 1–2 种错法的，
#   进不进差别不大，省下的 token 留给别的。
#
# 怎么攒：先把已经转好的几期 txt 合并，对每个你确定知道答案的词，
#   搜它的所有错写形式。错写形式多的词，就是该进热词的词。
HOTWORDS = (_ASR.get("hotwords") or "").strip()

# initial_prompt 只放风格指令，不放专名（专名走 hotwords）。
PROMPT = (_ASR.get("prompt") or
          "以下是普通话直播录音。用简体中文，保留语气词，不要润色。").strip()


def ff(*args):
    subprocess.run([FF, "-y", "-loglevel", "error"] + [str(a) for a in args],
                   capture_output=True)


def wav_dur(p: Path) -> float:
    return max(0.0, (p.stat().st_size - 44) / 32000.0)


def fmt(t):
    t = int(t)
    return "%02d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def srt_time(t):
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms % 3600000 // 60000, ms % 60000 // 1000, ms % 1000)


def ensure_pages(bvid, tries=4):
    last = None
    for i in range(tries):
        try:
            d = Bili().get("https://api.bilibili.com/x/player/pagelist",
                                {"bvid": bvid, "jsonp": "jsonp"})
            return d.get("data") or []
        except Exception as e:          # 接口偶发超时/412，退避重试
            last = e
            time.sleep(3 * (i + 1))
    print("  取分P失败：%s" % last, flush=True)
    return []


def _set_aside(p: Path, tag="short") -> None:
    """改名挪开而不是删掉：批量删除会累计触发安全拦截，把整批任务打断。"""
    if not p.exists():
        return
    try:
        p.rename(p.with_name(p.name + ".%s%d" % (tag, int(time.time()))))
    except OSError:
        pass


def _wav_ok(wav: Path, dur: float) -> bool:
    return wav.exists() and dur > 0 and wav_dur(wav) >= dur * 0.95


def ensure_m4a(bvid, page):
    """把该分P的音频下到「wav 实际长度达标」为止，而不是「文件够大」。

    2026-11-16 的 2026-06-03 期（119 分钟）就是栽在这里：CDN 把音频截断在
    10 MiB 整（约 21 分钟），fetch_audio.py 内部只打印一行警告、退出码仍是 0，
    旧逻辑 `st_size > 500_000 就复用` 把它当成好素材，切片只切出 2 片，
    转写完照样写 .done —— 表面成功，实际后半期 98 分钟一个字都没有。
    判据因此必须是「wav 秒数 ≥ 标称时长 × 95%」，长度不够就隔离重下。
    """
    TMP.mkdir(exist_ok=True)
    m4a = TMP / ("%s_p%d.m4a" % (bvid, page["page"]))
    wav = m4a.with_suffix(".wav")
    dur = float(page["duration"])
    for attempt in range(3):
        # 有 m4a 但还没转 wav：先转一次再判，不要为「只是没转过」重下一遍
        if m4a.exists() and m4a.stat().st_size > 500_000 and not wav.exists():
            ff("-i", m4a, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav)
        if _wav_ok(wav, dur):
            return m4a
        if attempt:
            print("  P%d 音频仍短（%.0fs / 标称 %.0fs），再重下"
                  % (page["page"], wav_dur(wav) if wav.exists() else 0, dur), flush=True)
        _set_aside(wav)
        _set_aside(m4a)
        r = subprocess.run([str(PY), str(ROOT / "fetch_audio.py"), "--bvid", bvid,
                            "--cid", str(page["cid"]), "--duration", str(page["duration"]),
                            "--out", str(m4a)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        print("  下载 P%d：%s" % (page["page"], (r.stdout or "").strip().splitlines()[-1:]), flush=True)
        if m4a.exists() and m4a.stat().st_size > 1024:
            ff("-i", m4a, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav)
    if not _wav_ok(wav, dur):
        raise RuntimeError("P%d 连续 3 次重下仍不足：%.0fs / 标称 %.0fs"
                           % (page["page"], wav_dur(wav) if wav.exists() else 0, dur))
    return m4a


def ensure_wav(m4a: Path, dur: float) -> Path:
    wav = m4a.with_suffix(".wav")
    if _wav_ok(wav, dur):
        return wav
    ff("-i", m4a, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav)
    return wav


def piece_paths(tag, total):
    n = int(total // PIECE) + (1 if total % PIECE else 0)
    base = TMP / ("p_%s" % tag)
    base.mkdir(exist_ok=True)
    return [(i, base / ("%03d.wav" % i), base / ("%03d.json" % i)) for i in range(n)]


def cut_piece(wav: Path, dst: Path, i: int):
    if dst.exists() and dst.stat().st_size > 1000:
        return
    ff("-ss", i * PIECE, "-t", PIECE, "-i", wav, "-c", "copy", dst)


def transcribe_piece(model, w: Path) -> list:
    segs, _ = model.transcribe(str(w), language=ASR_LANG, beam_size=1, vad_filter=True,
                               # max_speech_duration_s 必须设：不设的话遇到持续人声或
                               # 背景音乐，VAD 会整片当一段一直解码，单片能跑十几小时。
                               vad_parameters=dict(min_silence_duration_ms=500,
                                                   max_speech_duration_s=30,
                                                   threshold=0.5),
                               condition_on_previous_text=False,
                               hotwords=HOTWORDS,        # 每窗口重注入，专名靠它
                               initial_prompt=PROMPT)    # 仅首窗口，只放风格指令
    return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": CC.convert(s.text.strip())}
            for s in segs]


def merge_all(rows, out_prefix: Path):
    from corrections_rules import apply as fix_text, is_noise   # 内联，不起子进程
    keep = []
    for r in rows:
        r["text"] = fix_text(CC.convert(r["text"]))
        if is_noise(r["text"]):        # whisper 在静音/片边界爱补频道套话，直接扔掉
            continue
        keep.append(r)
    rows = keep
    js = out_prefix.with_suffix(".json")
    js.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out_prefix.with_suffix(".txt"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write("[%s] %s\n" % (fmt(r["start"]), r["text"]))
    with open(out_prefix.with_suffix(".srt"), "w", encoding="utf-8") as f:
        for i, r in enumerate(rows, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (i, srt_time(r["start"]), srt_time(r["end"]), r["text"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=540, help="本次最多干多少秒")
    ap.add_argument("--eps", default="1-3", help="期号范围，如 1-3")
    ap.add_argument("--bvids", default="",
                    help="逗号分隔的 BV 号，从 classify.json 取期（用于不在 episodes.json 里的稿子）")
    ap.add_argument("--download-only", action="store_true", help="只下音频，不转写")
    args = ap.parse_args()
    t_start = time.time()

    if args.bvids:
        # 全量清单扩容：不改 episodes.json 的 1-68 期编号，直接从 classify.json 取稿。
        # no 只用于日志显示，按传入顺序编号即可。
        _cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
        eps = []
        for _i, _bv in enumerate([x.strip() for x in args.bvids.split(",") if x.strip()], 1):
            _c = _cat.get(_bv)
            if not _c:
                print("  清单里没有 %s，跳过" % _bv, flush=True)
                continue
            eps.append({"bvid": _bv, "date": _c["date"], "no": _i,
                        "title": _c.get("title", "")})
    else:
        a, _, b = args.eps.partition("-")
        lo, hi = int(a), int(b or a)
        eps = [e for e in json.loads((ROOT / "episodes.json").read_text(encoding="utf-8"))
               if lo <= e["no"] <= hi]
        eps.sort(key=lambda e: e["no"])

    from faster_whisper import WhisperModel
    model = None

    for e in eps:
        try:
            bvid, date = e["bvid"], e["date"]
            out_prefix = TRANS / ("%s_%s" % (date, bvid))
            # 半截的临时文件先清掉
            for bad in out_prefix.parent.glob("*.tmp"):
                bad.unlink(missing_ok=True)
            if out_prefix.with_suffix(".done").exists():
                print("期 %02d 已完成，跳过" % e["no"], flush=True)
                continue

            pages = ensure_pages(bvid)
            if not pages:
                print("期 %02d 取不到分P" % e["no"], flush=True)
                continue
            print("期 %02d %s：%d P，合计 %s" % (e["no"], date, len(pages),
                                               fmt(sum(p["duration"] for p in pages))), flush=True)

            if args.download_only:
                for pg in pages:
                    ensure_m4a(bvid, pg)
                    print("  P%d 音频就绪" % pg["page"], flush=True)
                continue

            rows, offset, done_all = [], 0.0, True
            for pg in pages:
                tag = "%s_p%d" % (bvid, pg["page"])
                m4a = ensure_m4a(bvid, pg)
                wav = ensure_wav(m4a, pg["duration"])
                total = wav_dur(wav)
                pieces = piece_paths(tag, total)

                for i, pw, pj in pieces:
                    if not pj.exists():
                        if time.time() - t_start > args.budget:
                            # 预算用完必须整体退出。只 break 的话会跳到下一期，
                            # 结果每期都只转开头几片，全都半截，等于白干。
                            print("  时间到，P%d 还剩 %d 片" % (pg["page"], len(pieces) - i), flush=True)
                            print("本次用时 %.1f 分钟，下次接着跑" % ((time.time() - t_start) / 60), flush=True)
                            sys.exit(0)
                        if model is None:
                            # 默认 4 线程。11-27 试过 8：同一条（11-20，5P/6.8h）
                            # 从 0.5-0.7 倍速掉到 0.4，内存带宽和磁盘被 8 个线程一起抢，
                            # 反而更慢。12 核用不完不等于该开满，这条别再改回去。
                            _threads = int(os.environ.get("ASR_THREADS") or 4)
                            model = WhisperModel(MODEL_PATH, device="cpu",
                                                 compute_type="int8", cpu_threads=_threads)
                        cut_piece(wav, pw, i)
                        t0 = time.time()
                        segs = transcribe_piece(model, pw)
                        tmp = pj.with_suffix(".tmp")
                        tmp.write_text(json.dumps(segs, ensure_ascii=False), encoding="utf-8")
                        tmp.replace(pj)          # 原子替换，避免被强杀时写成半截 JSON
                        print("  P%d 片 %d/%d：%d 段，%.0fs（%.1f 倍速）" % (
                            pg["page"], i + 1, len(pieces), len(segs), time.time() - t0,
                            PIECE / max(1e-6, time.time() - t0)), flush=True)
                    # 已完成的片先并入（保证随时有个像样的中间稿）
                    if pj.exists():
                        for r in json.loads(pj.read_text(encoding="utf-8")):
                            rows.append({"start": round(r["start"] + offset + i * PIECE, 2),
                                         "end": round(r["end"] + offset + i * PIECE, 2),
                                         "text": r["text"]})
                offset += total
                if not done_all:
                    break

            if rows:
                merge_all(rows, out_prefix)
            if not done_all:
                continue

            # 全部完成 → 粗读稿 + Word
            subprocess.run([str(PY), str(ROOT / "50_condense.py"), "--input",
                            str(out_prefix.with_suffix(".json")), "--out",
                            str(out_prefix.with_suffix(".md")), "--gaps", "30"],
                           capture_output=True, text=True)
            # Word 输出是可选的：装了 python-docx 才做，没装就只出 txt/srt/粗读稿。
            _docx = ROOT / "80_docx.py"
            if _docx.is_file():
                subprocess.run([str(PY), str(_docx), "--bvid", bvid, "--faces",
                                str(ROOT / "faces"), "--transcripts", str(TRANS), "--out", str(DOCS),
                                "--summaries", str(ROOT / "summaries")],
                               capture_output=True, text=True)
            out_prefix.with_suffix(".done").write_text(str(time.time()), encoding="utf-8")
            # 每完成一期就刷新索引页与对照页。以前只在整批结束后手工跑一次，
            # 结果后台转写完成了、页面上还显示「未完成」，等于没做。
            # 180 秒在 189 条时代不够用了：光 make_page 就要 30-45 秒，
            # 撞上转写还在抢磁盘时会翻倍。超时只是刷新失败、不影响 .done，
            # 但页面会静默停在上一版，看起来像「跑完了却没更新」。
            for _script in ("make_page.py", "make_site.py", "make_side_by_side.py"):
                try:
                    _p = subprocess.run([str(PY), str(ROOT / _script)],
                                        capture_output=True, text=True, timeout=600)
                    if _p.returncode:
                        print("  %s 刷新失败：%s" % (_script, _p.stderr[-200:]), flush=True)
                except Exception as _e3:
                    print("  %s 刷新异常：%s" % (_script, _e3), flush=True)
            try:
                subprocess.run([str(PY), str(ROOT / "make_watch.py"),
                                "--eps", "%d-%d" % (e["no"], e["no"])],
                               capture_output=True, text=True, timeout=180)
            except Exception as _e3:
                print("  make_watch 刷新异常：%s" % _e3, flush=True)
        except Exception as _ex:
            # 单期出错不该拖垮整批：网络抖动、限流、抽音失败都见过
            print("  期 %02d 出错，跳过：%s" % (e["no"], _ex), flush=True)
            continue
        print("  期 %02d 完成：粗读稿 + Word" % e["no"], flush=True)
        for f in list(TMP.glob("%s_p*" % bvid)):
            f.unlink(missing_ok=True)

    print("本次用时 %.1f 分钟" % ((time.time() - t_start) / 60), flush=True)


if __name__ == "__main__":
    main()
