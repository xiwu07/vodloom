# -*- coding: utf-8 -*-
"""生成「双轨对照」页：左边本地逐句稿，右边云端粗稿，按 5 分钟块并排。

这一版主打**边听边改**：
  - 点左边任一句，直接用本地播放服务播那一句（纯音频流，秒级 seek）
  - 双击句子即可改字，改完自动存在浏览器里；可导出 JSON 汇总
  - 播放进度会跟着高亮当前句，滚动自动跟随

音频为什么要走本地服务：B站嵌入播放器是跨域黑盒，拿不到 currentTime 也设不了，
每点一次都要重载黑屏 1–3 秒，做听写没法用。serve_player.py 把音频流代理出来后，
seek 归页面自己管。服务没启动时页面不报错，退回「跳 B 站」。

用法：python make_side_by_side.py
"""
import json
import re
from datetime import datetime
from pathlib import Path

import page_map
from corrections_rules import is_noise

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
CLOUD = TRANS / "_cloud"
EPS = ROOT / "episodes.json"
OUT = ROOT / "双轨对照.html"
BLOCK = 300
PAGES = page_map.load()
PORT = 8752


def norm(s):
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s or "")


def ratio(a, b):
    if not a or not b:
        return 0.0
    ba = set(a[i:i+2] for i in range(len(a)-1))
    bb = set(b[i:i+2] for i in range(len(b)-1))
    return len(ba & bb) / len(bb) if bb else 0.0


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def hms(t):
    t = int(t)
    return "%02d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def main():
    eps = {e["no"]: e for e in load(EPS)}
    data = []
    for lp in sorted(TRANS.glob("*.json")):
        cp = CLOUD / lp.name
        if not cp.exists():
            continue
        stem = lp.stem
        parts = stem.split("_")
        date, bvid = parts[0], parts[1]
        meta = next((e for e in eps.values() if e["date"] == date and e["bvid"] == bvid), None)
        if not meta:
            continue
        doc = PAGES.get(bvid) or {}
        pgs = [[p["page"], p["cid"], p["duration"]] for p in doc.get("pages", [])]
        local, cloud = load(lp), load(cp)
        lb, cb = {}, {}
        for s in local:
            if is_noise(s.get("text")):      # whisper 自动补的频道套话，不是人说的
                continue
            k = int(s["start"] // BLOCK)
            lb.setdefault(k, []).append((s["start"], s["text"].strip()))
        for s in cloud:
            if is_noise(s.get("text")):
                continue
            k = int(s["start"] // BLOCK)
            cb[k] = cb.get(k, "") + s["text"].strip()
        blocks = []
        for k in sorted(set(lb) | set(cb)):
            lseg = lb.get(k, [])
            ctext = cb.get(k, "")
            ltext = norm("".join(t for _, t in lseg))
            r = max(ratio(ltext, norm(ctext)), ratio(norm(ctext), ltext))
            bp, bt = page_map.to_player(doc, k * BLOCK)
            blocks.append({
                "t": k * BLOCK, "p": bp, "tt": bt, "r": round(r, 2),
                "l": [[hms(t), txt, list(page_map.to_player(doc, t)), round(t, 2)]
                      for t, txt in lseg],
                "c": ctext,
            })
        data.append({"no": int(meta["no"]), "date": date, "bvid": bvid,
                     "url": meta["url"], "pgs": pgs, "blocks": blocks})

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = (HTML.replace("@@DATA@@", payload)
                .replace("@@META@@", "%s · %d 期" % (datetime.now().strftime("%Y-%m-%d %H:%M"), len(data)))
                .replace("@@PORT@@", str(PORT)))
    OUT.write_text(html, encoding="utf-8")
    n_sent = sum(len(b["l"]) for d in data for b in d["blocks"])
    print("生成 %s（%d 期，%d 句，%.1f MB）"
          % (OUT.name, len(data), n_sent, len(html.encode()) / 1048576))


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>双轨对照 · 边听边改</title>
<style>
:root{--bg:#f7f6f3;--card:#fff;--ink:#23211d;--muted:#8a857c;--line:#e5e1d9;
--accent:#8a5a44;--soft:#f3e9e2;--warn:#fbf0de;--warnc:#9a6320;--ok:#e8f2ec;--okc:#2f6b52;
--now:#fff3d6;--edit:#eaf2fb;--editc:#2c5d8f}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1440px;margin:0 auto;padding:16px 18px 200px}
h1{font-size:20px;font-weight:650;margin:0 0 3px}
.sub{color:var(--muted);font-size:12.5px;margin-bottom:12px}
.bar{display:flex;gap:9px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
select,#q{padding:8px 11px;border:1px solid var(--line);border-radius:8px;background:var(--card);
  color:var(--ink);font-size:13.5px;outline:none}
#q{flex:1;min-width:200px}
#q:focus,select:focus{border-color:var(--accent)}
.fb{padding:7px 11px;border:1px solid var(--line);border-radius:8px;background:var(--card);
  color:var(--muted);cursor:pointer;font-size:12.5px;text-decoration:none;display:inline-block}
.fb.on{background:var(--accent);border-color:var(--accent);color:#fff}
#hint{font-size:12px;color:var(--muted);margin:0 0 10px}
.blk{display:grid;grid-template-columns:1fr 1fr;background:var(--card);
  border:1px solid var(--line);border-radius:10px;margin-bottom:10px;overflow:hidden}
.bhead{grid-column:1/-1;display:flex;gap:9px;align-items:center;padding:7px 12px;
  background:#faf9f6;border-bottom:1px solid var(--line);font-size:12px}
.tm{color:var(--accent);font-weight:600;font-variant-numeric:tabular-nums;text-decoration:none}
.tm:hover,a.lt:hover{text-decoration:underline}
.tag{padding:1px 7px;border-radius:5px;font-size:11px;font-weight:600}
.t-warn{background:var(--warn);color:var(--warnc)}
.t-ok{background:var(--ok);color:var(--okc)}
.col{padding:8px 12px;min-width:0}
.col+.col{border-left:1px solid var(--line)}
.lab{font-size:11px;color:var(--muted);margin-bottom:6px;font-weight:600}
.row{display:flex;gap:8px;padding:3px 6px;border-radius:6px;cursor:pointer;font-size:13px;line-height:1.6}
.row:hover{background:#f5f3ef}
.row.now{background:var(--now)}
.row.edited{background:var(--edit);box-shadow:inset 2px 0 0 var(--editc)}
.row.now.edited{background:linear-gradient(90deg,var(--now),var(--edit))}
/* 已核对：整行压暗，左侧圆点点亮。核对状态和「改过」是两件事，分开记 */
.row.chk{opacity:.58}
.row .dot{flex:0 0 13px;height:13px;margin-top:4px;border:1.5px solid var(--line);
  border-radius:50%;cursor:pointer;background:#fff}
.row.chk .dot{background:var(--okc);border-color:var(--okc)}
#prog{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
#progbar{width:80px;height:4px;background:var(--line);border-radius:2px;overflow:hidden}
#progbar i{display:block;height:100%;width:0;background:var(--okc);transition:width .2s}
.lt{color:var(--accent);font-size:11px;flex:0 0 58px;font-variant-numeric:tabular-nums;
  text-decoration:none;padding-top:2px}
.tx{flex:1;min-width:0;outline:none}
.edmode .tx{cursor:text;box-shadow:inset 0 -1px 0 #d8c9a8}
.tx[contenteditable="true"]{background:#fff;box-shadow:0 0 0 1.5px var(--editc);border-radius:4px;padding:0 3px}
.cloud{font-size:13px;line-height:1.75;color:#4a463f}
em{font-style:normal;background:#f6e6a8;border-radius:2px}
.empty{color:var(--muted);font-size:12px}
/* 底部播放条 */
#play{position:fixed;left:0;right:0;bottom:0;background:rgba(255,255,255,.97);
  border-top:1px solid var(--line);box-shadow:0 -4px 18px rgba(0,0,0,.06);
  padding:8px 16px;display:flex;gap:12px;align-items:center;z-index:50;backdrop-filter:blur(6px)}
#play .btn{border:1px solid var(--line);background:var(--card);border-radius:8px;
  padding:6px 12px;cursor:pointer;font-size:13px;color:var(--ink)}
#play .btn.main{background:var(--accent);border-color:var(--accent);color:#fff;min-width:64px}
#play .clock{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums;flex:0 0 auto}
#seek{flex:1;accent-color:var(--accent)}
#play .state{font-size:12px;color:var(--muted);flex:0 0 auto}
#play .state.bad{color:#b4462f}
#cnt{font-size:12px;color:var(--editc);font-weight:600}
@media(max-width:860px){.blk{grid-template-columns:1fr}.col+.col{border-left:0;border-top:1px solid var(--line)}
 #play{flex-wrap:wrap}.wrap{padding-bottom:230px}}
</style></head><body><div class="wrap">
<h1>双轨对照 · 边听边改</h1>
<div class="sub">点左边任一句＝从那一句开始播（要先开本地播放服务，否则只提示不出声）；<b>双击句子＝改字，没开服务也能改</b>。绿标接近、橙标分歧，优先看橙标。@@META@@</div>
<div class="bar">
  <select id="ep"></select>
  <input id="q" placeholder="高亮关键词…" autocomplete="off">
  <button class="fb" id="only">只看分歧</button>
  <a class="fb" id="bili" href="#" target="_blank" style="text-decoration:none">B站原片</a>
  <button class="fb" id="ed" title="开启后单击句子就能改字，不必双击">✎ 编辑</button>
  <button class="fb" id="exp">导出修改</button>
  <label class="fb" for="imp">导入修改</label>
  <input id="imp" type="file" accept=".json" hidden>
  <span id="cnt"></span>
  <span id="prog"><span id="progbar"><i></i></span><span id="progtxt"></span></span>
</div>
<p id="hint"></p>
<div id="list"></div>
</div>
<div id="play">
  <button class="btn main" id="toggle">▶ 播放</button>
  <span class="clock" id="clock">00:00 / 00:00</span>
  <input type="range" id="seek" min="0" max="1000" value="0">
  <select id="rate">
    <option value="0.75">0.75×</option>
    <option value="1" selected>1.0×</option>
    <option value="1.25">1.25×</option>
    <option value="1.5">1.5×</option>
  </select>
  <button class="btn" id="loop" title="L">循环本句</button>
  <span class="state" id="pstate">检测播放服务…</span>
</div>
<audio id="au" preload="auto"></audio>
<script>
const DATA = @@DATA@@;
const BASE = 'http://127.0.0.1:@@PORT@@';
const $ = s => document.querySelector(s);
let cur = 0, only = false, kw = '', live = false;   // 默认为听写服务：显示全部句子
let curP = 0, flat = [], nowIdx = -1, clickTimer = null;

/* ---------- 修改记录：存浏览器，可导出给别人合并 ---------- */
const LS = 'wb_fix_v1';
const LSC = 'wb_chk_v1';        // 已核对标记，和「改过」分开记
const undoStack = [], redoStack = [];
// localStorage 被禁用时的退路：内置预览面板、受限 iframe 读写它会抛 SecurityError，
// 原来只有读做了兜底，写没有——结果是双击改完、回车一提交就抛异常，白改。
let MEM = {}, MEMC = {};

function allEdits(){ try { return JSON.parse(localStorage.getItem(LS) || '{}'); } catch(e){ return MEM; } }
function saveEdits(a){ try { localStorage.setItem(LS, JSON.stringify(a)); } catch(e){ MEM = a; } }
function epEdits(bv){ return allEdits()[bv] || {}; }
function setEdit(bv, start, oldT, newT, record){
  const a = allEdits();
  a[bv] = a[bv] || {};
  const before = a[bv][start] ? a[bv][start].n : oldT;
  if (newT === oldT) delete a[bv][start];
  else a[bv][start] = { o: oldT, n: newT };
  saveEdits(a);
  if(record !== false && before !== newT){
    undoStack.push({ bvid: bv, start: start, from: before, to: newT, old: oldT });
    redoStack.length = 0;                     // 新操作让重做线断掉
  }
  paintCount();
}
function allChecked(){ try { return JSON.parse(localStorage.getItem(LSC) || '{}'); } catch(e){ return MEMC; } }
function toggleChecked(bv, start){
  const a = allChecked();
  a[bv] = a[bv] || {};
  if(a[bv][start]) delete a[bv][start]; else a[bv][start] = 1;
  try { localStorage.setItem(LSC, JSON.stringify(a)); } catch(e){ MEMC = a; }
  paintCount();
}
function paintCount(){
  const n = Object.values(allEdits()).reduce((s,o)=>s+Object.keys(o).length, 0);
  $('#cnt').textContent = n ? ('已改 ' + n + ' 处') : '';
  const ep = DATA[cur]; if(!ep) return;
  const c = epChecked(ep.bvid), total = flat.length || 1;
  const done = flat.filter(f => c[rowStart(f)]).length;
  $('#progbar').firstElementChild.style.width = Math.round(100 * done / total) + '%';
  $('#progtxt').textContent = '核对 ' + done + '/' + total;
}
function epChecked(bv){ return allChecked()[bv] || {}; }
function rowStart(f){
  const row = document.querySelector('.row[data-bi="'+f.bi+'"][data-si="'+f.si+'"]');
  return row ? row.dataset.start : '';
}
function esc(s){return (s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function hl(s){ if(!kw) return esc(s); const i = s.toLowerCase().indexOf(kw.toLowerCase()); if(i<0) return esc(s);
  return esc(s.slice(0,i)) + '<em>' + esc(s.slice(i,i+kw.length)) + '</em>' + esc(s.slice(i+kw.length)); }

/* ---------- 播放器 ---------- */
const au = $('#au');
function pageStart(ep, p){ let acc = 0; for(const [pg,cid,d] of (ep.pgs||[])){ if(pg===p) return acc; acc += d; } return 0; }
function cidOf(ep, p){ const hit = (ep.pgs||[]).find(x=>x[0]===p); return hit ? hit[1] : null; }
function totalDur(ep){ return (ep.pgs||[]).reduce((s,x)=>s+x[2],0); }

// 只在第一次点空时提示一句，不打断听写节奏
let hinted = false;
function hintNoPlayer(){
  if(hinted) return;
  hinted = true;
  const s = $('#pstate');
  s.textContent = '没有本地音频 · 双击文字可改字，听原声点左侧时间码';
  s.classList.remove('bad');
}

function seekTo(ep, p, t, play){
  // 没有本地播放服务时**绝不能**在这里 window.open。
  // 双击是两次单击，第一次单击就弹出新标签页、焦点离开本页，
  // 第二次落不到页面上，dblclick 永远不触发——「文字改不了」就是这么来的。
  // 而且每行左侧的时间码本身就是到 B站 这一句的外链，不需要再劫持整句点击。
  if(!live){ hintNoPlayer(); return; }
  // 落在片尾最后 1.2 秒就别停了，直接跳到下一 P 开头，否则一 seek 就播完了
  const pd = (ep.pgs.find(x => x[0] === p) || [0,0,0])[2] || 0;
  if(pd && t > pd - 1.2){
    const nxt = ep.pgs.find(x => x[0] === p + 1);
    if(nxt){ p = nxt[0]; t = 0; }
  }
  const cid = cidOf(ep, p);
  if(!cid){ window.open(ep.url, '_blank'); return; }

  const switched = (curP !== p) || !au.src || au.dataset.cid !== String(cid);
  if(switched){
    curP = p; au.dataset.cid = String(cid);
    au.src = BASE + '/a?bvid=' + ep.bvid + '&cid=' + cid;
    au.load();                              // 必须显式 load：只设 src 不会开始取数据
  }
  const go = () => {
    try { au.currentTime = Math.max(0, t - 0.25); } catch(e){}
    if(play) au.play().catch(()=>{});
    tick();
  };
  // 元数据还没到手时不能设 currentTime，等 loadedmetadata 再定位
  if(au.readyState >= 1) go();
  else au.addEventListener('loadedmetadata', go, {once:true});
}
au.addEventListener('play', ()=>{ $('#toggle').textContent = '⏸ 暂停'; });
au.addEventListener('pause', ()=>{ $('#toggle').textContent = '▶ 播放'; });
// 进度靠 tick 驱动，不只靠 timeupdate：某些浏览器在不规则 seek 后
// 的 timeupdate 会稀疏甚至停发，时钟就卡在 00:00:00 不动。
function tick(){
  const ep = DATA[cur]; if(!ep) return;
  // 循环本句：播到这一句末尾就跳回句首，方便反复听同一个地方
  if(loopOne && loopTo > loopFrom && au.currentTime > loopTo){
    try { au.currentTime = loopFrom; } catch(e){}
  }
  const g = pageStart(ep, curP) + (au.currentTime || 0);
  const d = totalDur(ep) || 1;
  $('#clock').textContent = fmt(g) + ' / ' + fmt(d);
  $('#seek').value = Math.round(1000 * g / d);
  paintNow(g);
}
au.addEventListener('timeupdate', tick);
au.addEventListener('seeked', tick);
setInterval(() => { if(!au.paused) tick(); }, 250);
au.addEventListener('loadedmetadata', ()=>{
  const ep = DATA[cur]; if(!ep) return;
  $('#clock').textContent = fmt(pageStart(ep,curP)+au.currentTime) + ' / ' + fmt(totalDur(ep));
});
$('#seek').oninput = e => {
  const ep = DATA[cur]; if(!ep || !live) return;
  const d = totalDur(ep) || 1, g = +e.target.value * d / 1000;
  let acc = 0;
  for(const [pg,cid,du] of (ep.pgs||[])){
    if(g < acc + du){ seekTo(ep, pg, g - acc, !au.paused); return; }
    acc += du;
  }
};
$('#toggle').onclick = ()=>{ if(!live){ $('#pstate').textContent='未启动播放服务'; return; }
  if(au.paused){ if(!au.src) seekTo(DATA[cur], 1, 0, true); else au.play().catch(()=>{}); } else au.pause(); };
$('#rate').onchange = e => { au.playbackRate = +e.target.value; };
$('#loop').onclick = () => toggleLoop();

function fmt(t){ t = Math.max(0, Math.round(t||0));
  return String(t/3600|0).padStart(2,'0')+':'+String(t%3600/60|0).padStart(2,'0')+':'+String(t%60).padStart(2,'0'); }

/* ---------- 渲染 ---------- */
function buildFlat(ep){
  flat = [];
  ep.blocks.forEach((b, bi) => b.l.forEach((s, si) => flat.push({g: s[3], bi, si})));
  flat.sort((a,b)=>a.g-b.g);
}
function paintNow(g){
  const ep = DATA[cur]; if(!ep) return;
  let idx = -1;
  for(let i=0;i<flat.length;i++){ if(flat[i].g <= g + 0.05) idx = i; else break; }
  if(idx === nowIdx) return;
  if(nowIdx >= 0){ const old = document.querySelector('.row.now'); if(old) old.classList.remove('now'); }
  nowIdx = idx;
  if(idx < 0) return;
  const f = flat[idx];
  const row = document.querySelector('.row[data-bi="'+f.bi+'"][data-si="'+f.si+'"]');
  if(row){ row.classList.add('now'); row.scrollIntoView({block:'nearest'}); }
}
function render(){
  const ep = DATA[cur]; if(!ep) return;
  if(au.src && au.dataset.bvid !== ep.bvid){ au.pause(); au.src=''; curP=0; nowIdx=-1; }
  au.dataset.bvid = ep.bvid;
  $('#bili').href = ep.url;
  buildFlat(ep);
  const edits = epEdits(ep.bvid);
  const chk = epChecked(ep.bvid);
  let bs = ep.blocks.filter(b => !only || b.r < 0.55);
  if(kw) bs = bs.filter(b => JSON.stringify(b).toLowerCase().indexOf(kw.toLowerCase()) >= 0);
  const shownSent = bs.reduce((s,b)=>s+b.l.length, 0);
  $('#hint').textContent = '#' + String(ep.no).padStart(2,'0') + ' ' + ep.date
    + ' · 共 ' + ep.blocks.length + ' 块 / ' + ep.blocks.reduce((s,b)=>s+b.l.length,0) + ' 句，显示 '
    + bs.length + ' 块 / ' + shownSent + ' 句 · 点句子播放 · 双击改字 · '
    + 'A/D 上下句 · R 重播 · C 标记核对 · 空格播放';
  let cursor = 0;
  $('#list').innerHTML = bs.map(b => {
    const gi = ep.blocks.indexOf(b);
    const warn = b.r < 0.55;
    const L = b.l.length ? b.l.map((x, si) => {
      const key = String(x[3]);
      const e = edits[key];
      const txt = e ? e.n : x[1];
      return '<div class="row' + (e ? ' edited' : '') + (chk[key] ? ' chk' : '') + '"'
        + ' data-bi="' + gi + '" data-si="' + si + '"'
        + ' data-p="' + x[2][0] + '" data-t="' + x[2][1] + '" data-start="' + key + '">'
        + '<span class="dot" title="标记已核对（C）"></span>'
        + '<a class="lt" href="https://www.bilibili.com/video/' + ep.bvid + '/?p=' + x[2][0]
        + '&t=' + x[2][1] + '" target="_blank" rel="noopener" title="在B站打开这一句">'
        + x[0].slice(3) + '</a>'
        + '<span class="tx" data-old="' + esc(x[1]) + '">' + (e ? esc(txt) : hl(x[1])) + '</span></div>';
    }).join('') : '<div class="empty">本地无内容</div>';
    const C = b.c ? '<div class="cloud">' + hl(b.c) + '</div>' : '<div class="empty">云端无内容</div>';
    return '<div class="blk"><div class="bhead"><a class="tm" href="https://www.bilibili.com/video/'
      + ep.bvid + '/?p=' + b.p + '&t=' + b.tt + '" target="_blank" rel="noopener" '
      + 'title="跳到原片这一块">' + String(Math.floor(b.t/60)).padStart(2,'0') + ':00</a>'
      + '<span class="tag ' + (warn?'t-warn':'t-ok') + '">' + (warn?'分歧 ':'接近 ') + b.r.toFixed(2) + '</span>'
      + '<span style="color:var(--muted)">左=逐句（可改） / 右=粗稿</span></div>'
      + '<div class="col"><div class="lab">本地 turbo（逐句）</div>' + L + '</div>'
      + '<div class="col"><div class="lab">云端 SenseVoice（5分钟块）</div>' + C + '</div></div>';
  }).join('') || '<p class="empty">没有符合条件的块。</p>';
  nowIdx = -1;
  paintCount();
}

/* 单击＝播这一句（延后 230ms）；双击＝改字；「✎ 编辑」开着时单击即改字 */
let EDMODE = false;

function beginEdit(tx, row, ep){
  if(!tx || tx.isContentEditable) return;
  // 记住正在改第几句：回车提交后要顺势跳到下一句，不用再拿鼠标点
  const here = flat.findIndex(f => f.bi == row.dataset.bi && f.si == row.dataset.si);
  if(here >= 0) nowIdx = here;
  tx.textContent = tx.textContent.trim();
  tx.contentEditable = 'true'; tx.focus();
  const r = document.createRange(); r.selectNodeContents(tx);
  const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
  const commit = ok => {
    tx.contentEditable = 'false';
    const oldT = tx.dataset.old, newT = tx.textContent.replace(/\s+/g, ' ').trim();
    if(ok && newT && newT !== oldT){
      setEdit(ep.bvid, row.dataset.start, oldT, newT);
      row.classList.add('edited');
    } else {
      tx.textContent = oldT;
      if(!epEdits(ep.bvid)[row.dataset.start]) row.classList.remove('edited');
    }
    return ok && newT && newT !== oldT;
  };
  tx.onkeydown = ev => {
    // 回车＝提交并跳到下一句（听写流的连贯动作）；Shift+回车只提交
    if(ev.key === 'Enter' && !ev.shiftKey){
      ev.preventDefault(); commit(true); gotoRel(1);
    }
    if(ev.key === 'Escape'){ ev.preventDefault(); commit(false); }
  };
  tx.onblur = () => { if(tx.isContentEditable) commit(true); };
}

$('#list').addEventListener('click', e => {
  if(e.target.classList.contains('lt')) return;                 // 时间码是外链
  const dot = e.target.closest('.dot');
  if(dot){                                                       // 圆点＝标记已核对
    const row = dot.closest('.row'), ep = DATA[cur];
    toggleChecked(ep.bvid, row.dataset.start);
    row.classList.toggle('chk');
    return;
  }
  const tx = e.target.closest('.tx'); if(!tx) return;
  if(tx.isContentEditable) return;
  const row = tx.closest('.row'); const ep = DATA[cur];
  if(EDMODE){ clearTimeout(clickTimer); beginEdit(tx, row, ep); return; }
  // 延后 230ms 再播：双击的第二下会把这颗定时器取消掉，
  // 于是「双击改字」永远优先于「单击播放」。不延后的话两者抢同一个 .tx。
  clearTimeout(clickTimer);
  clickTimer = setTimeout(() => {
    seekTo(ep, +row.dataset.p, +row.dataset.t, true);
    setLoopFrom(row);
    const i = flat.findIndex(f => f.bi == row.dataset.bi && f.si == row.dataset.si);
    if(i >= 0) nowIdx = i;
  }, 230);
});
$('#list').addEventListener('dblclick', e => {
  clearTimeout(clickTimer);                                      // 取消待执行的播放
  const tx = e.target.closest('.tx'); if(!tx || tx.isContentEditable) return;
  beginEdit(tx, tx.closest('.row'), DATA[cur]);
});

$('#ed').onclick = () => {
  EDMODE = !EDMODE;
  const b = $('#ed');
  b.textContent = EDMODE ? '✎ 编辑中' : '✎ 编辑';
  b.style.background = EDMODE ? '#1f6feb' : '';
  b.style.color = EDMODE ? '#fff' : '';
  b.style.borderColor = EDMODE ? '#1f6feb' : '';
  $('#list').classList.toggle('edmode', EDMODE);
};

/* ---------- 逐句跳转 / 循环 / 撤销 ---------- */
let loopOne = false, loopFrom = 0, loopTo = 0;

function rowOfIdx(i){
  if(i < 0 || i >= flat.length) return null;
  const f = flat[i];
  return document.querySelector('.row[data-bi="'+f.bi+'"][data-si="'+f.si+'"]');
}
function playIdx(i){
  const row = rowOfIdx(i); if(!row) return;
  nowIdx = i;
  seekTo(DATA[cur], +row.dataset.p, +row.dataset.t, true);
  setLoopFrom(row);
  document.querySelectorAll('.row.now').forEach(x => x.classList.remove('now'));
  row.classList.add('now');
  row.scrollIntoView({block:'center'});
}
function gotoRel(d){
  if(!flat.length) return;
  let i = nowIdx >= 0 ? nowIdx + d : (d > 0 ? 0 : flat.length - 1);
  i = Math.max(0, Math.min(flat.length - 1, i));
  playIdx(i);
}
function setLoopFrom(row){
  loopFrom = +row.dataset.t;
  loopTo = loopFrom + 6;                       // 兜底：下一句不存在就播 6 秒
  const i = flat.findIndex(f => f.bi == row.dataset.bi && f.si == row.dataset.si);
  const nrow = rowOfIdx(i + 1);
  if(nrow && nrow.dataset.p === row.dataset.p && +nrow.dataset.t > loopFrom)
    loopTo = +nrow.dataset.t;
}
function toggleLoop(){
  loopOne = !loopOne;
  const b = $('#loop');
  b.classList.toggle('on', loopOne);
  b.style.cssText = loopOne ? 'background:var(--accent);border-color:var(--accent);color:#fff' : '';
}
function refreshRow(bv, start){
  const ep = DATA[cur];
  if(!ep || ep.bvid !== bv) return;
  const row = Array.from(document.querySelectorAll('.row')).find(r => r.dataset.start === start);
  if(!row) return;
  const e = epEdits(bv)[start], tx = row.querySelector('.tx');
  tx.textContent = e ? e.n : tx.dataset.old;
  row.classList.toggle('edited', !!e);
}
function doUndo(){
  const op = undoStack.pop(); if(!op) return;
  setEdit(op.bvid, op.start, op.old, op.from, false);
  redoStack.push(op);
  refreshRow(op.bvid, op.start);
}
function doRedo(){
  const op = redoStack.pop(); if(!op) return;
  setEdit(op.bvid, op.start, op.old, op.to, false);
  undoStack.push(op);
  refreshRow(op.bvid, op.start);
}

/* ---------- 导出 / 导入 ---------- */
$('#exp').onclick = () => {
  const a = allEdits(); const items = []; const pairs = {};
  DATA.forEach(ep => {
    const o = a[ep.bvid]; if(!o) return;
    Object.entries(o).forEach(([start, v]) => {
      const t = +start;
      const p = pageStartNote(ep, t);
      items.push({no: ep.no, date: ep.date, bvid: ep.bvid, start: t, p: p[0], t_in_page: p[1],
                  old: v.o, new: v.n});
      pairs[v.o + ' → ' + v.n] = (pairs[v.o + ' → ' + v.n] || 0) + 1;
    });
  });
  if(!items.length){ alert('还没有任何修改。'); return; }
  const payload = {version: 1, exported: new Date().toISOString(), count: items.length, items: items};
  const json = JSON.stringify(payload, null, 1);
  const name = '纠错_' + new Date().toISOString().slice(0,10) + '.json';
  try {
    const blob = new Blob([json], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const a2 = document.createElement('a');
    a2.href = url; a2.download = name;
    a2.click(); URL.revokeObjectURL(url);
  } catch(e){}
  // 内置预览面板/受限 iframe 会静默吃掉 <a download>，所以再摆一个可复制的框兜底，
  // 不然改了几十处却导不出来。下载成功的话关掉它就行。
  dumpBox(json, name, items.length);
};
function dumpBox(json, name, n){
  document.getElementById('dumpwrap')?.remove();
  const w = document.createElement('div');
  w.id = 'dumpwrap';
  w.style.cssText = 'position:fixed;inset:0;z-index:99;background:rgba(0,0,0,.45);'
    + 'display:flex;align-items:center;justify-content:center;padding:24px';
  w.innerHTML = '<div style="background:#fff;border-radius:10px;max-width:760px;width:100%;'
    + 'padding:16px 18px;box-shadow:0 12px 40px rgba(0,0,0,.3)">'
    + '<div style="font-weight:600;margin-bottom:6px">导出 ' + n + ' 处修改 · ' + name + '</div>'
    + '<div style="font-size:12.5px;color:#666;margin-bottom:10px">'
    + '已尝试下载。若没有出现文件，点下面的框全选复制，存成 .json 交给复核脚本即可。</div>'
    + '<textarea readonly style="width:100%;height:220px;font:12px/1.5 ui-monospace,Consolas,monospace;'
    + 'border:1px solid #ddd;border-radius:6px;padding:8px"></textarea>'
    + '<div style="text-align:right;margin-top:10px">'
    + '<button class="fb" style="margin-right:8px">关闭</button></div></div>';
  document.body.appendChild(w);
  const ta = w.querySelector('textarea');
  ta.value = json;
  w.querySelector('button').onclick = () => w.remove();
  w.addEventListener('click', e => { if(e.target === w) w.remove(); });
  ta.focus(); ta.select();
}
function pageStartNote(ep, t){
  let acc = 0;
  for(const [pg,cid,d] of (ep.pgs||[])){ if(t < acc + d) return [pg, Math.max(0, Math.round(t-acc))]; acc += d; }
  const last = (ep.pgs||[[1,0,0]]).slice(-1)[0];
  return [last[0], Math.max(0, Math.round(last[2]-1))];
}
$('#imp').onchange = ev => {
  const f = ev.target.files[0]; if(!f) return;
  const rd = new FileReader();
  rd.onload = () => {
    try {
      const d = JSON.parse(rd.result);
      const a = allEdits(); let n = 0;
      (d.items || []).forEach(it => {
        a[it.bvid] = a[it.bvid] || {};
        a[it.bvid][String(it.start)] = {o: it.old, n: it.new}; n++;
      });
      localStorage.setItem(LS, JSON.stringify(a));
      render(); alert('已合并 ' + n + ' 处修改。');
    } catch(e){ alert('文件读不了：' + e.message); }
  };
  rd.readAsText(f, 'utf-8'); ev.target.value = '';
};

/* ---------- 控件 ---------- */
const sel = $('#ep');
sel.innerHTML = DATA.map((d,i)=>'<option value="'+i+'">#'+String(d.no).padStart(2,'0')+' · '+d.date+'</option>').join('');
sel.onchange = e => { cur = +e.target.value; render(); };
$('#q').oninput = e => { kw = e.target.value.trim(); render(); };
$('#only').onclick = e => { only = !only; e.target.classList.toggle('on', only); render(); };
document.addEventListener('keydown', e => {
  if(e.target.isContentEditable) return;
  // 在输入框/下拉里按键是在打字，不能抢来当快捷键
  if(['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName)) return;
  const mod = e.ctrlKey || e.metaKey;
  if(mod && (e.key === 'z' || e.key === 'Z')){ e.preventDefault(); e.shiftKey ? doRedo() : doUndo(); return; }
  if(mod && (e.key === 'y' || e.key === 'Y')){ e.preventDefault(); doRedo(); return; }
  switch(e.code){
    case 'Space': e.preventDefault(); $('#toggle').click(); break;
    case 'KeyA': e.preventDefault(); gotoRel(-1); break;          // 上一句
    case 'KeyD': e.preventDefault(); gotoRel(1); break;            // 下一句
    case 'KeyR': e.preventDefault(); if(nowIdx >= 0) playIdx(nowIdx); break;
    case 'KeyL': e.preventDefault(); toggleLoop(); break;
    case 'KeyC': {
      e.preventDefault();
      const row = rowOfIdx(nowIdx);
      if(row){ toggleChecked(DATA[cur].bvid, row.dataset.start); row.classList.toggle('chk'); }
      break;
    }
  }
});
au.addEventListener('error', () => {
  $('#pstate').textContent = '音频加载失败（换一句或重开播放服务）';
  $('#pstate').classList.add('bad');
});

/* 探测本地播放服务 */
fetch(BASE + '/ping', {cache:'no-store'}).then(r => r.json()).then(() => {
  live = true; $('#pstate').textContent = '本地音频就绪'; $('#pstate').classList.remove('bad');
}).catch(() => {
  live = false; $('#pstate').textContent = '未启动播放服务（双击 启动本地播放器.bat）';
  $('#pstate').classList.add('bad');
});

render();
paintCount();
</script></body></html>
"""

if __name__ == "__main__":
    main()
