# -*- coding: utf-8 -*-
"""生成全量回放清单页（文件名取自 config.json 的 files.catalog）：全部投稿按自动分类并列。

为什么不并进主索引：用户 2026-11-13 定过——现有各期的编号已被主索引、对照页、
纪要和 Word 全部引用，不能重编号。所以全量清单独立成页，设了期次的那部分只是子集。
数据源：classify.json（classify.py 产出）。
"""
import html
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import weblib
from config import CFG, full_title

ROOT = Path(__file__).resolve().parent
CAT = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
OUT = ROOT / CFG["files"]["catalog"]

items = sorted(CAT.values(), key=lambda x: (x["date"], x["bvid"]), reverse=True)
n = Counter(x["label"] for x in items)
have = sum(1 for x in items if x["has_transcript"])
# 「待转写」必须排除已有云端粗稿的条目：那些行右边挂着「云端粗稿」徽标，
# 卡片却把它们算进待转写，同一页两个数打架（11-17：徽标 41 个，卡片写 105）。
cloud = sum(1 for x in items if x["has_cloud"] and not x["has_transcript"])
pend = sum(1 for x in items if not x["has_transcript"] and not x["has_cloud"])
hours = sum(x["minutes"] for x in items) / 60


# 副标题里「第 1–68 期」「系列名」「其余 N 条」三样都是实例数据，写死的话换源之后
# 整句全假、而且看不出来是假的。所以按 classify.json 现算，缺哪段就不说哪段：
# 换成一个只有系列的号，后半句自动消失；换成一个不设期次的源，前半句也自动消失。
_eps = [x for x in items if x.get("in_episodes")]
_nos = sorted(x["no"] for x in _eps if x.get("no"))
_parts = []
if _nos:
    span = ("第 %d–%d 期" % (_nos[0], _nos[-1])) if _nos[0] != _nos[-1] else ("第 %d 期" % _nos[0])
    _parts.append("%s是「%s」系列" % (span, CFG["series"]))
if len(items) - len(_eps):
    _parts.append("其余 %d 条是同期其他投稿" % (len(items) - len(_eps)))
sub_note = ("；".join(_parts) + "。") if _parts else "共 %d 条投稿，按聊天 / 游戏自动分类并列。" % len(items)


def state(x, linked=False):
    # 有「对照」链接就说明是逐句稿，再盖一个「逐句稿」徽标是同义反复
    if x["has_transcript"]:
        return "" if linked else '<span class="st ok">逐句稿</span>'
    if x["has_cloud"]:
        return '<span class="st mid">云端粗稿</span>'
    # 「待转写」原本是个描边药丸，107 行每行一个，把整列压成一片灰盒子。
    # 它是默认状态、不是异常，所以只留淡字，不加框——加框的资格留给 9 条「云端粗稿」。
    return '<span class="st none">缺稿</span>'


# 标题前面那个账号名（可能带【】）全站一致，每行重复一遍只是把真正有区别的部分
# 往右挤。名字从 config.json 来——写死的话，换源之后清单页会把每行标题都剥错。
_BRAND = (CFG["brand"] or "").strip()
pat_title = (re.compile(r"^[【\[]?\s*%s\s*[】\]]?\s*" % re.escape(_BRAND), re.I)
             if _BRAND else None)
# 标题末尾的日期（2026.07.27）和左边「日期」列是同一个值，每行都印两遍。
pat_tail_date = re.compile(r"\s*\d{4}[.\-]\d{1,2}[.\-]\d{1,2}\s*$")


def title_html(x):
    """标题：剥掉全站统一的账号名前缀，把末尾那个和左边「日期」列重复的日期淡掉。

    不能直接删——系列名的期次标题去掉日期就只剩一个系列名，几十行一模一样，
    比重复还糟。所以保留原文、只降透明度：眼睛读到系列名，日期退成回声。
    """
    t = html.escape(pat_title.sub("", x["title"] or "") if pat_title else (x["title"] or ""))
    m = pat_tail_date.search(t)
    if m:
        t = t[: m.start()].rstrip() + '<span class="tail">%s</span>' % m.group(0).strip()
    return t


def row(x):
    bv = x["bvid"]
    watch = ROOT / "watch" / ("%s_%s.html" % (x["date"], bv))
    # 原片地址在 classify.py 里算好了（跟着数据源走）。取不到就不给链接——
    # 宁可只显示 BV，也别拼一个跳到 404 的假链接。
    u = x.get("url") or ""
    links = ['<a href="%s" target="_blank" rel="noopener">原片</a>' % html.escape(u)] if u else []
    if watch.exists():
        links.append('<a href="watch/%s_%s.html">对照</a>' % (x["date"], bv))
    no = ('<span class="no">第%02d期</span>' % x["no"]) if x.get("in_episodes") and x.get("no") else ""
    return (
        '<tr data-k="%s" data-s="%s">'
        '<td class="d">%s%s</td>'
        '<td class="t"><span class="tt">%s</span>'
        # 原来末尾还有个「1088×1920」——那是我判聊天/游戏用的原始尺寸，
        # 对看清单的人没有意义，分类列删掉之后它更没来由。
        # 「云端粗稿 / 待转写」从最右列挪到这里：它说的是这一条稿子的状态，
        # 不是「打开」这个动作。放在 BV 和时长后面，读起来是同一句话。
        '<span class="meta">%s · %s%s</span></td>'
        '<td class="s">%s</td>'
        "</tr>"
    ) % (
        x["label"],
        "1" if x["has_transcript"] else ("c" if x["has_cloud"] else "0"),
        html.escape(x["date"]), no,
        title_html(x), bv, x["length"] or "", state(x, watch.exists()),
        " ".join(links),
    )


def section(label, xs):
    """xs 是 classify.json 的原始条目（不是 row() 已格式化的 HTML 字符串）。"""
    if not xs:
        return ""
    h = sum(x["minutes"] for x in xs) / 60
    return (
        '<h2>%s直播 <span class="cnt">%d 条 · %.1f 小时</span></h2>'
        # 「分类」列删了：这一页已经按聊天/游戏分成两块，每块里每行都标同一个词，
        # 等于把标题又说了一遍。
        '<table><thead><tr><th>日期</th><th>标题 / BV</th>'
        # 表头原来叫「原片 / 对照」，而每行格子里又写着「原片」「对照」——
        # 表头把格子的内容先说了一遍，175 行读下来就是同一句话出现 350 次。
        # 表头只说这一列是干什么的（点开），具体点开什么由格子里的字交代。
        "<th>打开</th></tr></thead><tbody>%s</tbody></table>"
        % (label, len(xs), h, "\n".join(row(x) for x in xs))
    )


DOC = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>@@FULL@@ · 全量回放清单</title>
@@HEAD@@
<style>
  * { box-sizing:border-box; }
  body { margin:0; background:var(--paper); color:var(--ink);
         font-family:"PingFang SC","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif; }
  .wrap { max-width:1120px; margin:0 auto; padding:40px 22px 80px; }
  h1 { font-size:26px; margin:0 0 6px; letter-spacing:-.3px; }
  .sub { color:var(--muted); font-size:13px; line-height:1.7; }
  /* 统计卡的尺寸在 web/base.css（三页共用） */
  .filt { margin:18px 0 6px; display:flex; gap:8px; align-items:center; }
  .filt button { font:inherit; font-size:13px; padding:6px 14px; border-radius:8px; cursor:pointer;
                 border:1px solid var(--line); background:var(--surface); color:#444; }
  .filt button.on { background:var(--ink); color:var(--surface); border-color:var(--ink); }
  .filt .tip { color:var(--muted-2); font-size:12px; margin-left:6px; }
  h2 { font-size:16px; margin:30px 0 10px; }
  h2 .cnt { font-weight:400; color:var(--muted); font-size:12px; margin-left:8px; }
  table { width:100%; border-collapse:collapse; background:var(--surface); border:1px solid var(--line);
          border-radius:11px; overflow:hidden; }
  th { text-align:left; font-size:12px; color:var(--muted); font-weight:500;
       padding:9px 12px; background:var(--surface-2); border-bottom:1px solid var(--line-2); }
  td { padding:9px 12px; border-bottom:1px solid var(--line-3); font-size:13px; vertical-align:top; }
  tr:last-child td { border-bottom:0; }
  td.d { white-space:nowrap; color:var(--ink-3); font-variant-numeric:tabular-nums; }
  td.d .no { display:block; font-size:11px; color:var(--faint); margin-top:2px; }
  td.t .tt { display:block; line-height:1.5; }
  td.t .tail { color:var(--faint); margin-left:5px; }
  td.t .meta { display:block; color:var(--muted-2); font-size:11px; margin-top:3px;
               font-family:ui-monospace,Menlo,monospace; }
  /* 状态徽标跟在 BV 和时长后面，是这句话的一部分。.meta 是等宽字体，
     中文徽标混在等宽里会歪，所以这里显式换回正文字体，并留一点间距。 */
  td.t .meta .st { font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif;
                   margin-left:6px; vertical-align:1px; }
  .kind { font-size:11px; border-radius:6px; padding:1px 8px; white-space:nowrap; }
  .kind.k-chat { color:#3d5a80; border:1px solid var(--link-line); background:#eef4fb; }
  .kind.k-game { color:var(--accent); border:1px solid var(--warn-line); background:var(--warn-bg); }
  .st { font-size:11px; border-radius:6px; padding:1px 8px; white-space:nowrap; }
  .st.ok { color:var(--ok); background:var(--ok-bg); border:1px solid var(--ok-line); }
  .st.mid { color:#7a6428; background:#fbf6e8; border:1px solid #ecdfb8; }
  /* 默认态不上框：107 行描边盒子会比标题还显眼 */
  .st.none { color:var(--faint); padding:0; background:none; border:0; }
  /* 175 行每行「原片 / 对照」两个蓝字，整张表被染成横条纹。正文灰，hover 才亮。 */
  td.s a { color:var(--ink-3); text-decoration:none; font-size:12px; margin-right:6px;
           transition:color .12s; }
  td.s a:hover { color:var(--link); text-decoration:underline; }
  td.l { color:var(--ink-3); white-space:nowrap; }
  .foot { color:var(--muted-2); font-size:12px; margin-top:26px; line-height:1.8; }
</style></head>
<body data-page="catalog">
@@NAV@@
<div class="wrap" id="main">
  <h1>@@FULL@@ · 全量回放清单</h1>
  <div class="sub">@@SUB@@</div>
  <div class="stats">
    <div class="card"><div class="k">@@ALL@@</div><div class="l">投稿总数</div></div>
    <!-- 聊天 71 / 游戏 104 已经写在两块表格的 h2 里，再加上「71+104=175」，
         等于把同一个数说三遍。这里只留这个页面独有的进度与时长。 -->
    <div class="card"><div class="k">@@HAVE@@</div><div class="l">已有逐句稿</div></div>
    @@CLOUDCARD@@
    @@PENDCARD@@
    <div class="card"><div class="k">@@HOURS@@</div><div class="l">音频总小时</div></div>
  </div>
  <div class="filt">
    <button class="on" data-f="all">全部</button>
    <button data-f="聊天">聊天</button>
    <button data-f="游戏">游戏</button>
    @@PENDBTN@@
    <button data-f="cloud">云端粗稿</button>
  </div>
  @@BODY@@
  @@FOOT@@
</div>
<script>
const rows=[...document.querySelectorAll('tbody tr')];
document.querySelectorAll('.filt button').forEach(b=>{
  b.onclick=()=>{
    document.querySelectorAll('.filt button').forEach(x=>x.classList.remove('on'));
    b.classList.add('on');
    const f=b.dataset.f;
    rows.forEach(r=>{
      const ok = f==='all' ? true : (f==='todo' || f==='cloud') ? r.dataset.s===(f==='todo'?'0':'c') : r.dataset.k===f;
      r.style.display = ok ? '' : 'none';
    });
  };
});
</script>
</body></html>"""

body = (section("聊天", [x for x in items if x["label"] == "聊天"])
        + section("游戏", [x for x in items if x["label"] == "游戏"]))
doc = (DOC.replace("@@HEAD@@", weblib.head(page="catalog"))
          .replace("@@NAV@@", weblib.nav("catalog"))
          .replace("@@BODY@@", body)
          .replace("@@ALL@@", str(len(items)))
          .replace("@@CHAT@@", str(n["聊天"]))
          .replace("@@GAME@@", str(n["游戏"]))
          .replace("@@HAVE@@", str(have))
          .replace("@@CLOUDCARD@@",
                   ('<div class="card"><div class="k">%d</div><div class="l">云端粗稿</div></div>'
                    % cloud) if cloud else "")
          .replace("@@PENDCARD@@",
                   ('<div class="card"><div class="k">%d</div><div class="l">待转写</div></div>'
                    % pend) if pend else "")
          .replace("@@PENDBTN@@",
                   '<button data-f="todo">待转写</button>' if pend else "")
          .replace("@@HOURS@@", "%.0f" % hours)
          .replace("@@FULL@@", full_title())
          .replace("@@SUB@@", sub_note)
          .replace("@@FOOT@@", weblib.foot(
              "生成时间：" + datetime.now().strftime("%Y-%m-%d %H:%M")))
          .replace("@@TIME@@", datetime.now().strftime("%Y-%m-%d %H:%M")))
OUT.write_text(doc, encoding="utf-8")
print("已生成 %s（%d 条：聊天 %d / 游戏 %d；逐句 %d、云端粗稿 %d、待转写 %d；%.0f 小时）"
      % (OUT.name, len(items), n["聊天"], n["游戏"], have, cloud, pend, hours))
