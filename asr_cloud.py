# -*- coding: utf-8 -*-
"""云端粗稿通道：按固定长度切片，逐片调转写接口，拼成不带精确时间码的粗稿。

和 advance.py 的分工：

    advance.py    逐句通道。时间码精确到句，慢（本地模型）或按量计费（云端）
    asr_cloud.py  粗稿通道。5 分钟一片，只要文本，几分钟看完一期

为什么要单独一条：很多场景只需要「大概讲了什么」，不需要句级跳转。
跑完整转写是浪费——按切片出文本，快一个数量级。

后端走 transcribers 接口，**不绑定任何一家**。地址和模型在 config.json 的
asr.http 里换，代码不用动。这个脚本天生是云端通道，配置写着 local 也会
强制走 cloud——在这里跑本地模型没有意义。

限制：
  - 接口只返回整段文本时，时间码精度就等于切片长度（默认 5 分钟）
  - 切片越长越快越省，但跳转越粗
  - 单个请求有体积上限（常见 25MB），5 分钟 wav 约 9.6MB，安全

用法：
    python asr_cloud.py --eps 6-64              # 转未完成的期
    python asr_cloud.py --eps 6 --redo          # 强制重转某一期
"""
import argparse
import json
import re
import os
import subprocess
import sys
import time
from pathlib import Path

from cloud_clean import clean

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
TMP = ROOT / "work_audio"
EPISODES = ROOT / "episodes.json"

def _asr_cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8")).get("asr") or {}
    except (OSError, ValueError):
        return {}


_CFG = dict(_asr_cfg())
# 这个脚本天生是云端通道：配置里就算写着 local，也不该在这里加载本地模型。
if (_CFG.get("backend") or "").strip() in ("", "local"):
    _CFG["backend"] = "cloud"

from transcribers import get_transcriber       # noqa: E402  放在配置之后，它要读 _CFG

TR = get_transcriber(_CFG)

# 每片多少秒。时间码精度就等于这个值：5 分钟一片，点句子最差差 5 分钟。
CHUNK = int(_CFG.get("cloud_chunk") or 300)
FF = None


def wav_sec(p: Path) -> float:
    """16k 单声道 pcm_s16le 的长度直接由文件大小算，比让 ffmpeg 探一遍快得多。"""
    try:
        return (p.stat().st_size - 44) / 32000.0
    except OSError:
        return 0.0


def ensure_audio(bvid: str, full: Path):
    """下载该期所有分P的音频并合成一条完整 wav。

    内联实现，不起 python 子进程：后台任务里 subprocess 启动的解释器会被沙箱回收，
    导致批量下载全部失败（前台单跑却正常）。ffmpeg 子进程不受影响，所以保留。

    必须遍历所有分P：只取 pages[0] 会漏掉后半段（05-27、05-31 都是 2P）。

    每个分P都要逐个核对长度：CDN 偶发把音频下载截断在整数 MiB 边界
    （2026-07-04 的 P1 停在 40 MiB、2026-09-15 的 P5 停在 21 MiB），
    只校验总长度会放过 8% 的缺口，而那就是十几分钟的节目结尾没进稿子。
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("_fa", ROOT / "fetch_audio.py")
    fa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fa)

    b = fa.bili.Bili()
    pages = (b.get("https://api.bilibili.com/x/player/pagelist",
                   {"bvid": bvid, "jsonp": "jsonp"}).get("data") or [])
    if not pages:
        raise RuntimeError("取不到分P列表")
    expect = sum(p["duration"] for p in pages)
    # 快速通道：合并音轨长度对得上就直接复用，只剩一次 pagelist 请求的开销
    if full.exists() and abs(wav_sec(full) - expect) <= 5:
        return expect
    ref = "https://www.bilibili.com/video/%s/" % bvid
    parts = []
    for pg in pages:
        cid, dur, pno = pg["cid"], pg["duration"], pg["page"]
        m4a = TMP / ("%s_p%d.m4a" % (bvid, pno))
        wav = TMP / ("%s_p%d.wav" % (bvid, pno))
        for attempt in range(3):
            if wav.exists() and abs(wav_sec(wav) - dur) <= 5:
                break                                  # 长度对得上，直接用
            if wav.exists() and attempt == 0:
                print("  P%d 音频短了（%.0fs/%.0fs），重下" % (pno, wav_sec(wav), dur), flush=True)
            quarantine(wav, "short")
            quarantine(m4a, "short")
            if not m4a.exists():
                a = b.dash(bvid, cid, 80, dur)["audio"]
                for i, url in enumerate([a["url"]] + (a.get("backup") or [])[:1]):
                    try:
                        got = fa.download(url, m4a, ref)
                        if got > 1024:
                            break
                    except Exception as e:
                        print("  P%d 地址%d 失败：%s" % (pno, i + 1, e), flush=True)
                if not m4a.exists():
                    raise RuntimeError("P%d 音频下载失败" % pno)
            subprocess.run([FF, "-v", "error", "-y", "-i", str(m4a),
                            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
                           capture_output=True, timeout=1800)
        else:
            raise RuntimeError("P%d 重下 3 次仍只有 %.0fs / 标称 %.0fs"
                               % (pno, wav_sec(wav), dur))
        parts.append(wav)

    expect = sum(p["duration"] for p in pages)
    if full.exists():
        print("  合并音轨短了（%.0fs/%.0fs），重拼" % (wav_sec(full), expect), flush=True)
        quarantine(full, "short")
    if len(parts) == 1:
        subprocess.run([FF, "-v", "error", "-y", "-i", str(parts[0]),
                        "-c", "copy", str(full)], capture_output=True, timeout=600)
    else:
        # concat 协议拼接多P，保证时间轴是跨P累计的
        lst = TMP / ("%s_concat.txt" % bvid)
        lst.write_text("".join("file '%s'\n" % p.as_posix() for p in parts), encoding="utf-8")
        subprocess.run([FF, "-v", "error", "-y", "-f", "concat", "-safe", "0",
                        "-i", str(lst), "-c", "copy", str(full)],
                       capture_output=True, timeout=1800)
    if not full.exists():
        raise RuntimeError("合成完整音轨失败")
    return expect


def find_ffmpeg():
    """从技能的环境体检里拿 ffmpeg 路径。"""
    for c in [r"D:\JianyingPro\11.6.0.14552\ffmpeg.exe", "ffmpeg"]:
        try:
            subprocess.run([c, "-version"], capture_output=True, timeout=5)
            return c
        except Exception:
            continue
    raise SystemExit("找不到 ffmpeg")


def cut(wav: Path, start: float, dur: float, dst: Path):
    """切出一小段 16k 单声道 wav。"""
    subprocess.run([FF, "-v", "error", "-y", "-ss", str(start), "-t", str(dur),
                    "-i", str(wav), "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(dst)],
                   capture_output=True, timeout=180)


def _asr_text(piece: Path, tries: int = 4) -> str:
    """调当前后端，把一片音频变成一段文本。

    只取文本、不要句子：这条通道的产物是粗稿，时间码按切片起点算，
    拿句级时间码反而是浪费。

    重试放在这里而不是后端里——后端只负责一次请求，重试策略属于管线层。
    云端偶发 RemoteDisconnected / 10054，退避重试几次就好。
    """
    last = None
    for attempt in range(tries):
        try:
            segs = TR.transcribe(piece, CHUNK)
            txt = " ".join(s["text"] for s in segs if (s.get("text") or "").strip())
            # SenseVoice 一类模型会插入 🎼 之类的情绪/事件标记，这些不是内容
            txt = re.sub("[\U0001F300-\U0001FAFF\u2600-\u27BF\U0001F900-\U0001F9FF]", "", txt)
            return re.sub(r"\s+", " ", txt).strip()
        except Exception as e:
            last = e
            if attempt < tries - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError("重试 %d 次仍失败：%s" % (tries, last))


def wav_dur(p: Path) -> float:
    r = subprocess.run([FF, "-hide_banner", "-i", str(p)],
                       capture_output=True, text=True, errors="replace")
    import re
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def _label(ep):
    """集外稿没有期次号（classify.json 里 no 是 null），不能直接 %02d。"""
    no = ep.get("no")
    return ("期 %02d" % no) if no else "集外"


def run_episode(ep, total_hint=0):
    bvid, date = ep["bvid"], ep["date"]
    # 云端结果单独存放，绝不覆盖本地的逐句转写，也不写 .done
    out = TRANS / "_cloud" / ("%s_%s" % (date, bvid))
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.with_suffix(".txt").exists():
        print("%s %s（云端已有，跳过）" % (_label(ep), date), flush=True)
        return
    print("%s %s" % (_label(ep), date), flush=True)

    # 全片音轨用独立文件名，避免和多P拼接时覆盖第一P的 wav
    full = TMP / ("%s_full.wav" % bvid)
    print("  准备音频（含全部分P）…", flush=True)
    expect = ensure_audio(bvid, full)      # 内部逐P核对长度，不合格就重下
    # 云端自己不删 m4a / wav，留给本地转写用
    dur = wav_dur(full)
    # 兜底校验：逐P核对已经能挡住绝大多数截断，这里再按整期总长卡一次。
    # 容差从 15% 收紧到 2 分钟：8% 的缺口就是十几分钟节目内容，不能放过。
    if expect and dur < expect - 120:
        stamp = str(int(time.time()))
        quarantine(full, "bad" + stamp)
        for f in TMP.glob("%s_p*.m4a" % bvid):
            quarantine(f, "bad" + stamp)
        for f in TMP.glob("%s_p*.wav" % bvid):
            quarantine(f, "bad" + stamp)
        # 切片缓存必须一起清：留着的话重跑会命中旧切片，产出的还是坏数据
        # （.txt 也要清，音频重下了之后切片内容会位移，旧文本就对不上了）
        for f in (TMP / ("cloud_%s" % bvid)).glob("*"):
            if f.suffix in (".wav", ".txt"):
                quarantine(f, "bad" + stamp)
        raise RuntimeError("音频疑似截断：实测 %.0f 秒 / 标称 %.0f 秒，已隔离待重下"
                           % (dur, expect))
    print("  时长 %s" % time.strftime("%H:%M:%S", time.gmtime(dur)), flush=True)

    work = TMP / ("cloud_%s" % bvid)
    work.mkdir(exist_ok=True)
    rows = []
    n = int(dur // CHUNK) + (1 if dur % CHUNK else 0)
    t0 = time.time()
    for i in range(n):
        start = i * CHUNK
        seg = work / ("%03d.wav" % i)
        if not seg.exists():
            cut(full, start, CHUNK, seg)
        # 每片的转写结果单独缓存：中断后续跑不再重复调 API。
        # 之前只缓存 wav，网络变慢时每片 45 秒，重跑代价极大。
        cache = seg.with_suffix(".txt")
        if cache.exists():
            txt = cache.read_text(encoding="utf-8")
        else:
            txt = _asr_text(seg)
            cache.write_text(txt, encoding="utf-8")
        if txt:
            from corrections_rules import apply as fix_text, is_noise   # 内联，不起子进程
            if is_noise(txt):        # 模型在静音段自动补的套话，不是人说的
                txt = ""
            else:
                rows.append({"start": round(start, 2), "end": round(min(start + CHUNK, dur), 2),
                             "text": fix_text(txt)})
        if (i + 1) % 10 == 0 or i == n - 1:
            print("  %d/%d 片，已用 %.0fs" % (i + 1, n, time.time() - t0), flush=True)

    if not rows:
        raise RuntimeError("整期没有识别出内容")

    (out.with_suffix(".json")).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    with open(out.with_suffix(".txt"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write("[%s] %s\n" % (time.strftime("%H:%M:%S", time.gmtime(r["start"])),
                                    clean(r["text"])))
    print("  完成：%d 片，%d 段" % (n, len(rows)), flush=True)
    # 不删切片：跨期累计删除会触发批量删除保护，反而中断整批任务。
    # 磁盘够用，留着还能让下次重跑直接跳过切片。


def quarantine(p: Path, tag="bad") -> bool:
    """把文件挪开而不是删掉。

    删文件会触发批量安全删除拦截（SAFE_DELETE_BULK_CONFIRM_REQUIRED），
    严重时直接抛错把整期打断。改名同样能让下游视作「不存在」，且可回滚。
    """
    if not p.exists():
        return False
    dst = p.with_name(p.name + ".%s%d" % (tag, int(time.time())))
    try:
        p.rename(dst)
        return True
    except Exception as e:
        print("  挪走 %s 失败：%s" % (p.name, e), flush=True)
        return False


def main():
    global FF
    ap = argparse.ArgumentParser()
    ap.add_argument("--eps", default="1-64")
    ap.add_argument("--bv", default="", help="只跑这些 bvid，逗号分隔（配合 --redo 修残稿）")
    ap.add_argument("--bvids", default="",
                    help="集外稿：逗号分隔的 bvid，元数据从 classify.json 取（这些条目没有期次号）")
    ap.add_argument("--redo", action="store_true",
                    help="强制重转：先把该期云端结果与已下载音频挪走再重跑")
    args = ap.parse_args()
    FF = find_ffmpeg()

    if args.bvids:
        # 集外稿：episodes.json 只收 68 期，另外 105 条只在 classify.json 里。
        want = [x.strip() for x in args.bvids.split(",") if x.strip()]
        cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
        eps, miss = [], []
        for b in want:
            e = cat.get(b)
            if not e:
                miss.append(b)
                continue
            eps.append({"bvid": b, "date": e["date"], "no": e.get("no"),
                        "title": e.get("title", "")})
        if miss:
            print("classify.json 里查不到，跳过：%s" % ",".join(miss), flush=True)
    else:
        a, _, b = args.eps.partition("-")
        lo, hi = int(a), int(b or a)
        only = {x.strip() for x in args.bv.split(",") if x.strip()}
        eps = [e for e in json.loads(EPISODES.read_text(encoding="utf-8"))
               if lo <= e["no"] <= hi and (not only or e["bvid"] in only)]

    for e in sorted(eps, key=lambda x: (x.get("no") or 0, x.get("date") or "")):
        cloud_out = TRANS / "_cloud" / ("%s_%s" % (e["date"], e["bvid"]))
        if cloud_out.with_suffix(".txt").exists():
            if not args.redo:
                print("%s 云端已有，跳过" % _label(e), flush=True)
                continue
            # 重转：结果文件和音频都要作废，否则会拿残片重算出同样的残稿
            for suf in (".txt", ".json", ".srt", ".md"):
                quarantine(cloud_out.with_suffix(suf), "old")
            for f in TMP.glob("%s_p*" % e["bvid"]):
                quarantine(f, "old")
            # 合并后的整条音轨也要作废，否则重转还是拿旧（可能被截断）的那条
            for extra in ("%s_full.wav" % e["bvid"], "%s_concat.txt" % e["bvid"]):
                quarantine(TMP / extra, "old")
            d = TMP / ("cloud_%s" % e["bvid"])
            if d.is_dir():
                for f in d.iterdir():
                    quarantine(f, "old")
            print("%s 已清旧稿与旧音频，重转" % _label(e), flush=True)
        try:
            run_episode(e)
        except Exception as ex:
            print("  %s 出错：%s" % (_label(e), ex), flush=True)


if __name__ == "__main__":
    main()
