# -*- coding: utf-8 -*-
"""生成「双轨总览」页：把本地逐句转写与云端粗稿放进同一个可检索页面。

不改变现有 make_page.py / make_watch.py，独立产物，避免破坏已有页面。

数据：
  - episodes.json              64 期元数据
  - transcripts/<date>_<bv>.json        本地 turbo 逐句（有 .done 才算完成）
  - transcripts/_cloud/<date>_<bv>.json 云端 SenseVoice 粗稿（5 分钟一块）
  - faces/<date>/<bv>_1..3.jpg          每期三张帧图
"""
import json
import re
from pathlib import Path

import page_map
import corrections_rules
import weblib
from config import CFG, full_title, platform

WB_BADGE_CSS = '<style id="wbPageSrvBadge">\n.wb-srv{font-family:inherit;font-size:12.5px;line-height:1.5;color:#b42318;cursor:pointer;\n  padding:5px 13px;border:1px solid #fecdca;border-radius:999px;white-space:nowrap;\n  background:#fef3f2;transition:.15s}\n.wb-srv:hover{background:#fee4e2;border-color:#fda29b}\n.wb-srv.on{color:#15803d;background:#f0fdf4;border-color:#bbf7d0}\n.state .wb-srv{margin-left:10px}\n</style>'
WB_BADGE_JS = '<script id="wbPageSrvLogic">\n(function(){\n  var CMD=\'双击项目目录下的「启动页面服务.bat」\';\n  function copy(b){\n    var ta=document.createElement(\'textarea\');ta.value=CMD;\n    ta.style.cssText=\'position:fixed;top:-1000px;opacity:0\';\n    document.body.appendChild(ta);ta.select();\n    var ok=false;try{ok=document.execCommand(\'copy\');}catch(e){}\n    document.body.removeChild(ta);\n    b.textContent=ok?\'✓ 启动命令已复制\':\'请双击「启动页面服务.bat」\';\n    setTimeout(function(){b.textContent=\'● 页面服务未启动 · 点此启动\';},2600);\n  }\n  window.wbSrvBadge=function(){\n    var b=document.createElement(\'button\');b.type=\'button\';b.className=\'wb-srv\';\n    b.textContent=\'● 页面服务未启动 · 点此启动\';b.title=CMD;\n    b.addEventListener(\'click\',function(){copy(b);});return b;\n  };\n  window.wbSrvInstall=function(){\n    var slots=document.querySelectorAll(\'[data-wbsrv-slot]\');\n    for(var i=0;i<slots.length;i++){\n      var s=slots[i];if(s.dataset.done)continue;s.dataset.done=\'1\';\n      s.appendChild(window.wbSrvBadge());\n    }\n    fetch(\'http://127.0.0.1:8800/\',{mode:\'no-cors\'})\n      .then(function(){var bs=document.querySelectorAll(\'.wb-srv\');\n        for(var j=0;j<bs.length;j++){bs[j].className=\'wb-srv on\';bs[j].textContent=\'● 页面服务已启动\';bs[j].title=\'在线\';}})\n      .catch(function(){});\n  };\n  if(document.readyState===\'loading\')document.addEventListener(\'DOMContentLoaded\',wbSrvInstall);\n  else wbSrvInstall();\n  setTimeout(wbSrvInstall,800);setTimeout(wbSrvInstall,2500);setTimeout(wbSrvInstall,6000);\n})();\n</script>'


ROOT = Path(__file__).resolve().parent
EPS = ROOT / "episodes.json"
TRANS = ROOT / "transcripts"
CLOUD = TRANS / "_cloud"
FACES = ROOT / "faces"
OUT = ROOT / CFG["files"]["site"]
PAGES = page_map.load()            # 累计秒 -> 第几P + P内秒，全靠它


def fmt(t):
    t = int(t or 0)
    return "%02d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def clean(s):
    return re.sub(r"\s+", " ", (s or "").strip())


def load_segs(p: Path):
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    # 顺手滤掉 whisper 自动补的频道套话（"请不吝点赞…"那类），它们不是人说的话
    return [[round(float(x.get("start", 0)), 1), clean(x.get("text", ""))]
            for x in d
            if clean(x.get("text", "")) and not corrections_rules.is_noise(x.get("text"))]


def main():
    # 数据源从 episodes.json（68 期）扩到 classify.json（全量 175 条）。
    # 到 11-17 云端批次跑完，107 条「其他投稿」都有粗稿了，
    # 只给系列 68 期做总览等于把一半内容留在页面外。
    cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
    eps = [{"bvid": v["bvid"], "date": v["date"],
            "no": v.get("no") if v.get("in_episodes") else 0,
            "title": v.get("title", ""), "url": v.get("url", ""),
            "in_series": bool(v.get("in_episodes"))}
           for v in cat.values()]
    eps.sort(key=lambda e: e["date"], reverse=True)
    data = []
    for e in eps:
        date, bvid = e["date"], e["bvid"]
        stem = "%s_%s" % (date, bvid)
        local = TRANS / (stem + ".json")
        cloud = CLOUD / (stem + ".json")
        kind, segs = "none", []
        if (TRANS / (stem + ".done")).exists() and local.exists():
            segs = load_segs(local)
            kind = "line" if segs else "none"
        if kind == "none" and cloud.exists():
            segs = load_segs(cloud)
            kind = "cloud" if segs else "none"

        # 时间码要能跳回 B 站原片：先把累计秒换成「第几P + P内秒」。
        # 多P的期（本系列大部分都是）不换算就会跳到不相干的位置。
        segs = page_map.annotate(segs, PAGES.get(bvid), bvid)

        imgs = []
        for i in (1, 2, 3):
            p = FACES / date / ("%s_%d.jpg" % (bvid, i))
            if p.exists():
                imgs.append("faces/%s/%s_%d.jpg" % (date, bvid, i))

        # 句子不再塞进这个 JSON：175 条全量有 19 MB，页面每次刷新都要
        # 下载并解析一遍。这里只留「几条、摘要」，原文点开抽屉时按条去取。
        data.append({
            "no": int(e["no"] or 0), "date": date, "bvid": bvid,
            "title": e.get("title", ""), "url": e.get("url", ""),
            "kind": kind, "n": len(segs), "imgs": imgs,
            "ex": " ".join(x[1] for x in segs[:3])[:110],
            "series": 1 if e.get("in_series") else 0,
            # 粗稿也有对照页（make_watch.py 会用 cloud_split 切句渲染），
            # 原来这里只认 line，105 条粗稿在页面上点不进任何内容。
            "watch": ("watch/%s.html" % stem) if kind in ("line", "cloud") else "",
        })

    n_line = sum(1 for x in data if x["kind"] == "line")
    n_cloud = sum(1 for x in data if x["kind"] == "cloud")
    n_none = len(data) - n_line - n_cloud
    # 只数逐句稿：粗稿的行是 cloud_split 按标点切出来的，
    # 把两种来源的「行」加在一起叫「条原文」就是两个口径混算（这坑踩过）。
    n_segs = sum(x["n"] for x in data if x["kind"] == "line")
    n_series = sum(1 for x in data if x["series"])
    n_other = len(data) - n_series

    # 数据单独落盘：内联进 HTML 会让这个页面变成 5.9 MB，而且每次打开都要重新下载。
    # 拆出去之后 HTML 只剩骨架，JSON 可以被浏览器缓存。
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "site_data.json").write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"),
        encoding="utf-8")

    # 用占位符替换，不能用 % 格式化：CSS 里的 33.33% 会被当成格式符
    # 「0 期待转」不是信息，是一个维度结束了。为 0 就整项不出，
    # 免得页面上摆着一个永远点不出东西的按钮。
    none_stat = ('<div class="card"><div class="k">%d</div><div class="l">待转写</div></div>' % n_none) if n_none else ""
    none_btn = '<button class="fb" data-f="none">未转写</button>' if n_none else ""
    # 粗稿是过渡态：转写全部完成后它一定是 0，那时这张卡和那个筛选按钮都点不出东西。
    cloud_stat = ('<div class="card"><div class="k">%d</div><div class="l">粗稿</div></div>' % n_cloud) if n_cloud else ""
    cloud_btn = '<button class="fb" data-f="cloud">粗稿</button>' if n_cloud else ""
    # 粗稿是过渡态，全转成逐句之后这句说明就没有对象了，一起收掉
    foot_note = "粗稿是 5 分钟一段的云端转写，专名可能不准。" if n_cloud else ""
    html = HTML
    for k, v in {
        "@@FULL@@": full_title(),
        "@@FOOT@@": weblib.foot(foot_note),
        "@@HEAD@@": weblib.head(page="site"),
        "@@NAV@@": weblib.nav("site"),
 "@@WB_CSS@@": WB_BADGE_CSS, "@@WB_JS@@": WB_BADGE_JS,
        "@@TOTAL@@": len(data),
        "@@N_LINE@@": n_line,
        "@@N_SERIES@@": n_series, "@@N_OTHER@@": n_other, "@@N_CLOUD_STAT@@": cloud_stat, "@@N_CLOUD_BTN@@": cloud_btn,
        "@@N_NONE_STAT@@": none_stat, "@@N_NONE_BTN@@": none_btn,
        "@@N_SEGS@@": format(n_segs, ","),
        "@@PLAT@@": platform() + "原片",
    }.items():
        html = html.replace(k, str(v))
    OUT.write_text(html, encoding="utf-8")
    print("生成 %s（%d 期：逐句 %d / 粗稿 %d / 未转写 %d，共 %d 段，%.1f MB）"
          % (OUT.name, len(data), n_line, n_cloud, n_none, n_segs,
             len(html.encode("utf-8")) / 1048576))


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@FULL@@ · 双轨总览</title>
@@HEAD@@
<style>
:root{
  /* 只保留本页特有的语义色；--ink / --muted / --line / --accent
     与 web/base.css 同名，删掉本地定义即自动继承全局令牌，避免两套灰阶打架。 */
  --bg:var(--paper); --card:var(--surface);
  --accent:var(--link); --accent-soft:var(--link-bg);
  --line-c:var(--ok); --line-bg:var(--ok-bg); --cloud-c:#9a6320; --cloud-bg:var(--warn-bg);
  --none-bg:var(--surface-3); --none-c:var(--muted);
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:28px 22px 80px}
header{margin-bottom:22px}
h1{font-size:25px;font-weight:650;margin:0 0 6px;letter-spacing:.3px}
.sub{color:var(--muted);font-size:13px}
/* 统计卡改成和另两页同一套 .stats / .card（定义在 web/base.css）。
   原来是第三种尺寸：一行式 chip，字号 17、padding 9/14、圆角 10，
   另两页分别是 21/12-17/11 和 20/11-16/11。切页时那排数字会跳。 */
.bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
#q{flex:1;min-width:260px;padding:11px 14px;border:1px solid var(--line);
  border-radius:9px;background:var(--card);font-size:15px;color:var(--ink);outline:none}
#q:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.filters{display:flex;gap:6px;flex-wrap:wrap}
.fb{padding:8px 13px;border:1px solid var(--line);border-radius:8px;background:var(--card);
  color:var(--muted);cursor:pointer;font-size:13px}
/* 选中态原来是实心亮蓝（#0b6bcb），压在一片暖米色里有如一块塑料片。
   链接保留蓝（用户要能认出那是链接），但「当前选中的筛选」用深墨底，
   和索引页的黑按钮、页面的黑标题同一个调子。 */
.fb.on{background:var(--ink);border-color:var(--ink);color:var(--surface)}
#hint{font-size:12px;color:var(--muted);margin:0 0 16px}
#res{margin-bottom:24px}
.hit{background:var(--card);border:1px solid var(--line);border-radius:9px;
  padding:10px 13px;margin-bottom:7px;font-size:13.5px}
.hit .meta{color:var(--muted);font-size:12px;margin-bottom:3px}
.hit .meta a{color:var(--accent);text-decoration:none}
.hit em{font-style:normal;background:#f6e6a8;border-radius:2px;padding:0 1px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(268px,1fr));gap:15px}
.ep{background:var(--card);border:1px solid var(--line);border-radius:12px;
  overflow:hidden;cursor:pointer;transition:transform .14s,box-shadow .14s}
.ep:hover{transform:translateY(-2px);box-shadow:0 6px 20px rgba(0,0,0,.07)}
/* 三张 9:16 竖屏帧并排。原来 gap 只有 2px、高 118，图被 cover 裁掉两成高度、
   三张又贴成一条，看着像一张横幅被切开——加间距、放回接近原图的比例。 */
.thumbs{display:flex;gap:6px;padding:8px 8px 0;min-height:166px}
.thumbs img{width:33.33%;object-fit:cover;height:150px;flex:1;min-width:0;
  border-radius:7px;background:var(--line-2)}
.thumbs .ph{width:100%;display:flex;align-items:center;justify-content:center;
  color:var(--muted);font-size:12px;height:150px}
.grid > .state{grid-column:1/-1}
.body{padding:11px 13px 13px}
.top{display:flex;align-items:center;gap:7px;margin-bottom:5px}
.no{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
/* 期次后面跟一个淡淡的点，和日期分开：没有期次的条目根本不会渲染 .no，
   所以这个分隔符不会单独跑出来。 */
.no::after{content:"·";margin-left:6px;color:var(--faint)}
.date{font-size:13px;font-weight:600}
.tag{font-size:11px;padding:2px 7px;border-radius:5px;font-weight:600;margin-left:auto}
.t-line{background:var(--line-bg);color:var(--line-c)}
.t-cloud{background:var(--cloud-bg);color:var(--cloud-c)}
.t-none{background:var(--none-bg);color:var(--none-c)}
.excerpt{font-size:12.5px;color:var(--muted);line-height:1.55;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.acts{display:flex;gap:12px;margin-top:9px;font-size:12px}
/* 卡片底下这排「逐句对照 / B站原片」每张卡各一组，用高饱和蓝会把整页染花。
   正文灰，hover 才亮。 */
.acts a{color:var(--ink-3);text-decoration:none;transition:color .12s}
.acts a:hover{color:var(--link);text-decoration:underline}
/* 顶栏是 sticky z-index:40，抽屉原来只有 10——打开后标题和 × 全被顶栏压住，
   屏幕上只看得到「逐句转写 · N 段」那一行。抽屉是真弹层，必须压在顶栏上面。 */
#mask{position:fixed;inset:0;background:rgba(30,27,22,.42);display:none;z-index:50}
#drawer{position:fixed;top:0;right:0;bottom:0;width:min(680px,92vw);background:var(--bg);
  z-index:60;transform:translateX(101%);transition:transform .22s;display:flex;flex-direction:column}
#drawer.on{transform:translateX(0)}
.dhead{padding:18px 20px;border-bottom:1px solid var(--line);background:var(--card)}
.dhead h2{margin:0 0 4px;font-size:17px;font-weight:650}
.dhead .dm{font-size:12px;color:var(--muted)}
#close{float:right;border:0;background:none;font-size:22px;color:var(--muted);cursor:pointer;line-height:1}
#dbody{flex:1;overflow:auto;padding:14px 20px 40px}
.seg{padding:8px 10px;border-radius:7px;margin-bottom:3px;font-size:13.5px;line-height:1.7}
.seg:hover{background:var(--card)}
.tm{color:var(--accent);font-size:11.5px;font-variant-numeric:tabular-nums;
  margin-right:9px;cursor:pointer;user-select:all;text-decoration:none}
a.tm:hover{text-decoration:underline}
.foot{font-size:12px;color:var(--muted);margin-top:30px;border-top:1px solid var(--line);padding-top:14px}
@media(max-width:600px){.wrap{padding:18px 12px 60px}h1{font-size:20px}}
</style>
</head>
@@WB_CSS@@
@@WB_JS@@
<body data-page="site">
@@NAV@@
<div class="wrap" id="main">
<header>
  <h1>@@FULL@@ · 双轨总览</h1>
</header>
<div class="stats">
  <div class="card"><div class="k">@@TOTAL@@</div><div class="l">条投稿</div></div>
  <div class="card"><div class="k">@@N_LINE@@</div><div class="l">逐句稿</div></div>
  @@N_CLOUD_STAT@@
  @@N_NONE_STAT@@
  <div class="card"><div class="k">@@N_SEGS@@</div><div class="l">条逐句</div></div>
</div>
<div class="bar">
  <input id="q" placeholder="搜内容，比如「关键词」「某个人」「某场游戏」…" autocomplete="off">
  <div class="filters">
    <button class="fb on" data-f="all">全部</button>
    <button class="fb" data-f="series">系列 @@N_SERIES@@</button>
    <button class="fb" data-f="other">其他 @@N_OTHER@@</button>
    <button class="fb" data-f="line">逐句</button>
    @@N_CLOUD_BTN@@
    @@N_NONE_BTN@@
  </div>
</div>
<p id="hint"></p>
<div id="res"></div>
<div class="grid" id="grid"></div>
@@FOOT@@
</div>
<div id="mask"></div>
<div id="drawer">
  <div class="dhead"><button id="close">×</button><h2 id="dtitle"></h2><div class="dm" id="dm"></div></div>
  <div id="dbody"></div>
</div>
<script>
const DATA = [];
// 「B站原片」这几个字跟着数据源走：换抖音之后还印 B站 就是假的。生成时填进来。
const PLAT = '@@PLAT@@';
function loadData(){
  if(location.protocol==='file:')
    return Promise.reject(new Error('数据文件取不到。请双击「启动页面服务.bat」用 http 打开。'));
  // fetch 失败时浏览器只给 "Failed to fetch"，对用户没有信息量，这里统一换成能照做的说法
  return fetch('data/site_data.json').then(r=>{
    if(!r.ok) throw new Error('HTTP '+r.status);
    return r.json();
  }).catch(e=>{
    throw new Error('数据没载入成功（'+e.message+'）。请确认「启动页面服务.bat」还开着，再刷新本页。');
  });
}
const $ = s => document.querySelector(s);
const grid = $('#grid'), res = $('#res'), q = $('#q');
let filter = 'all';

function esc(s){return (s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function tag(k){
  // 逐句卡下面本来就有「逐句对照」链接，顶部再盖一个「逐句」是同义反复；
  // 只有「粗稿」没有对应链接，需要这个徽标说明它为什么打不开对照页。
  return k==='cloud' ? '<span class="tag t-cloud">粗稿</span>'
       : k==='none'  ? '<span class="tag t-none">缺稿</span>'
       : '';
}
function excerpt(x){
  return x.ex || (x.kind==='none' ? '暂无转写' : '（摘要为空）');
}
function render(list){
  // 首屏大约排得下 6 张卡（1440 下 3 列 × 2 行）。这 18 张图如果也是 lazy，
  // 浏览器要等布局算完才决定发请求，实测一秒后第二行还是一片灰块。
  // 给它们 eager；剩下的照旧 lazy——204 张全 eager 会互相抢带宽，首屏更慢。
  grid.innerHTML = list.map((x,i)=>{
    const how = i < 6 ? 'eager' : 'lazy';
    // 不淡入：opacity 起 0 时，未加载的图连占位色都看不见，首屏会变成一片空白卡，
    // 比灰块更糟。灰块至少说明「在加载」。alt 留空，避免慢网时弹出文件名。
    const th = x.imgs.length
      ? x.imgs.map(p=>'<img src="'+p+'" loading="'+how+'" alt="">').join('')
      : '<div class="ph">暂无帧图</div>';
    const acts = [];
    if(x.watch) acts.push('<a href="'+x.watch+'" target="_blank">'
      + (x.kind==='cloud' ? '粗稿对照' : '逐句对照') + '</a>');
    acts.push('<a href="'+x.url+'" target="_blank">'+PLAT+'</a>');
    // 没有期次的条目（107 条其他投稿）不印 00，那会看起来像「第 0 期」
    const noTxt = x.no ? '<span class="no">'+String(x.no).padStart(2,'0')+'</span>' : '';
    return '<div class="ep" data-bv="'+x.bvid+'">'
      + '<div class="thumbs">'+th+'</div>'
      + '<div class="body"><div class="top">'+noTxt
      + '<span class="date">'+x.date+'</span>'+tag(x.kind)+'</div>'
      + '<div class="excerpt">'+esc(excerpt(x))+'</div>'
      + '<div class="acts">'+acts.join('')+'</div></div></div>';
  }).join('');
}
let applySeq = 0;

async function apply(){
  const kw = q.value.trim();
  let list = DATA.filter(x=> filter==='all' ? true
    : filter==='series' ? x.series===1
    : filter==='other'  ? x.series===0
    : x.kind===filter);
  if(!kw){
    res.innerHTML=''; applySeq++;
    $('#hint').textContent = (list.length === DATA.length)
      ? '' : ('筛出 ' + list.length + ' 条。');
    render(list); return;
  }
  // 全文检索交给后端：句子不在这个页面里了（175 条有 19 MB）。
  // 同一套接口索引页也在用，两页的命中结果不会各说各话。
  const seq = ++applySeq;
  res.innerHTML = '<div class="hit"><div class="meta">检索中…</div></div>';
  let j;
  try {
    const r = await fetch('/api/search?q=' + encodeURIComponent(kw), {cache:'no-store'});
    j = await r.json();
    if(!j.ok) throw new Error(j.err || ('HTTP ' + r.status));
  } catch(err){
    if(seq!==applySeq) return;
    res.innerHTML = '<div class="hit"><div class="meta">检索没跑起来：'+esc(err.message)
      + '（这一页要从本地服务打开）</div></div>';
    render(list); return;
  }
  if(seq!==applySeq) return;
  const allow = new Set(list.map(x=>x.bvid));
  const hits = j.items.filter(it=>allow.has(it.b));
  $('#hint').textContent='命中 '+j.n+' 处（来自 '+new Set(j.items.map(it=>it.b)).size+' 条）'
    + (j.more?'，仅显示前 '+j.items.length+' 处':'');
  res.innerHTML = hits.map(it=>{
    const x = DATA.find(e=>e.bvid===it.b) || {no:it.n, date:it.d};
    const low = it.x.toLowerCase(), i = low.indexOf(kw.toLowerCase());
    const a = Math.max(0,i-32), b2 = Math.min(it.x.length, i+kw.length+52);
    const html = (a?'…':'')+esc(it.x.slice(a,i))+'<em>'+esc(it.x.slice(i,i+kw.length))+'</em>'
      + esc(it.x.slice(i+kw.length,b2))+(b2<it.x.length?'…':'');
    return '<div class="hit"><div class="meta">'+(x.no?String(x.no).padStart(2,'0')+' · ':'')+it.d
      +' · <a class="tm" href="https://www.bilibili.com/video/'+it.b+'/?p='+(it.pp||1)
      +'&t='+(it.pt||0)+'" target="_blank" rel="noopener" title="跳到原片的这一处">'
      + fmt(it.t)+'</a> · '+(it.k===1?'粗稿':'逐句')+'</div><div>'+html+'</div></div>';
  }).join('');
  render(list);
}
function jurl(x,s){
  return 'https://www.bilibili.com/video/'+x.bvid+'/?p='+(s[2]||1)+'&t='+(s[3]||0);
}
function fmt(t){t=Math.round(t);return String(t/3600|0).padStart(2,'0')+':'+String(t%3600/60|0).padStart(2,'0')+':'+String(t%60).padStart(2,'0');}
async function openEp(bv){
  // 唯一键用 bvid：107 条其他投稿没有期次，按 no 查会全部命中第一条
  const x=DATA.find(e=>e.bvid===bv); if(!x) return;
  $('#dtitle').innerHTML=(x.no?String(x.no).padStart(2,'0')+' · ':'')+x.date
    +' · <a href="'+x.url+'" target="_blank" '
    +'rel="noopener" style="font-size:12px">'+PLAT+'</a>';
  // 抽屉标题上已经有期次和日期了，这里只留「什么样的稿、多长、叫什么」。
  // 标题里【账号名】和末尾日期是每一条都一样的模板，剥掉。
  const ttl = (x.title||'').replace(/^【[^】]*】\s*/,'')
                            .replace(/\s*\d{4}[.\-]\d{1,2}[.\-]\d{1,2}\s*$/,'');
  $('#dm').textContent=(x.kind==='line'?'逐句转写':'内容粗稿')+' · '+x.n+' 段 · '+ttl;
  $('#dbody').innerHTML = '<p style="color:var(--muted)">正在取这一条的原文…</p>';
  $('#drawer').classList.add('on'); $('#mask').style.display='block';
  let segs = [];
  try {
    const r = await fetch('/api/segs?bv=' + encodeURIComponent(bv), {cache:'no-store'});
    const j = await r.json();
    if(!j.ok) throw new Error(j.err || ('HTTP ' + r.status));
    segs = j.segs;
  } catch(err){
    $('#dbody').innerHTML = '<p style="color:var(--muted)">取不到原文：'+esc(err.message)+'</p>';
    return;
  }
  if($('#dtitle').textContent.indexOf(x.date) < 0) return;   // 期间又点了别的条
  $('#dbody').innerHTML = segs.length
    ? segs.map(s=>'<div class="seg"><a class="tm" href="'+jurl(x,s)+'" target="_blank" '
        +'rel="noopener" title="跳到原片的这一处">'+fmt(s[0])+'</a>'+esc(s[1])+'</div>').join('')
    : '<p style="color:var(--muted)">这一条还没有稿。</p>';
}
function closeEp(){$('#drawer').classList.remove('on');$('#mask').style.display='none';}
document.addEventListener('click',e=>{
  const o=e.target.closest('[data-open]');
  if(o){openEp(o.dataset.open);return;}
  const ep=e.target.closest('.ep');
  if(ep && !e.target.closest('a')) openEp(ep.dataset.bv);
  const b=e.target.closest('.fb');
  if(b){document.querySelectorAll('.fb').forEach(x=>x.classList.remove('on'));
        b.classList.add('on');filter=b.dataset.f;apply();}
});
q.addEventListener('input',apply);
$('#close').onclick=closeEp; $('#mask').onclick=closeEp;
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeEp();});

// 先给骨架态，数据到了再渲染；取不到就把原因写在原位，不要留一片空白
grid.innerHTML = '<div class="state loading">正在载入 68 期索引…</div>';
loadData().then(d=>{ DATA.push(...d); apply(); })
          .catch(err=>{ grid.innerHTML = '<div class="state err">' + esc(err.message) + '<span data-wbsrv-slot></span></div>'; wbSrvInstall(); });
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
