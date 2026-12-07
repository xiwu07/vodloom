# -*- coding: utf-8 -*-
"""生成期次索引页（带主人公截图 + 关键词检索）。

数据来源：
  episodes.json                    期次列表
  faces/<date>/<bvid>_1..3.jpg     三张截图
  transcripts/<date>_<bvid>.json   逐句转写（检索用）
  docs/<date>_<bvid>.docx          当期 Word
  info/<date>_<bvid>.zip           信息包
输出：
  期次索引.html
"""
import html
import json
import re
from collections import OrderedDict
from pathlib import Path

from cloud_clean import clean
import cloud_split
from corrections_rules import is_noise
import weblib
from config import CFG, full_title, platform

ROOT = Path(__file__).resolve().parent
# 「B站原片」这几个字跟着数据源走。写死的话，换成抖音的号页面上还印着 B站。
PLAT = platform() + "原片"
eps = json.loads((ROOT / "episodes.json").read_text(encoding="utf-8"))
PAGES = {}
_pj = ROOT / "pages.json"
if _pj.exists():
    PAGES = json.loads(_pj.read_text(encoding="utf-8"))
faces_dir = ROOT / "faces"
trans_dir = ROOT / "transcripts"
docs_dir = ROOT / "docs"

# 自动分类（classify.py 产出）：按稿件原始尺寸判「聊天 / 游戏」，不靠标题。
# 文件不存在时静默跳过，保证旧流程仍能独立跑。
KINDS = {}
_kf = ROOT / "classify.json"
if _kf.exists():
    try:
        KINDS = json.loads(_kf.read_text(encoding="utf-8"))
    except Exception:
        KINDS = {}

# ── 全量清单：这页原来只收 episodes.json 的 68 期，「其他投稿」107 条完全看不见。
# 到 11-17 云端批次跑完，175 条都有稿了，再藏着一半内容就说不过去。
# 但两者不能混成一锅：系列是按天连播的 68 期，其余是同期同一直播间的另一些投稿，
# 期次编号对后者没有意义。所以分两段排，各自按月分组。
EPS_BY_BV = {e["bvid"]: e for e in eps}
ITEMS = []
for _bv, _c in KINDS.items():
    _e = EPS_BY_BV.get(_bv) or {}
    ITEMS.append({
        "bvid": _bv,
        "date": _c.get("date") or _e.get("date") or "",
        "title": _e.get("title") or _c.get("title") or "",
        "url": _c.get("url") or _e.get("url") or "",
        "no": _c.get("no") if _c.get("in_episodes") else None,
        "series": bool(_c.get("in_episodes")),
        "label": _c.get("label"),
        "width": _c.get("width"), "height": _c.get("height"),
        "length": _c.get("length") or "",
        "minutes": float(_c.get("minutes") or 0),
    })
ITEMS.sort(key=lambda x: x["date"], reverse=True)


def fmt_len(s):
    """'489:37' 这种是「总分钟:秒」，超过一小时要进位，否则得心算。
    数据源不会出现 h:mm:ss，所以只认一个冒号。"""
    try:
        m, sec = str(s).split(":")
        total = int(m) * 60 + int(sec)
    except Exception:
        return str(s or "")
    h, rem = divmod(total, 3600)
    return ("%d:%02d:%02d" % (h, rem // 60, rem % 60)) if h else ("%d:%02d" % (rem // 60, rem % 60))


def group_by_month(items):
    out = OrderedDict()
    for it in items:
        out.setdefault(it["date"][:7], []).append(it)
    return out


months_series = group_by_month([x for x in ITEMS if x["series"]])
months_other = group_by_month([x for x in ITEMS if not x["series"]])
MONTH_CN = {m: "%d 年 %d 月" % (int(m[:4]), int(m[5:7]))
            for m in set(months_series) | set(months_other)}

# 类型徽标只在「少数派」上显示：系列 68 期里 67 期都是聊天，
# 每行都盖一个「聊天直播」等于什么都没说；标出那一期游戏才是信息。
# 判据只落在这 68 期上——全量里游戏占多数，拿全量统计会把「聊天」误判成少数派。
_kind_total = {"聊天": 0, "游戏": 0}
for _it in ITEMS:
    if not _it["series"]:
        continue
    if _it["label"] in _kind_total:
        _kind_total[_it["label"]] += 1
KIND_MAJOR = max(_kind_total, key=_kind_total.get) if any(_kind_total.values()) else None


def face_strip(e, eager=False):
    d = faces_dir / e["date"]
    how = "eager" if eager else "lazy"
    imgs = []
    for i in (1, 2, 3):
        p = d / ("%s_%d.jpg" % (e["bvid"], i))
        if p.exists():
            rel = p.relative_to(ROOT).as_posix()
            # alt 留空：这是装饰性帧图，慢网还没下完时浏览器会把 alt 文字画在占位块上，
            # 看上去像坏图。图注走 data-cap，灯箱里照常显示。
            imgs.append('<img class="thumb" src="%s" loading="%s" alt="" '
                        'data-full="%s" data-cap="%s 第%d帧">' % (rel, how, rel, e["date"], i))
    if not imgs:
        return '<div class="faces empty"><span>无图</span></div>'
    return '<div class="faces">%s</div>' % "".join(imgs)


search_data = []
# 首屏大约 3 行。这几行的图如果也是 lazy，浏览器要等布局算完才发请求，
# 实测一秒后还挂着灰块。只给前 3 行 eager，其余照旧——204 张全 eager 会抢带宽。
row_out: list[str] = []


def build_rows(months_dict, scope):
    """渲染一段（series / other）的行。scope 决定 id 前缀与是否带截图。"""
    out = []
    row_i = 0
    _first_month = True
    for m, items in months_dict.items():
        unit = "期" if scope == "series" else "条"
        out.append('<tr class="month-row%s"><td colspan="6"><span class="m">%s</span>'
                   '<span class="cnt">%d %s</span></td></tr>'
                   % ("" if _first_month else " cont", MONTH_CN[m], len(items), unit))
        _first_month = False
        for e in items:
            date, bvid = e["date"], e["bvid"]
            has = any((faces_dir / date / ("%s_%d.jpg" % (bvid, i))).exists() for i in (1, 2, 3))

            def zinfo(suffix, label, hint):
                p = ROOT / "info" / ("%s_%s%s.zip" % (date, bvid, suffix))
                if not p.exists():
                    return '<span class="mi off"><i>%s</i><em>%s</em><u>暂无</u></span>' % (label, hint)
                mb = p.stat().st_size / 1048576
                return ('<a class="mi" href="info/%s" download><i>%s</i><em>%s</em>'
                        '<u>%.1f MB</u></a>' % (p.name, label, hint, mb))

            zp = ROOT / "info" / ("%s_%s.zip" % (date, bvid))
            if zp.exists():
                save = ('<span class="savewrap"><button class="save" type="button">下载</button>'
                        '<span class="menu">%s%s%s</span></span>') % (
                            zinfo("_shots", "截图", "三张图 + 说明"),
                            zinfo("_content", "内容", "Word + 转写"),
                            zinfo("", "全部", "截图和内容"))
            elif scope == "series":
                # 系列里没打包的是「还没做」；其他投稿本来就不打包，说「待生成」是假的
                save = '<span class="save off">待生成</span>'
            else:
                save = '<span class="dash">—</span>'

            dp = docs_dir / ("%s_%s.docx" % (date, bvid))
            word = ''

            segs_preview = []
            _cj = trans_dir / "_cloud" / ("%s_%s.json" % (date, bvid))
            _lj = trans_dir / ("%s_%s.json" % (date, bvid))
            if _lj.exists() and _lj.with_suffix(".done").exists():
                try:
                    segs_preview = [x.get("text", "") for x in
                                    json.loads(_lj.read_text(encoding="utf-8"))[:6]]
                except Exception:
                    segs_preview = []
            if not segs_preview and _cj.exists():
                segs_preview = [x["t"] for x in cloud_split.load(_cj)[:6]]

            _ki = KINDS.get(bvid) or {}
            _kind = _ki.get("label")
            _kind_html = ""
            _major = KIND_MAJOR if scope == "series" else "游戏"
            if _kind in ("聊天", "游戏") and _kind != _major:
                _cls = "game" if _kind == "游戏" else "chat"
                _kind_html = (' <span class="kind k-%s" title="按画面尺寸自动判定 %s×%s，非标题推断">%s直播</span>'
                              % (_cls, _ki.get("width"), _ki.get("height"), _kind))
            # 标题里「【账号名】」「账号名.」这些前缀每行都一字不差，页头已经写明
            # 是谁的直播间了，留着只是把有用的部分往右挤。剥掉，其余照原样。
            # 系列标题往往长成「系列名 + 日期」，剥完只剩日期——那就不用它占一列。
            _t = re.sub(r"^【[^】]*】\s*", "", e["title"])
            if CFG.get("brand"):
                _t = re.sub(r"^%s\s*" % re.escape(CFG["brand"]), "", _t)
            # 系列名的简写（全名常被写短）在 config 的 series_aliases 里补。
            _series_forms = [CFG.get("series") or ""] + list(CFG.get("series_aliases") or [])
            _series_pat = "|".join(re.escape(x) for x in _series_forms if x)
            _series_word = re.sub(r"^(?:%s)\s*" % _series_pat, "", _t) if _series_pat else _t
            _series_word = re.sub(r"^[\U0001F493-\U0001FAFF\u2764\u2665\ufe0f\s]+", "", _series_word)
            _series_word = re.sub(r"\d{4}[-.]\d{2}[-.]\d{2}\s*\d*$", "", _series_word).strip()
            _kind_html = ""
            _major = KIND_MAJOR if scope == "series" else "游戏"
            if _kind in ("聊天", "游戏") and _kind != _major:
                _cls = "game" if _kind == "游戏" else "chat"
                _kind_html = (' <span class="kind k-%s" title="按画面尺寸自动判定 %s×%s，非标题推断">%s直播</span>'
                              % (_cls, _ki.get("width"), _ki.get("height"), _kind))
            if scope == "series":
                # 这一列原来放标题，可系列段的标题几乎都是「系列名 + 日期」，
                # 剥完只剩一片空白——宽表格中间会空出几百像素。
                # 换成当期开头那句话：一眼能看出这期在聊什么，也把这一列填实了。
                # 个别有实义的特殊标题仍然优先显示。
                _ex = ""
                for _s in segs_preview:
                    if len(_s) >= 8:
                        _ex = _s
                        break
                if _series_word:
                    _head = '<span class="own">%s</span>' % html.escape(_series_word)
                elif _ex:
                    _head = '<span class="ex">%s</span>' % html.escape(_ex[:64])
                else:
                    _head = '<span class="tag-none">缺稿</span>'
                title_html = ('%s<span class="dur">%s</span>'
                              % (_head, fmt_len(e.get("length")))) + _kind_html
            else:
                # 日期已经单独一列了，标题尾巴再印一遍是重复——这里直接切掉。
                _m = re.search(r"\s*\d{4}[-.]\d{2}[-.]\d{2}\s*\d*$", _t)
                _th = html.escape(_t[: _m.start()] if _m else _t).strip()
                title_html = _th + _kind_html
                # 一条稿都没有的，给个明确标签——只靠「时长/打开」这两列看不出来
                if not segs_preview:
                    title_html += ' <span class="tag-none">缺稿</span>'
            wt = ROOT / "watch" / ("%s_%s.html" % (date, bvid))
            # 「转写对照」原来接在标题尾巴上（系列名 + 日期 + 转写对照），
            # 读起来像标题的一部分，而且和右边那列链接分居两端。
            # 挪到「打开」列和「B站原片」并排：标题格只放数据，动作全在这一列。
            # 粗稿和逐句稿的区别要说在链接上：点进去看到的可信度不一样
            _is_line = (trans_dir / ("%s_%s.json" % (date, bvid))).with_suffix(".done").exists()
            _wt_label = "逐句对照" if _is_line else "粗稿对照"
            wt_html = ('<a class="wt" href="watch/%s_%s.html">%s</a>'
                       % (date, bvid, _wt_label)) if wt.exists() else ""

            js = trans_dir / ("%s_%s.json" % (date, bvid))
            # 半截的转写不参与检索：句子不全，搜到的位置也不可信
            if js.exists() and js.with_suffix(".done").exists():
                try:
                    segs = json.loads(js.read_text(encoding="utf-8"))
                except Exception:
                    segs = []
                if segs:
                    pgs = [[p["page"], p["duration"]] for p in PAGES.get(bvid, {}).get("pages", [])]
                    # 与 make_watch.py 用同一套切分：碎片并回上一句，否则两个页面的句子对不上号
                    raw = [{"s": round(x["start"], 2), "e": round(x.get("end", x["start"]), 2),
                            "t": x["text"]} for x in segs
                           if x.get("text") and not is_noise(x.get("text"))]
                    merged = []
                    for x in raw:
                        if merged:
                            prev = merged[-1]
                            if len(x["t"]) <= 3 and (x["s"] - prev["e"]) < 1.0 and len(prev["t"]) < 40:
                                prev["t"] += x["t"]
                                prev["e"] = x["e"]
                                continue
                        merged.append(dict(x))
                    search_data.append({"d": date, "b": bvid, "n": e["no"], "u": e["url"],
                                        "p": pgs, "w": 1 if wt.exists() else 0, "k": 0,
                                        "s": [[round(x["s"], 1), x["t"]] for x in merged]})
            else:
                # 没有逐句稿就退回云端粗稿，否则检索只覆盖一小半条目，
                # 搜不到会让人误以为「这儿没提过」，比不搜更糟。
                csegs = cloud_split.load(trans_dir / "_cloud" / ("%s_%s.json" % (date, bvid)))
                if csegs:
                    pgs = [[p["page"], p["duration"]] for p in PAGES.get(bvid, {}).get("pages", [])]
                    search_data.append({"d": date, "b": bvid, "n": e["no"], "u": e["url"],
                                        "p": pgs, "w": 1 if wt.exists() else 0, "k": 1,
                                        "s": [[round(x["s"], 1), x["t"]] for x in csegs]})

            # 行 id 必须带 BV：同一天常常有两个投稿（全量里 40 天是这样），
            # 只用日期做 id 会让「在表中定位」跳到另一个条目的行上。
            _src = ('<td class="src"><a href="%s" target="_blank" rel="noopener">%s</a>%s'
                    '<span class="bvid">%s</span></td>'
                    % (e["url"], PLAT, wt_html, bvid))
            if scope == "series":
                out.append(
                    # data-no / data-scope 是给窄屏卡片头用的：
                    # base.css 里 tr.ep::before 会拼出「第 N 期 · 日期」，
                    # 换掉这两个属性会让它印出「第  期」。
                    '<tr class="ep%s series" id="ep-%s_%s" data-date="%s" '
                    'data-no="%s" data-scope="series">'
                    '<td class="no">%s</td>'
                    '<td class="date">%s</td>'
                    '<td class="shot">%s</td>'
                    '<td class="title">%s</td>%s'
                    '<td class="act">%s</td>'
                    '</tr>' % (" has" if has else "", date, bvid, date,
                               ("%02d" % e["no"]) if e["no"] else "",
                               ("%02d" % e["no"]) if e["no"] else '<span class="dash">—</span>',
                               date, face_strip(e, eager=(row_i < 3)),
                               title_html, _src, save))
            else:
                # 其他投稿没有抽帧、没有打包，行就三样东西：哪天、什么标题、去哪看。
                # 多出来的空列只会把标题往左挤。
                out.append(
                    '<tr class="ep other" id="ep-%s_%s" data-date="%s" data-scope="other">'
                    '<td class="date">%s</td>'
                    '<td class="title">%s</td>'
                    '<td class="len">%s</td>%s'
                    '</tr>' % (date, bvid, date,
                               date, title_html, fmt_len(e.get("length")) or "—", _src))
            row_i += 1
    return out


rows_series = build_rows(months_series, "series")
rows_other = build_rows(months_other, "other")

DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DATA_PATH = DATA_DIR / "search_index.json"
DATA_PATH.write_text(json.dumps(search_data, ensure_ascii=False, separators=(",", ":")),
                     encoding="utf-8")

doc = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@FULL@@ · 全量归档</title>
@@HEAD@@
<style>
  * { box-sizing: border-box; }
  body { margin:0; background:var(--paper); color:var(--ink);
         font-family:"PingFang SC","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif;
         -webkit-font-smoothing:antialiased; }
  /* 三页统一 1120：原来 1080/1120/1280 各写一个，切页时左边距从 180 跳到 80，
     表格与卡片不在同一条视觉轴上，看着就是「排布怪」。
     试过 1280，标题列会拉出 450px 空白，反而更空——1120 是这张表的合适宽度。 */
  .wrap { max-width:1120px; margin:0 auto; padding:44px 24px 80px; }
  header h1 { font-size:28px; margin:0 0 6px; letter-spacing:-.3px; }
  header .sub { color:var(--muted); font-size:14px; }
  /* 统计卡的尺寸在 web/base.css（三页共用），这里只管本页特有的间距 */
  .stats { margin-top: 22px; }

  /* 搜索 */
  .search { position:relative; margin:0 0 22px; }
  .sbox { display:flex; align-items:center; gap:10px; background:var(--surface); border:1px solid var(--line);
          border-radius:12px; padding:0 14px; height:46px; transition:border-color .15s, box-shadow .15s; }
  .sbox:focus-within { border-color:var(--faint); box-shadow:0 2px 10px rgba(0,0,0,.05); }
  .sbox svg { width:17px; height:17px; flex:0 0 auto; stroke:var(--muted); }
  .sbox input { flex:1; border:0; outline:0; font-size:15px; background:transparent;
                color:var(--ink); font-family:inherit; }
  .sbox input::placeholder { color:var(--faint); }
  .sbox .clear { border:0; background:var(--surface-2); color:var(--ink-3); border-radius:50%; width:20px; height:20px;
                 line-height:18px; font-size:13px; cursor:pointer; display:none; padding:0; }
  .sbox .clear.on { display:block; }
  .hintline { color:var(--muted-2); font-size:12px; margin:8px 2px 0; }
  /* 没在搜索时这行是空的，但它带着 margin，会在搜索框下面留一道无来由的空隙。
     空就是没有——不占位。 */
  .hintline:empty { display:none; }

  .res { margin-top:10px; }
  .res .head { font-size:13px; color:var(--muted); margin:14px 2px 10px; }
  .res .head b { color:var(--ink); }
  .item { background:var(--surface); border:1px solid var(--line-2); border-radius:11px; padding:11px 14px; margin-bottom:8px; }
  .item .top { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; margin-bottom:5px; }
  .item .when { font-size:12px; color:var(--muted); font-variant-numeric:tabular-nums; }
  .item .stamp { font-size:12px; font-weight:600; color:var(--ink); background:var(--line-3);
                 border-radius:6px; padding:2px 7px; font-variant-numeric:tabular-nums; }
  .item .txt { font-size:14px; line-height:1.65; color:var(--ink-2); }
  .item mark { background:var(--mark-bg); color:var(--ink); border-radius:3px; padding:0 1px; }
  .item .ops { margin-top:7px; display:flex; gap:12px; }
  .item .ops a { font-size:12px; color:var(--link); text-decoration:none; }
  .item .ops a:hover { text-decoration:underline; }
  .more { display:block; margin:12px auto 0; padding:8px 18px; border:1px solid var(--line); background:var(--surface);
          border-radius:9px; font-size:13px; color:var(--ink-2); cursor:pointer; font-family:inherit; }
  .more:hover { background:var(--surface-2); }
  .empty { color:var(--muted-2); font-size:13px; padding:18px 2px; }

  /* 两段之间要有看得见的断裂：175 行连成一张表，读的人分不清
     哪几行属于系列、哪几行是同期另投的。 */
  h2.sect { font-size:15px; font-weight:600; margin:34px 0 10px; letter-spacing:-.1px; }
  h2.sect:first-of-type { margin-top:8px; }
  h2.sect .n { font-weight:400; color:var(--muted); font-size:13px; margin-left:8px; }
  .tbl.other .no, .tbl.other .shot { display:none; }
  .dash { color:var(--faint); }
  /* 系列段的标题几乎全一样，这一列平时显示时长；带实义的标题才印字 */
  .dur { color:var(--muted); font-variant-numeric:tabular-nums; font-size:13px; }
  .own { color:var(--ink-2); }
  /* 摘要：两行截断，别把长句挤成三行把行高撑开 */
  .ex { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
        overflow:hidden; color:var(--ink-2); font-size:13.5px; line-height:1.6; }
  .ex.dim { color:var(--faint); }
  /* 「缺稿」：比普通状态字醒目一档，但不至于整页都是橙色 */
  .tag-none { display:inline-block; margin-left:6px; padding:1px 6px; border-radius:5px;
              font-size:11.5px; line-height:1.7; color:#8a5a12; background:#fbf1e0;
              border:1px solid #eddcc0; vertical-align:1px; }
  td.title .dur { display:block; margin-top:3px; }
  .tbl.other .date { width:110px; }
  .tbl.other .len { width:80px; text-align:right; color:var(--muted);
                    font-variant-numeric:tabular-nums; font-size:13px; }
  .tbl.other th.len { text-align:right; }
  .tbl.other .title { font-size:14px; }
  .tbl.other td { padding:10px 14px; }
  /* 一百多行连成一片时，靠行距分辨到了第几行很累。隔行给一点底色。
     不用斑马纹的深色，2% 就够——目的是「不串行」，不是「好看」。 */
  .tbl tbody tr.ep:nth-of-type(even) td { background:#fcfbf8; }
  .tbl tbody tr.ep:hover td { background:var(--surface-2); }

  table { width:100%; border-collapse:collapse; background:var(--surface);
          border:1px solid var(--line); border-radius:14px; overflow:hidden; }
  th { text-align:left; font-size:12px; font-weight:600; color:var(--muted);
       padding:12px 14px; border-bottom:1px solid var(--surface-3); background:var(--surface-2); letter-spacing:.4px; }
  td { padding:10px 14px; border-bottom:1px solid var(--surface-2); vertical-align:middle; font-size:14px; }
  tr.month-row td { background:var(--line-3); padding:9px 14px; }
  tr.month-row .m { font-weight:600; font-size:13px; }
  tr.month-row .cnt { color:var(--muted); font-size:12px; margin-left:8px; }
  tr.ep:hover td { background:var(--surface-2); }
  tr.ep.hit td { background:#fffaf0; }
  .no { color:var(--faint); font-variant-numeric:tabular-nums; width:44px; }
  .date { white-space:nowrap; color:var(--ink-2); width:104px; font-variant-numeric:tabular-nums; }
  .shot { width:190px; }
  .faces { display:flex; gap:6px; align-items:center; }
  .faces img { width:56px; height:94px; object-fit:cover; border-radius:7px;
               border:1px solid var(--line); background:var(--surface-3); display:block; }
  .faces.empty { width:190px; height:94px; border:1px dashed var(--line); border-radius:8px;
                 color:var(--faint); font-size:12px; align-items:center; justify-content:center; }
  .bv { color:var(--muted-2); font-size:12px; font-family:ui-monospace,Menlo,monospace; }
  /* 「转写对照」原来是浅蓝药丸，59 行每行一颗，比标题本身还抢眼。
     降成和「B站原片」同一种灰字链接——两个入口一个视觉重量，
     鼠标移上去才变蓝。 */
  .wt { display:inline-block; margin-left:10px; font-size:12px; color:var(--ink-3);
        text-decoration:none; white-space:nowrap; transition:color .12s; }
  .wt:hover { color:var(--link); text-decoration:underline; }
  /* 标题尾巴上的日期和左边「日期」列同一个值，淡一档，眼睛先读到系列名。 */
  td.title .td { color:var(--faint); margin-left:4px; }
  .kind { display:inline-block; margin-left:8px; font-size:11px; line-height:1.6;
          border-radius:6px; padding:0 7px; white-space:nowrap; font-weight:500; }
  .kind.k-chat { color:#3d5a80; border:1px solid var(--link-line); background:#eef4fb; }
  .kind.k-game { color:var(--accent); border:1px solid var(--warn-line); background:var(--warn-bg); }
  /* 操作链接降成正文灰，hover 才变蓝。原来每行都有「B站原片」、有稿的再加一个「转写对照」
     全是高饱和蓝字，眼睛先被这排链接吸走，反而看不见标题。 */
  .src a { color:var(--ink-3); text-decoration:none; font-size:13px; white-space:nowrap;
           transition:color .12s; }
  .src a:hover { color:var(--link); text-decoration:underline; }
  .src .bvid { display:block; margin-top:3px; color:var(--muted-2); font-size:11px;
               font-family:ui-monospace,Menlo,monospace; }
  /* 原来是实心黑块，比每行的标题和缩略图还重——一个附件下载不该是全表最亮的东西。
     改描边，hover 才浮起来；黑色实心留给真正的主操作。 */
  .save { display:inline-block; padding:6px 14px; border-radius:8px;
          background:none; border:1px solid var(--line); color:var(--ink-3);
          font-size:13px; font-family:inherit; cursor:pointer;
          text-decoration:none; white-space:nowrap; transition:background .12s, color .12s, border-color .12s; }
  .save:hover { background:var(--surface-3); color:var(--ink); border-color:var(--faint); }
  .save.off { background:none; border-style:dashed; color:var(--muted-2); cursor:default; }
  .act { width:104px; text-align:right; white-space:nowrap; position:relative; }
  .savewrap { position:relative; display:inline-block; }
  .menu { display:none; position:absolute; right:0; top:calc(100% + 6px); z-index:30; text-align:left;
          background:var(--surface); border:1px solid var(--line); border-radius:12px; padding:6px; width:208px;
          box-shadow:0 12px 30px rgba(0,0,0,.10); }
  .savewrap.open .menu { display:block; }
  .mi { display:flex; align-items:baseline; gap:10px; padding:9px 11px; border-radius:8px;
        text-decoration:none; color:var(--ink); font-size:13px; }
  .mi:hover { background:var(--surface-2); }
  .mi i { font-style:normal; font-weight:600; width:32px; flex:0 0 auto; }
  .mi em { font-style:normal; color:var(--muted); font-size:12px; flex:1; }
  .mi u { text-decoration:none; color:var(--muted-2); font-size:11px; font-variant-numeric:tabular-nums; }
  .mi.off { color:var(--faint); cursor:default; }
  .mi.off:hover { background:transparent; }
  .faces img { cursor:zoom-in; }
  .lb { position:fixed; inset:0; z-index:100; display:none; align-items:center; justify-content:center;
        background:rgba(20,19,17,.86); padding:32px; }
  .lb.on { display:flex; }
  .lb img { max-width:min(92vw,560px); max-height:88vh; border-radius:10px; background:var(--ink);
            box-shadow:0 24px 70px rgba(0,0,0,.55); }
  .lb .cap { position:absolute; bottom:20px; left:50%; transform:translateX(-50%);
             background:rgba(0,0,0,.45); color:var(--surface-2); font-size:12px; letter-spacing:.3px;
             padding:5px 12px; border-radius:999px; }
  .lb .x { position:absolute; top:16px; right:20px; width:36px; height:36px; border:0; border-radius:50%;
           background:rgba(255,255,255,.12); color:var(--surface); font-size:19px; cursor:pointer; }
  .lb .x:hover { background:rgba(255,255,255,.22); }
  .lb .nav { position:absolute; top:50%; transform:translateY(-50%); width:44px; height:64px; border:0;
             background:rgba(255,255,255,.10); color:var(--surface); font-size:22px; cursor:pointer; border-radius:10px; }
  .lb .nav:hover { background:rgba(255,255,255,.2); }
  .lb .prev { left:14px; } .lb .next { right:14px; }
  footer { margin-top:26px; color:var(--muted); font-size:12px; line-height:1.7; }
</style>
</head>
<body data-page="index">
@@NAV@@
<div class="wrap" id="main">
  <header>
    <h1>@@FULL@@ · 全量归档</h1>
    <div class="sub">@@SUB@@</div>
  </header>

  <div class="stats">
    <div class="card"><div class="k">@@TOTAL@@</div><div class="l">条投稿</div></div>
    <div class="card"><div class="k">@@TRANS@@</div><div class="l">逐句精校</div></div>
    <div class="card"><div class="k">@@CLOUD_N@@</div><div class="l">云端粗稿</div></div>
    @@NONE_CARD@@
    <div class="card"><div class="k">@@HOURS@@</div><div class="l">小时录像</div></div>
  </div>

  <div class="search">
    <div class="sbox">
      <svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round">
        <circle cx="11" cy="11" r="7"></circle><path d="M20 20l-3.6-3.6"></path>
      </svg>
      <input id="q" type="search" placeholder="搜说过的词、人名、游戏名"
             autocomplete="off" spellcheck="false">
      <button class="clear" id="clr" title="清空">×</button>
    </div>
    <div class="hintline" id="hint">@@HINT@@</div>
  </div>

  <div class="res" id="res"></div>

  <h2 class="sect" id="series">系列 <span class="n">@@N_SERIES@@ 期</span></h2>
  <table class="tbl series">
    <thead><tr><th class="no">#</th><th>日期</th><th class="shot">截图</th><th>节选</th><th>打开</th><th>文件</th></tr></thead>
    <tbody>
@@ROWS_SERIES@@
    </tbody>
  </table>

  <h2 class="sect" id="other">同期其他投稿 <span class="n">@@N_OTHER@@ 条</span></h2>
  <table class="tbl other">
    <thead><tr><th>日期</th><th>标题</th><th class="len">时长</th><th>打开</th></tr></thead>
    <tbody>
@@ROWS_OTHER@@
    </tbody>
  </table>
  <div class="lb" id="lb">
    <button class="x" id="lbx" title="关闭（Esc）">×</button>
    <img id="lbimg" alt="" title="点左半边看上一张，右半边看下一张">
    <div class="cap" id="lbcap"></div>
  </div>
  @@FOOT@@
</div>

<script>
// 检索索引不下发浏览器：全量 50 万句有 22 MB，取一次要好几十秒。
// 查询交给服务端的 /api/search（见 serve_site.py），页面只收命中的那几十条。
const PAGE = 20;
const qEl = document.getElementById('q');
const resEl = document.getElementById('res');
const hintEl = document.getElementById('hint');
const clrEl = document.getElementById('clr');
let pool = [], shown = 0, tokens = [];

const pad = n => String(n).padStart(2, '0');
const hhmmss = s => { s = Math.max(0, Math.floor(s)); return pad(Math.floor(s/3600)) + ':' + pad(Math.floor(s%3600/60)) + ':' + pad(s%60); };
const esc = s => s.replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

// 绝对秒 → [第几P, P 内秒]，多 P 的期不换算会跳错位置
function where(ep, t) {
  const p = ep.p || [];
  if (!p.length) return null;
  let acc = 0;
  for (const [pg, d] of p) { if (t < acc + d) return [pg, Math.max(0, t - acc)]; acc += d; }
  const last = p[p.length - 1];
  return [last[0], Math.max(0, last[1] - 1)];
}

function mark(text, toks) {
  let out = esc(text);
  toks.forEach(t => {
    if (!t) return;
    const re = new RegExp(t.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&'), 'gi');
    out = out.replace(re, m => '\\u0001' + m + '\\u0002');
  });
  return out.replace(/\\u0001/g, '<mark>').replace(/\\u0002/g, '</mark>');
}

/* 检索走后端 /api/search。
   为什么不放在前端遍历：全量索引 22 MB / 50 万句，浏览器要先下载再逐句比对，
   首屏和第一次搜索都要等好几秒。索引留在服务进程内存里，查询 0.1 秒。
   代价是必须从服务地址打开（file:// 和纯静态托管没有这个接口）。 */
let searchSeq = 0;

async function search(raw) {
  const q = raw.trim();
  clrEl.classList.toggle('on', q.length > 0);
  if (q.length < 1) { resEl.innerHTML = ''; shown = 0; pool = []; return; }
  tokens = q.toLowerCase().split(/\\s+/).filter(Boolean);
  const seq = ++searchSeq;
  resEl.innerHTML = '<div class="state loading">检索中…</div>';
  let data;
  try {
    const r = await fetch('/api/search?q=' + encodeURIComponent(q), {cache: 'no-store'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    data = await r.json();
    if (!data.ok) throw new Error(data.err || '检索失败');
  } catch (err) {
    if (seq !== searchSeq) return;      // 关键词已经改了，别用旧结果覆盖
    resEl.innerHTML = '<div class="state err">检索没跑起来：' + esc(err.message)
      + '<br><span class="hint">这一页要从「启动页面服务.bat」打开的地址访问，'
      + '直接双击 html 没有后端。</span></div>';
    return;
  }
  if (seq !== searchSeq) return;
  pool = data.items.map(it => ({ep: it, t: it.t, txt: it.x}));
  resEl.innerHTML = '';
  shown = 0;
  if (!pool.length) {
    resEl.innerHTML = '<div class="state">没有找到「' + esc(q)
      + '」。<br><span class="hint">试短一点的关键词，或换成本人/观众的名字。</span></div>';
    return;
  }
  resEl.insertAdjacentHTML('beforeend', '<div class="head">共 <b>' + data.n + '</b> 处，来自 <b>'
     + new Set(pool.map(x => x.ep.d + x.ep.b)).size + '</b> 条'
     + (data.more ? '（先显示前 ' + pool.length + ' 处）' : '') + '</div><div id="list"></div>');
  more();
}

function more() {
  const list = document.getElementById('list');
  const batch = pool.slice(shown, shown + PAGE);
  batch.forEach(x => {
    const ep = x.ep;
    const loc = where(ep, x.t);
    const url = loc ? ep.u + '?p=' + loc[0] + '&t=' + Math.floor(loc[1])
                    : ep.u + '?t=' + Math.floor(x.t);
    // 其他投稿没有期次号，这时候不能印「第 null 期」
    const noTxt = ep.n ? (' · 第 ' + pad(ep.n) + ' 期') : '';
    const div = document.createElement('div');
    div.className = 'item';
    div.innerHTML = '<div class="top"><span class="stamp">' + hhmmss(x.t) + '</span>'
      + '<span class="when">' + ep.d + noTxt + ' · ' + ep.b
      + (ep.k ? ' · 云端粗稿（时间码为估算）' : '') + '</span></div>'
      + '<div class="txt">' + mark(x.txt, tokens) + '</div>'
      + '<div class="ops"><a href="' + url + '" target="_blank" rel="noopener">从这一刻看原片</a>'
      + (ep.w ? '<a href="watch/' + ep.d + '_' + ep.b + '.html?t=' + Math.floor(x.t) + '">'
                + (ep.k ? '粗稿对照' : '逐句对照') + '</a>' : '')
      + '<a href="#ep-' + ep.d + '_' + ep.b + '" data-key="ep-' + ep.d + '_' + ep.b
      + '" class="loc">在表中定位</a></div>';
    list.appendChild(div);
  });
  shown += batch.length;
  let btn = document.getElementById('moreBtn');
  if (shown < pool.length) {
    if (!btn) {
      btn = document.createElement('button');
      btn.id = 'moreBtn'; btn.className = 'more';
      resEl.appendChild(btn);
    }
    btn.textContent = '再看 ' + Math.min(PAGE, pool.length - shown) + ' 条（还有 ' + (pool.length - shown) + '）';
    btn.onclick = () => { more(); if (shown >= pool.length) btn.remove(); };
  } else if (btn) btn.remove();
}

resEl.addEventListener('click', e => {
  const a = e.target.closest('a.loc');
  if (!a) return;
  document.querySelectorAll('tr.ep.hit').forEach(t => t.classList.remove('hit'));
  const row = document.getElementById(a.dataset.key);
  if (row) { row.classList.add('hit'); row.scrollIntoView({behavior: 'smooth', block: 'center'}); }
});

qEl.addEventListener('input', e => { if (e.target.value.trim().length >= 1) search(e.target.value); else search(''); });
qEl.addEventListener('keydown', e => { if (e.key === 'Escape') { qEl.value = ''; search(''); qEl.blur(); } });
clrEl.onclick = () => { qEl.value = ''; search(''); qEl.focus(); };
document.addEventListener('keydown', e => {
  if (e.key === '/' && document.activeElement !== qEl) { e.preventDefault(); qEl.focus(); }
});

// 点缩略图 → 灯箱看大图（不离开页面）
const lb = document.getElementById('lb');
const lbImg = document.getElementById('lbimg');
const lbCap = document.getElementById('lbcap');
let lbList = [], lbIdx = 0;

function lbShow(list, i) {
  lbList = list; lbIdx = i;
  const img = lbList[lbIdx];
  lbImg.src = img.dataset.full;
  lbCap.textContent = (img.dataset.cap || '') + '（' + (lbIdx + 1) + '/' + lbList.length + '）';
  lb.classList.add('on');
}
function lbClose() { lb.classList.remove('on'); lbImg.removeAttribute('src'); }
function lbStep(d) {
  if (!lbList.length) return;
  lbShow(lbList, (lbIdx + d + lbList.length) % lbList.length);
}

document.addEventListener('click', e => {
  const t = e.target.closest('.faces img.thumb');
  if (t) {
    const list = Array.from(t.closest('.faces').querySelectorAll('img.thumb'));
    lbShow(list, list.indexOf(t));
    e.preventDefault();
    return;
  }
});
document.getElementById('lbx').onclick = lbClose;
// 左右半边点击翻页，不再放箭头按钮
lbImg.addEventListener('click', e => {
  e.stopPropagation();
  const r = lbImg.getBoundingClientRect();
  lbStep(e.clientX - r.left < r.width / 2 ? -1 : 1);
});
lb.addEventListener('click', e => { if (e.target === lb) lbClose(); });
document.addEventListener('keydown', e => {
  if (!lb.classList.contains('on')) return;
  if (e.key === 'Escape') lbClose();
  if (e.key === 'ArrowLeft') lbStep(-1);
  if (e.key === 'ArrowRight') lbStep(1);
});

// 保存按钮：点开浮出「截图 / 内容 / 全部」
document.addEventListener('click', e => {
  const btn = e.target.closest('.savewrap > .save');
  document.querySelectorAll('.savewrap.open').forEach(w => {
    if (!w.contains(e.target)) w.classList.remove('open');
  });
  if (btn) {
    const w = btn.parentElement;
    document.querySelectorAll('.savewrap.open').forEach(x => { if (x !== w) x.classList.remove('open'); });
    w.classList.toggle('open');
  }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') document.querySelectorAll('.savewrap.open').forEach(w => w.classList.remove('open'));
});

// 支持 ?q=关键词 直接带搜索结果打开（方便存成书签）
const init = new URLSearchParams(location.search).get('q');
if (init) { qEl.value = init; search(init); }
</script>
</body>
</html>
"""

n_seg = sum(len(x["s"]) for x in search_data)
# 原来这里写「68 期 · 109,398 条可搜」，跟上面统计卡的两个数字一字不差，
# 白占一行还看不出重点。现在默认空着（CSS 里 :empty 不占位），
# 只在搜索有结果/出错时才由 JS 填进来说话。
hint = ""
# 统计一律从数据现算，不在循环里累加：循环被拆成两段之后，
# 用累加变量迟早会漏掉一段（这页历史上已经因为口径不一致被问过两次）。
n_series = sum(1 for x in ITEMS if x["series"])
n_other = len(ITEMS) - n_series
n_line = sum(1 for bv in KINDS if (KINDS[bv] or {}).get("has_transcript"))
# 「没有逐句稿」不等于「有云端粗稿」：新投稿可能两种稿都还没有。
# 11-18 那次库里 175 条全有稿，减法成立；11-23 补进 9 条无稿的之后就差了。
n_cloud_only = sum(1 for bv in KINDS
                   if (KINDS[bv] or {}).get("has_cloud") and not (KINDS[bv] or {}).get("has_transcript"))
n_none = len(ITEMS) - n_line - n_cloud_only
_total_sec = 0
for _it in ITEMS:
    for _p in PAGES.get(_it["bvid"], {}).get("pages", []):
        _total_sec += _p.get("duration", 0)
sub = ("%d 条投稿 · %d 小时 · 逐句稿 %d 条、云端粗稿 %d 条" %
       (len(ITEMS), round(_total_sec / 3600), n_line, n_cloud_only))
if n_none:
    sub += "、待转写 %d 条" % n_none
sub += "；可检索 %d 条" % len(search_data)
doc = (doc.replace("@@TOTAL@@", str(len(ITEMS)))
      .replace("@@ROWS_SERIES@@", "\n".join(rows_series))
      .replace("@@ROWS_OTHER@@", "\n".join(rows_other))
      .replace("@@N_SERIES@@", str(n_series))
      .replace("@@N_OTHER@@", str(n_other))
      .replace("@@SUB@@", sub)
      .replace("@@CLOUD_N@@", str(n_cloud_only))
      .replace("@@NONE_CARD@@",
               ('<div class="card"><div class="k">%d</div><div class="l">待转写</div></div>'
                % n_none) if n_none else "")
      .replace("@@TRANS@@", str(n_line))
      .replace("@@HOURS@@", "%d" % round(_total_sec / 3600))
      .replace("@@FULL@@", full_title())
      .replace("@@FOOT@@", weblib.foot("转写为语音识别结果，专名与数字可能有误。"))
      .replace("@@HEAD@@", weblib.head(page="index"))
      .replace("@@NAV@@", weblib.nav("index"))
      .replace("@@HINT@@", hint))

out = ROOT / CFG["files"]["index"]
out.write_text(doc, encoding="utf-8")
print("已生成 %s（%d 条＝系列 %d ＋ 其他 %d；逐句 %d、粗稿 %d；可检索 %d 条 %d 句；%.1f MB）"
      % (out.name, len(ITEMS), n_series, n_other, n_line, n_cloud_only,
         len(search_data), n_seg, out.stat().st_size / 1048576))
