# -*- coding: utf-8 -*-
"""生成「转写 × 原片」对照页：左边逐句转写，右边 B站播放器，点句子跳原片那一刻。

为什么要单独一层 pages.json：
  转写 JSON 里的 start 是「所有分P拼起来的绝对秒」，
  而 B站播放器的 t 是「当前这一 P 内的秒」。多 P 的期不换算就全错位。

播放器定位靠 iframe 的 t 参数（已实测有效：t=3000 起播在 0:50:08）。
副作用是每次点击都会重载播放器，约 1–3 秒黑屏，所以有遮罩提示。

用法：
    python make_watch.py                 # 有转写的期全部重生成
    python make_watch.py --eps 1-3
"""
import argparse
import html
import json
from pathlib import Path

import cloud_split
import weblib

ROOT = Path(__file__).resolve().parent
TRANS = ROOT / "transcripts"
WATCH = ROOT / "watch"
EPS = json.loads((ROOT / "episodes.json").read_text(encoding="utf-8"))
PAGES = json.loads((ROOT / "pages.json").read_text(encoding="utf-8"))

CSS = """
  * { box-sizing:border-box; }
  html,body { height:100%; }
  body { margin:0; background:var(--paper); color:var(--ink);
         font-family:"PingFang SC","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif;
         -webkit-font-smoothing:antialiased; overflow:hidden; }

  .top { height:54px; display:flex; align-items:center; gap:14px; padding:0 20px;
         background:var(--surface); border-bottom:1px solid var(--line); }
  .top .brand { font-size:14px; font-weight:600; letter-spacing:-.2px; white-space:nowrap; }
  .top .meta { font-size:12px; color:var(--muted); white-space:nowrap;
               font-variant-numeric:tabular-nums; }
  .top .meta b { color:var(--ink-2); font-weight:600; }
  /* 粗稿标记：淡描边而不是实心底。它是个需要被看到、但不该抢标题的信息 */
  .ctag { display:inline-block; font-size:11px; color:var(--ink-3); border:1px solid var(--line);
          border-radius:5px; padding:1px 6px; vertical-align:1px; }
  .top .grow { flex:1; }
  .top .back, .top .out { font-size:12.5px; text-decoration:none; white-space:nowrap;
        padding:6px 12px; border-radius:8px; border:1px solid var(--line); color:var(--ink-2); }
  .top .back:hover, .top .out:hover { background:#faf8f4; }
  .top .out { border-color:var(--ink); background:var(--ink); color:var(--surface); }
  .top .out:hover { background:var(--ink-2); }

  main { display:grid; grid-template-columns:minmax(0,1fr) min(52vw,760px);
         grid-template-rows:minmax(0,1fr);
         /* 45px 是共用顶栏 web/base.css 里 [data-page="watch"] 定死的高度 */
         height:calc(100vh - 54px - 45px); }

  /* 左：转写 */
  .left { display:flex; flex-direction:column; min-width:0; border-right:1px solid var(--line); }
  .bar { display:flex; align-items:center; gap:10px; padding:12px 18px 10px;
         border-bottom:1px solid var(--surface-3); background:var(--surface); }
  .bar input { flex:1; height:34px; border:1px solid var(--line); border-radius:9px; padding:0 12px;
               font-size:13.5px; font-family:inherit; background:var(--surface-2); color:var(--ink); outline:0; }
  .bar input:focus { border-color:var(--faint); background:var(--surface); }
  .bar .cnt { font-size:12px; color:var(--muted); white-space:nowrap;
              font-variant-numeric:tabular-nums; min-width:88px; text-align:right; }
  .bar .cnt i { font-style:normal; color:var(--faint); margin-left:5px; }
  /* 改完字的横幅：只在这一页改过东西之后才出现 */
  .rebuild { display:flex; align-items:center; gap:10px; margin:0 0 8px;
             background:var(--warn-bg); border:1px solid var(--warn-line); border-radius:9px;
             padding:8px 12px; font-size:12.5px; color:var(--ink-3); }
  .rebuild[hidden] { display:none; }
  .rebuild b { color:var(--ink); }
  .rebuild button { margin-left:auto; min-height:28px; padding:0 12px; font-size:12px;
                    font-family:inherit; cursor:pointer; background:var(--surface);
                    border:1px solid var(--warn-line); border-radius:7px; color:var(--ink-2); }
  .rebuild button:hover { background:var(--surface-3); }
  .rebuild button:disabled { color:var(--muted-2); cursor:default; }

  .list { flex:1; overflow:auto;
          padding:8px max(12px, calc((100% - 760px) / 2)) 40vh; }
  .seg { display:grid; grid-template-columns:74px minmax(0,1fr); gap:12px; align-items:start;
         padding:8px 10px 8px 8px; border-radius:9px; cursor:pointer;
         border-left:3px solid transparent; }
  .seg:hover { background:var(--surface-2); }
  .seg.on { background:var(--link-bg); border-left-color:var(--link); }
  .seg .tm { font-size:11.5px; color:var(--muted-2); font-variant-numeric:tabular-nums;
             padding-top:3px; letter-spacing:.2px; }
  .seg.on .tm { color:var(--link); font-weight:600; }
  .seg .tx { font-size:14.5px; line-height:1.72; color:var(--ink-2); word-break:break-word; }
  .seg.on .tx { color:var(--ink); }
  .seg mark { background:var(--mark-bg); color:var(--ink); border-radius:3px; padding:0 1px; }
  /* 双击改句 */
  .seg .tx { cursor:text; }
  .seg.edit .tx { outline:none; background:var(--surface); border-radius:5px;
                  box-shadow:0 0 0 2px var(--link-line); padding:1px 6px; margin:-1px -6px; }
  /* 改过的句子在末尾挂个小标，不挤时间码那一列 */
  .seg.dirty .tx::after { content:"已改"; font-size:10px; color:var(--ok); margin-left:7px;
                          background:var(--ok-bg); border-radius:4px; padding:1px 5px; vertical-align:1px; }
  #toast { position:fixed; left:50%; bottom:70px; transform:translate(-50%,10px); opacity:0;
           background:var(--ink); color:var(--surface); font-size:13px; padding:9px 16px;
           border-radius:9px; max-width:76vw; pointer-events:none; z-index:60;
           transition:opacity .16s, transform .16s; }
  #toast.on { opacity:1; transform:translate(-50%,0); }
  #toast.bad { background:var(--danger); }
  /* 分 P 分隔：细线 + P 号，替代原来每句都挂的 P 标签 */
  .pdiv { display:flex; align-items:center; gap:10px; margin:16px 0 6px;
          font-size:11.5px; color:var(--muted); font-variant-numeric:tabular-nums; }
  .pdiv::after { content:""; flex:1; height:1px; background:var(--line); }
  .empty { color:var(--muted-2); font-size:13px; padding:24px 10px; }

  /* 右：播放器 */
  .right { background:#0f0f10; display:flex; flex-direction:column; min-width:0; }
  .pbox { position:relative; flex:1; min-height:0; display:flex; }
  .pbox iframe { flex:1; width:100%; height:100%; border:0; display:block; background:#000; }
  .pbox iframe.hide { display:none; }
  .pbox video { flex:1; width:100%; height:100%; object-fit:contain; background:#000; display:block; }
  .pbox video.hide { display:none; }
  .idle { flex:1; display:flex; flex-direction:column; gap:9px;
          align-items:center; justify-content:center; background:#111113; text-align:center; padding:24px; }
  .idle.off { display:none; }
  .idle .go { font-family:inherit; font-size:14px; color:#e8e6e1; cursor:pointer;
              background:#2a2a2e; border:1px solid #3d3d44; border-radius:9px;
              padding:10px 20px; transition:background .12s, border-color .12s; }
  .idle .go:hover { background:#35353b; border-color:#55555e; }
  .idle .t2 { font-size:12.5px; color:#6f6d68; line-height:1.9; }
  .idle .t2:empty { display:none; }
  .veil { position:absolute; inset:0; display:flex; align-items:center; justify-content:center;
          background:rgba(10,10,11,.82); color:#e8e6e1; font-size:13px; letter-spacing:.3px;
          opacity:0; pointer-events:none; transition:opacity .18s; }
  .veil.on { opacity:1; }
  .veil span { padding:8px 16px; border:1px solid rgba(255,255,255,.16); border-radius:999px; }
  .tip { position:absolute; left:12px; right:12px; top:12px; z-index:3; pointer-events:none;
         background:rgba(24,24,27,.94); border:1px solid rgba(255,255,255,.14); border-radius:10px;
         color:#e4e1da; font-size:12px; line-height:1.7; padding:9px 12px;
         opacity:0; transform:translateY(-6px); transition:opacity .25s, transform .25s; }
  .tip.on { opacity:1; transform:none; }
  .tip b { color:var(--surface); font-weight:600; }
  .fixhint { position:absolute; right:12px; bottom:12px; z-index:4; display:none;
             font-size:12px; color:#ffe4b5; background:rgba(30,28,26,.90);
             border:1px solid #6b5840; border-radius:8px; padding:7px 13px;
             cursor:pointer; font-family:inherit; }
  .fixhint.on { display:block; }
  .fixhint:hover { background:rgba(66,56,42,.96); border-color:#9a8058; }
  .foot { padding:9px 14px; border-top:1px solid #232326; display:flex; align-items:baseline;
          gap:10px; background:#141416; }
  .foot .now { font-size:12px; color:#d9d6cf; font-variant-numeric:tabular-nums; }
  .foot .now b { color:var(--surface); font-weight:600; }
  /* 底部条上的徽标和倍速都是可点控件，原来只有 22px 高，手指在手机上一按就偏。
     给个最小高度而不是加 padding——字体大小不变，行内对齐不会被撑歪。 */
  .foot .badge { font-size:11px; color:#8f8d87; border:1px solid var(--ink-2); border-radius:999px;
                 padding:2px 9px; min-height:26px; white-space:nowrap; background:none; font-family:inherit;
                 cursor:pointer; transition:border-color .15s, color .15s; }
  .foot .badge:hover { color:#e8e6e1; border-color:#4a4a52; }
  .foot .badge.ok { color:#9ad3a0; border-color:#2f4a33; }
  .foot .badge.warn { color:#d9b06a; border-color:#4a3f2c; }
  .foot .spd { background:#232326; color:#e8e6e1; border:1px solid var(--ink-2); border-radius:7px;
               font-size:11.5px; padding:3px 6px; min-height:26px; font-family:inherit; }
  .foot .spd.hide { display:none; }
  .foot .grow { flex:1; }
  .foot button { background:#232326; color:#e8e6e1; border:1px solid var(--ink-2); border-radius:7px;
                 font-size:11.5px; padding:4px 9px; cursor:pointer; font-family:inherit; }
  .foot button:hover { background:#2e2e34; }

  @media (max-width:920px) {
    body { overflow:auto; }
    main { grid-template-columns:1fr; height:auto; }
    .left { border-right:0; order:2; }
    .list { overflow:visible; padding-bottom:60px; max-height:none; }
    .right { order:1; height:min(72vh,620px); }
    .left .list { max-height:none; }
    /* 空状态里那句「双击目录里的「启动本地播放器.bat」再刷新」是半角文件名，
       在 375 宽下不断行，会把整页撑出 29px 的横向滚动。 */
    .idle { padding:18px; min-width:0; }
    .idle .t2 { word-break:break-word; }
  }
"""

JS = r"""
const BV = "@@BV@@";
const DATE = "@@DATE@@";
const SEGS = @@SEGS@@;
const PAGES = @@PAGES@@;

const listEl = document.getElementById('list');
const qEl = document.getElementById('q');
const cntEl = document.getElementById('cnt');
const fv = document.getElementById('fv');
const lv = document.getElementById('lv');
const veil = document.getElementById('veil');
const idle = document.getElementById('idle');
const idle2 = document.getElementById('idle2');
const nowEl = document.getElementById('now');
const modeEl = document.getElementById('mode');
const spdEl = document.getElementById('spd');
let cur = -1, lastT = -1, parsed = [];
let fvLoaded = false;                     // iframe 这次 src 有没有真的载进来
// 载进来就说明嵌入没被拦，右下角那条「切本地播放器」不该出现
fv.addEventListener('load', () => {
  if (!fv.dataset.url) return;            // 初始的 about:blank 不算
  fvLoaded = true;
  document.getElementById('fixhint').classList.remove('on');
});

const LOCAL = 'http://127.0.0.1:8752';   // serve_player.py
// 画质：默认 720P；地址后加 ?qn=32 可降到 360P 省流量
const QN = new URLSearchParams(location.search).get('qn') || '64';
let MODE = 'bili';                        // local | bili
// 播放说明只在你点「？」时出现，不自动弹。文案放这里，两套播放器各一份。
const BILI_TIP = '看不到「倍速」？B站播放器会按窗口宽度藏按钮——把浏览器窗口拉宽或按 F11 全屏。';
const LOCAL_TIP = '本地播放器：点转写是<b>瞬时跳转</b>，拖进度条也一样。<br>速度锁在 <b>1.0×</b>，右下角可切换。';
let curCid = null;                        // 本地模式下当前加载的 P

const pad = n => String(n).padStart(2,'0');
const hhmmss = s => { s = Math.max(0, Math.floor(s)); return pad(Math.floor(s/3600))+':'+pad(Math.floor(s%3600/60))+':'+pad(s%60); };
const mmss = s => { s = Math.max(0, Math.floor(s)); return Math.floor(s/60)+':'+pad(s%60); };
const LONG = @@LONG@@;      // 全片超过 1 小时就用 H:MM:SS
const ts = s => LONG ? hhmmss(s) : mmss(s);
const esc = s => s.replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

// 累计时长 → 落在第几 P、P 内第几秒、这个 P 的 cid
function locate(t) {
  let acc = 0;
  for (const p of PAGES) {
    if (t < acc + p.d) return { page: p.p, cid: p.c, local: Math.max(0, t - acc), start: acc };
    acc += p.d;
  }
  const last = PAGES[PAGES.length - 1];
  return { page: last.p, cid: last.c, local: Math.max(0, last.d - 1), start: acc - last.d };
}

function playerUrl(t) {
  const { page, local } = locate(t);
  return 'https://player.bilibili.com/player.html?bvid=' + BV + '&p=' + page
       + '&t=' + Math.floor(local) + '&autoplay=1&danmaku=0&high_quality=1';
}

function originalUrl(t) {
  const { page, local } = locate(t);
  return 'https://www.bilibili.com/video/' + BV + '/?p=' + page + '&t=' + Math.floor(local);
}

function mark(text, tok) {
  let out = esc(text);
  if (!tok) return out;
  const re = new RegExp(tok.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
  return out.replace(re, m => '\u0001' + m + '\u0002')
            .replace(/\u0001/g, '<mark>').replace(/\u0002/g, '</mark>');
}

function render() {
  listEl.innerHTML = '';
  const frag = document.createDocumentFragment();
  let cur = 0;
  SEGS.forEach((s, i) => {
    const loc = locate(s.s);
    // 分 P 号原来是每句都挂一个，两小时下来「P2」重复一千多次。
    // 改成换 P 时插一条分隔，位置本身就把范围讲清楚了。
    if (PAGES.length > 1 && loc.page !== cur) {
      cur = loc.page;
      const h = document.createElement('div');
      h.className = 'pdiv';
      h.dataset.p = cur;
      h.dataset.i = i;
      h.innerHTML = '<span>P' + cur + '</span>';
      frag.appendChild(h);
    }
    const d = document.createElement('div');
    d.className = 'seg';
    d.dataset.i = i;
    d.dataset.p = loc.page;
    d.innerHTML = '<div class="tm">' + ts(s.s) + '</div>'
                + '<div class="tx">' + esc(s.t) + '</div>';
    frag.appendChild(d);
  });
  listEl.appendChild(frag);
}

function filter(raw) {
  const q = raw.trim();
  const tok = q.toLowerCase();
  let n = 0;
  document.querySelectorAll('.seg').forEach(d => {
    const s = SEGS[+d.dataset.i];
    const hit = !tok || s.t.toLowerCase().includes(tok);
    d.style.display = hit ? '' : 'none';
    if (hit) {
      n++;
      d.querySelector('.tx').innerHTML = mark(s.t, tok);
    }
  });
  // 不搜索时顺手把「双击能改」讲一次——不然没人会想到去双击一段转写。
  // 粗稿反过来：它不能改，所以这里一个字都不提，否则等于骗人去双击。
  const editable = SEGS.length > 0 && SEGS[0].i >= 0;
  cntEl.innerHTML = tok ? (n + ' / ' + SEGS.length + ' 句')
                        : (SEGS.length + ' 句' + (editable ? ' <i>双击可改</i>' : ''));
  syncDividers();
}

/* 筛选后第一个可见句落在哪个 P，就在它前面留那条分隔；其余隐藏 */
function syncDividers() {
  const heads = [...document.querySelectorAll('.pdiv')];
  if (!heads.length) return;
  heads.forEach(h => h.style.display = 'none');
  let last = -1;
  document.querySelectorAll('.seg').forEach(d => {
    if (d.style.display === 'none') return;
    const p = +d.dataset.p;
    if (p !== last) {
      last = p;
      const h = heads.find(x => +x.dataset.p === p);
      if (h) {
        h.style.display = '';
        listEl.insertBefore(h, d);
      }
    }
  });
}

function play(t, idx, instant) {
  const { page, local } = locate(t);
  idle.classList.add('off');
  if (MODE === 'local') playLocal(t); else playBili(t);
  nowEl.innerHTML = '<b>P' + page + ' · ' + hhmmss(local) + '</b>' + (PAGES.length > 1 ? '（全片 ' + hhmmss(t) + '）' : '');
  document.getElementById('out').href = originalUrl(t);
  lastT = t;
  try { history.replaceState(null, '', '?t=' + Math.floor(t)); } catch (e) {}
  select(idx, instant);
}

// —— 本地播放器：mp4 直链 + 原生 <video>，同 P 内跳转是瞬时 seek，不重载 ——
function playLocal(t) {
  const loc = locate(t);
  lv.classList.remove('hide');
  fv.classList.add('hide');
  idle.classList.add('off');
  const want = parseFloat(spdEl.value) || 1;
  if (curCid !== loc.cid) {
    curCid = loc.cid;
    veil.classList.add('on');
    lv.src = LOCAL + '/v?bvid=' + BV + '&cid=' + loc.cid + '&qn=' + QN;
    lv.addEventListener('loadedmetadata', () => {
      lv.currentTime = loc.local;
      lv.playbackRate = want;
      lv.play().catch(() => {});
      veil.classList.remove('on');
    }, { once: true });
  } else {
    try { lv.currentTime = loc.local; } catch (e) {}
    lv.playbackRate = want;
    lv.play().catch(() => {});
  }
}

// —— B站嵌入播放器：跨域黑盒，每次定位都要重载 src ——
function playBili(t) {
  const url = playerUrl(t);
  fv.classList.remove('hide');
  lv.classList.add('hide');
  idle.classList.add('off');
  if (url !== fv.dataset.url) {
    veil.classList.add('on');
    fv.src = url;
    fv.dataset.url = url;
    clearTimeout(play._t);
    play._t = setTimeout(() => veil.classList.remove('on'), 900);
    // 浏览器拦掉嵌入时 iframe 不会触发 load。等 5 秒还没有动静，
    // 才把「切本地播放器」那条按钮亮出来——没坏就不打扰。
    fvLoaded = false;
    clearTimeout(play._f);
    play._f = setTimeout(() => {
      if (!fvLoaded && MODE === 'bili') document.getElementById('fixhint').classList.add('on');
    }, 5000);
  }
}

function select(idx, instant, noScroll) {
  document.querySelectorAll('.seg.on').forEach(d => d.classList.remove('on'));
  const el = listEl.querySelector('.seg[data-i="' + idx + '"]');
  if (el) {
    el.classList.add('on');
    if (!noScroll) el.scrollIntoView({ block: 'center', behavior: instant ? 'auto' : 'smooth' });
  }
  cur = idx;
}

// 播放到哪就高亮哪一句（不抢滚动，免得看转写时被拽走）
lv.addEventListener('timeupdate', () => {
  if (MODE !== 'local' || curCid === null) return;
  const p = PAGES.find(x => x.c === curCid);
  if (!p) return;
  const abs = curBase() + lv.currentTime;
  let lo = 0, hi = SEGS.length - 1, best = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (SEGS[mid].s <= abs + 0.4) { best = mid; lo = mid + 1; } else { hi = mid - 1; }
  }
  if (best !== cur) select(best, true, true);
  nowEl.innerHTML = '<b>P' + p.p + ' · ' + hhmmss(lv.currentTime) + '</b>' + (PAGES.length > 1 ? '（全片 ' + hhmmss(curBase() + lv.currentTime) + '）' : '');
});

function curBase() {
  let acc = 0;
  for (const p of PAGES) {
    if (p.c === curCid) return acc;
    acc += p.d;
  }
  return 0;
}

// 倍速只对本地播放器有效；每 800ms 纠一次，防止外部插件偷偷改
spdEl.addEventListener('change', () => {
  if (MODE === 'local') { try { lv.playbackRate = parseFloat(spdEl.value) || 1; } catch (e) {} }
});
setInterval(() => {
  if (MODE === 'local' && lv && !lv.paused) {
    const want = parseFloat(spdEl.value) || 1;
    if (Math.abs(lv.playbackRate - want) > 0.01) lv.playbackRate = want;
  }
}, 800);

// 两套播放器由你选：点底部徽标即可切换，选择会记住
let SRV_OK = false;

function applyMode(m) {
  MODE = m;
  document.getElementById('tip').classList.remove('on');   // 切换时收掉旧提示
  if (m === 'local') {
    modeEl.textContent = '本地播放器';
    modeEl.className = 'badge ok';
    modeEl.title = '正在用本地播放器，点一下换回 B站播放器';
    document.getElementById('fixhint').classList.remove('on');
    fv.classList.add('hide');
    spdEl.classList.remove('hide');
    // 还没点过任何一句时 video 没有 src，只显示一片黑框还不如保留引导文案
    if (lv.getAttribute('src')) { lv.classList.remove('hide'); idle.classList.add('off'); }
    else { lv.classList.add('hide'); idle.classList.remove('off'); }
    document.getElementById('tip').innerHTML = LOCAL_TIP;
  } else {
    modeEl.textContent = 'B站播放器';
    modeEl.className = 'badge warn';
    modeEl.title = SRV_OK ? '正在用 B站播放器，点一下换成本地播放器'
                          : '本地服务未启动；双击「启动本地播放器.bat」后可切换';
    // 从本地切回来时，提示条里还留着本地播放器那段话——按当前模式重写一次
    document.getElementById('tip').innerHTML = BILI_TIP;
    fv.classList.remove('hide');
    lv.classList.add('hide');
    spdEl.classList.add('hide');
    // 不在这里无条件亮出来：只有 5 秒内 iframe 没载成功才提示（见 playBili）
    document.getElementById('fixhint').classList.remove('on');
    try { lv.pause(); } catch (e) {}
  }
}

document.getElementById('fixhint').onclick = () => modeEl.click();

modeEl.onclick = () => {
  if (MODE === 'local') {
    applyMode('bili');
    try { localStorage.setItem('watch_mode', 'bili'); } catch (e) {}
  } else if (SRV_OK) {
    applyMode('local');
    try { localStorage.setItem('watch_mode', 'local'); } catch (e) {}
  } else {
    alert('本地播放器服务没启动。\n\n双击目录里的「启动本地播放器.bat」，窗口留着别关，再刷新本页。');
    return;
  }
  if (cur >= 0) play(SEGS[cur].s, cur, true);   // 切换后停在原处
};

// 服务在不在都先问一句；在也不强占，尊重上次的选择
(async function detect() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 1500);
    const r = await fetch(LOCAL + '/ping', { signal: ctl.signal, cache: 'no-store' });
    clearTimeout(timer);
    const j = await r.json();
    if (j && j.ok) SRV_OK = true;
  } catch (e) {}

  let pref = 'auto';
  try { pref = localStorage.getItem('watch_mode') || 'auto'; } catch (e) {}

  if (SRV_OK && pref !== 'bili') applyMode('local');
  else applyMode('bili');

  // 空状态只留一个能点的东西。原来这里是三行说明——「点左边任意一句」
  // 「点右边缩写就跳」「底部徽标可在两套播放器间切换」，全是用户看一秒就懂的话，
  // 而且中间那句还是错的（右边是播放器，没有「缩写」）。
  if (SRV_OK) idle2.innerHTML = '';
  else idle2.innerHTML = '想用更稳的播放器，双击目录里的「启动本地播放器.bat」再刷新';
  if (!SRV_OK) {
    document.getElementById('fixhint').textContent =
      '右侧显示「已阻止此内容」？先双击「启动本地播放器.bat」，再点这里';
  }

  document.getElementById('go').onclick = () => { if (SEGS.length) play(SEGS[0].s, 0); };
})();

/* 单击跳过去听这一句。双击是「改这句」，所以跳转得等一小会儿，
   看有没有第二下——不然双击一次会先跳两次。 */
let clickTimer = 0;
listEl.addEventListener('click', e => {
  const d = e.target.closest('.seg');
  if (!d || editing) return;
  const i = +d.dataset.i;
  clearTimeout(clickTimer);
  clickTimer = setTimeout(() => play(SEGS[i].s, i), 200);
});

/* ── 双击改一句 ──────────────────────────────────────────────────
   识别错字不值得为此重跑几小时的转写。双击句子就地改，回车或点别处
   存下来，Esc 放弃，直接写回 transcripts/<date>_<bvid>.json。
   改过的句在时间码后面标一个小小的「改」。
   要写成文件，页面必须是从 serve_site.py（8800）打开的；直接双击
   html 用 file:// 打开时没有后端，会提示存不上并退回原文。          */
let editing = null;

function repaint(tx, i) {
  const tok = qEl.value.trim().toLowerCase();
  tx.innerHTML = tok ? mark(SEGS[i].t, tok) : esc(SEGS[i].t);
}

listEl.addEventListener('dblclick', e => {
  const tx = e.target.closest('.tx');
  if (!tx || editing) return;
  e.preventDefault();
  clearTimeout(clickTimer);   // 别让这一下顺手把播放跳了
  beginEdit(tx);
});

function beginEdit(tx) {
  const seg = tx.closest('.seg');
  const i = +seg.dataset.i;
  /* 粗稿的每句是从整块文本切出来的，文件里没有对应的行位置，
     SEGS[i].i 是 -1。放它进编辑态，回车就会把整块 300 秒的正文覆盖掉。 */
  if (SEGS[i].i < 0) {
    toast('云端粗稿不能逐句改——它没有对应的文件行。改规则后重跑才会更新。');
    return;
  }
  const before = SEGS[i].t;
  editing = { seg: seg, i: i, before: before };

  // 高亮的 <mark> 必须清掉：contenteditable 里改一个字，标签会被啃断
  tx.textContent = before;
  tx.setAttribute('contenteditable', 'plaintext-only');
  if (tx.contentEditable !== 'plaintext-only') tx.setAttribute('contenteditable', 'true');
  seg.classList.add('edit');
  tx.focus();
  const r = document.createRange();
  r.selectNodeContents(tx);
  r.collapse(false);
  const sel = getSelection();
  sel.removeAllRanges();
  sel.addRange(r);

  tx.addEventListener('keydown', onEditKey);
  tx.addEventListener('blur', onEditBlur);
}

function onEditKey(e) {
  if (e.key === 'Escape') { e.preventDefault(); finishEdit(false); }
  else if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); finishEdit(true); }
}

function onEditBlur() { finishEdit(true); }

function finishEdit(save) {
  if (!editing) return;
  const seg = editing.seg, i = editing.i, before = editing.before;
  editing = null;
  const tx = seg.querySelector('.tx');
  tx.removeEventListener('keydown', onEditKey);
  tx.removeEventListener('blur', onEditBlur);
  tx.removeAttribute('contenteditable');
  seg.classList.remove('edit');

  const val = tx.textContent.replace(/\s+/g, ' ').trim();
  if (!save || !val || val === before) {
    SEGS[i].t = before;
    repaint(tx, i);
    return;
  }
  SEGS[i].t = val;
  repaint(tx, i);
  seg.classList.add('dirty');
  pushSeg(i, val, before, seg, tx);
}

async function pushSeg(i, text, before, seg, tx) {
  const s0 = SEGS[i];   // i 是页面上第几句；s0.i / s0.n 才是文件里的位置和条数
  try {
    const res = await fetch('/api/seg', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ date: DATE, bvid: BV, i: s0.i, n: s0.n, t: text })
    });
    const j = await res.json();
    if (!j.ok) throw new Error(j.err || ('HTTP ' + res.status));
    // 这句原本是几段碎片拼起来的，服务端已经把它们合成一条并从文件里删掉，
    // 后面所有句子的文件序号都要往前挪，否则下一句会改错地方。
    if (j.removed) {
      const base = s0.i;
      SEGS.forEach(o => { if (o.i > base) o.i -= j.removed; });
      s0.n = 1;
    }
    toast(j.changed ? '已存回转写文件' : '没有改动');
    if (j.changed) bumpDirty();
  } catch (err) {
    // 存不上就退回原文——不能让页面显示改好了、文件里还是错的
    SEGS[i].t = before;
    repaint(tx, i);
    seg.classList.remove('dirty');
    toast('没存上：' + err.message + '（要从「启动页面服务」打开的页面里改）', true);
  }
}

let toastTimer = 0;
function toast(msg, bad) {
  let el = document.getElementById('toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.className = bad ? 'bad on' : 'on';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = bad ? 'bad' : ''; }, 2400);
}

/* 改完字的提示条：改一句就亮出来，攒够几处一起重建，别每改一个字跑一次 sync_all */
let dirtyN = 0;
function bumpDirty() {
  dirtyN++;
  const rb = document.getElementById('rb');
  const n = document.getElementById('rbn');
  if (rb && n) { n.textContent = dirtyN; rb.hidden = false; }
}
const rbgo = document.getElementById('rbgo');
if (rbgo) rbgo.onclick = async () => {
  rbgo.disabled = true;
  rbgo.textContent = '重建中…';
  try {
    const r = await fetch('/api/rebuild', { method: 'POST' });
    const j = await r.json();
    if (!j.ok) throw new Error(j.err || ('HTTP ' + r.status));
    dirtyN = 0;
    document.getElementById('rb').hidden = true;
    toast('检索和 Word 都重建好了');
  } catch (err) {
    toast('重建失败：' + err.message, true);
  } finally {
    rbgo.disabled = false;
    rbgo.textContent = '重建';
  }
};

document.getElementById('replay').onclick = () => {
  if (cur < 0) return;
  if (MODE === 'local') {
    try {
      lv.currentTime = locate(SEGS[cur].s).local;
      lv.playbackRate = parseFloat(spdEl.value) || 1;
      lv.play().catch(() => {});
    } catch (e) {}
    return;
  }
  fv.dataset.url = '';
  play(SEGS[cur].s, cur);
};

// 播放说明：只有点「？」才出，再点一次收掉。
// 原来第一次点句子会自己弹出来盖在播放器顶上 9 秒——没人点它就没人想看。
document.getElementById('why').onclick = () => {
  document.getElementById('tip').classList.toggle('on');
};

document.getElementById('next').onclick = () => step(1);
document.getElementById('prev').onclick = () => step(-1);
function step(d) {
  let i = cur < 0 ? 0 : cur + d;
  i = Math.max(0, Math.min(SEGS.length - 1, i));
  play(SEGS[i].s, i);
}

qEl.addEventListener('input', e => filter(e.target.value));
qEl.addEventListener('keydown', e => {
  if (e.key === 'Escape') { qEl.value = ''; filter(''); qEl.blur(); }
  if (e.key === 'Enter') {
    const first = Array.from(document.querySelectorAll('.seg')).find(d => d.style.display !== 'none');
    if (first) play(SEGS[+first.dataset.i].s, +first.dataset.i);
  }
});

document.addEventListener('keydown', e => {
  if (document.activeElement === qEl) return;
  if (e.key === 'ArrowDown' || e.key === 'j') { e.preventDefault(); step(1); }
  if (e.key === 'ArrowUp' || e.key === 'k') { e.preventDefault(); step(-1); }
  if (e.key === '/') { e.preventDefault(); qEl.focus(); }
  if (e.key === ' ') { e.preventDefault(); document.getElementById('replay').click(); }
});

// 初始：地址栏带 ?t= 就停在那儿，否则停在第一句之前（不自动播放，避免干扰）
render();
filter('');
const initT = parseFloat(new URLSearchParams(location.search).get('t'));
if (!isNaN(initT)) {
  let best = 0;
  SEGS.forEach((s, i) => { if (s.s <= initT + 1) best = i; });
  cur = best;
  play(SEGS[best].s, best, true);
} else {
  // 和 render() 里同一套判据：粗稿没有可写回的文件位置（i < 0），不提「可改」
  cntEl.innerHTML = SEGS.length + ' 句'
    + (SEGS[0].i >= 0 ? ' <i>双击可改</i>' : '');
  nowEl.innerHTML = '<b>P' + PAGES[0].p + ' · 0:00</b>';
}
"""


def build(e, kind="line"):
    """kind="line" 逐句稿；kind="cloud" 只云端粗稿的条目。

    云端稿与逐句稿的区别不是「好看的另一种」，而是可信度不同：
    粗稿是把 300 秒音频整块识别的结果，切句和时间都是后处理估算的。
    所以这类页面必须自己说清楚，并且**不许逐句改**——
    改句接口按 (date, bvid, i, n) 写回 transcripts 主文件，
    粗稿的 i 是切句后的序号，写回去会覆盖整块正文。
    """
    date, bvid = e["date"], e["bvid"]
    if kind == "cloud":
        segs = cloud_split.load(TRANS / "_cloud" / ("%s_%s.json" % (date, bvid)))
        if not segs:
            return None
        # i = -1 是「没有可写回的文件位置」的标记，JS 见到就禁止编辑
        segs = [dict(x, i=-1, n=1) for x in segs]
    else:
        js = TRANS / ("%s_%s.json" % (date, bvid))
        if not js.exists():
            return None
        # 只有整期转写完（.done 存在）才出对照页，半截的 json 会让点击跳到错位置
        if not js.with_suffix(".done").exists():
            print("跳过 %s：转写未完成" % date)
            return None
        segs = json.loads(js.read_text(encoding="utf-8"))
        # 每条带上它在 json 里的原始序号（i）和被合并了几条（n）。
        # 没有这两个数，页面上第 900 句和文件里第 900 句根本不是同一句——
        # 双击改字会改错地方（下面会把碎片短句并进上一句）。
        raw = [{"i": k, "s": round(s["start"], 2), "e": round(s.get("end", s["start"]), 2),
                "t": s["text"]} for k, s in enumerate(segs) if s.get("text")]
        # turbo 的 VAD 切得很碎，会出现「但是」「所以」单独一句。
        # 把间隔不到 1 秒、本身不超过 3 个字的碎片并回上一句，读起来才连贯。
        segs = []
        for x in raw:
            if segs:
                prev = segs[-1]
                if len(x["t"]) <= 3 and (x["s"] - prev["e"]) < 1.0 and len(prev["t"]) < 40:
                    prev["t"] += x["t"]
                    prev["e"] = x["e"]
                    prev["n"] += 1
                    continue
            segs.append(dict(x, n=1))
    if not segs:
        return None
    pg = PAGES.get(bvid)
    if not pg:
        print("跳过 %s：没有分P表（先跑 fetch_pages.py --all）" % date)
        return None
    pages = [{"p": p["page"], "d": p["duration"], "c": p["cid"]} for p in pg["pages"]]
    total = sum(p["d"] for p in pages)
    _dur = "%d:%02d:%02d" % (total // 3600, total % 3600 // 60, total % 60)
    if kind == "cloud":
        # 粗稿必须自己交代两件事：句数是切出来的，时间是按字数估的。
        # 不写清楚，用户会把「跳到这一句早了 20 秒」当成页面坏了。
        _meta_right = ('<span class="ctag" title="云端识别稿：整块识别后按标点切句，'
                       '时间按字数估算，未经逐句校对">云端粗稿</span>'
                       ' · %d 句 · %s' % (len(segs), _dur))
    else:
        _meta_right = "%d 段 · %s" % (len(pages), _dur)

    doc = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@TITLE@@ · @@PTITLE_SUFFIX@@</title>
@@HEAD@@
<style>@@CSS@@</style>
</head>
<body data-page="watch" data-kind="@@KIND@@">
@@NAV@@
<div class="top">
  <span class="meta">@@NO_HTML@@<b>@@DATE@@</b> · @@BV@@ · @@META_RIGHT@@</span>
  <span class="grow"></span>
  <a class="out" id="out" href="@@URL@@" target="_blank" rel="noopener">原片</a>
</div>
<main id="main">
  <section class="left">
    <div class="bar">
      <input id="q" type="search" placeholder="过滤本期转写" autocomplete="off" spellcheck="false">
      <span class="cnt" id="cnt"></span>
    </div>
    <div class="rebuild" id="rb" hidden>
      <span><b id="rbn">0</b> 处改动还没进检索和 Word</span>
      <button id="rbgo">重建</button>
    </div>
    <div class="list" id="list"></div>
  </section>
  <aside class="right">
    <div class="pbox">
      <video id="lv" class="hide" controls playsinline preload="metadata"></video>
      <iframe id="fv" class="hide" allow="autoplay; fullscreen; encrypted-media" allowfullscreen
              src="about:blank" referrerpolicy="origin"></iframe>
      <div class="idle" id="idle">
        <button class="go" id="go">从第一句开始</button>
        <div class="t2" id="idle2"></div>
      </div>
      <div class="veil" id="veil"><span>正在定位…</span></div>
      <div class="tip" id="tip"></div>
      <button class="fixhint" id="fixhint" title="B站嵌入被拒时，改用本地直连播放">右侧显示「已阻止此内容」？点这里切本地播放器</button>
    </div>
    <div class="foot">
      <span class="now" id="now">—</span>
      <button class="badge" id="mode" title="点这里切换播放器">检测中…</button>
      <span class="grow"></span>
      <select class="spd hide" id="spd" title="播放速度（只有本地播放器能控）">
        <option value="0.75">0.75×</option>
        <option value="1">1.0×</option>
        <option value="1.25">1.25×</option>
        <option value="1.5" selected>1.5×</option>
        <option value="2">2.0×</option>
      </select>
      <button id="why" title="播放说明">？</button>
      <button id="prev" title="上一句（↑ / K）">上一句</button>
      <button id="replay" title="重播本句（空格）">重播</button>
      <button id="next" title="下一句（↓ / J）">下一句</button>
    </div>
  </aside>
</main>
<script>@@JS@@</script>
</body>
</html>
"""
    doc = (doc.replace("@@HEAD@@", weblib.head(prefix="../"))
              .replace("@@NAV@@", weblib.nav("", prefix="../", belongs_to="index"))
              .replace("@@CSS@@", CSS)
              .replace("@@KIND@@", kind)
              .replace("@@PTITLE_SUFFIX@@", "粗稿对照" if kind == "cloud" else "转写对照")
              .replace("@@TITLE@@", html.escape(e["title"]))
              .replace("@@NO_HTML@@",
                       ("第 <b>%02d</b> 期 · " % e["no"]) if e.get("no") else "")
              .replace("@@DATE@@", date)
              .replace("@@BV@@", bvid)
              .replace("@@META_RIGHT@@", _meta_right)
              .replace("@@URL@@", e.get("url") or "https://www.bilibili.com/video/%s/" % bvid)
              .replace("@@JS@@", JS.replace("@@BV@@", bvid)
                                     .replace("@@DATE@@", date)
                                     .replace("@@LONG@@", "true" if total >= 3600 else "false")
                                     .replace("@@SEGS@@", json.dumps(segs, ensure_ascii=False, separators=(",", ":")))
                                     .replace("@@PAGES@@", json.dumps(pages, separators=(",", ":")))))
    WATCH.mkdir(exist_ok=True)
    out = WATCH / ("%s_%s.html" % (date, bvid))
    out.write_text(doc, encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eps", default="1-99")
    ap.add_argument("--all", action="store_true",
                    help="从 classify.json 取全量清单里所有已有逐句稿的期（含 68 期之外的新稿）")
    args = ap.parse_args()
    if args.all:
        cat = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
        work = []
        for bv, c in cat.items():
            j = TRANS / ("%s_%s.json" % (c["date"], bv))
            base = {"no": c.get("no") if c.get("in_episodes") else None,
                    "date": c["date"], "bvid": bv,
                    "title": c.get("title", ""), "url": c.get("url")}
            # 期次只能取 classify.json 里算好的 no：这里原来用 enumerate 的下标，
            # 那是「全量 175 条里的第几条」，不是期次——第 68 期会印成「第 172 期」。
            # 68 期之外的其他投稿本来就没有期次，给 None，页码就不印这一段。
            if j.exists() and j.with_suffix(".done").exists():
                work.append(dict(base, kind="line"))
            elif (TRANS / "_cloud" / ("%s_%s.json" % (c["date"], bv))).exists():
                # 只有云端粗稿的条目也要出页面：不然清单页里它连「对照」都点不进去，
                # 105 条内容在站上等于不存在。
                work.append(dict(base, kind="cloud"))
    else:
        a, _, b = args.eps.partition("-")
        lo, hi = int(a), int(b or a)
        work = [dict(e, kind="line") for e in EPS if lo <= e["no"] <= hi]
    n = 0
    for e in work:
        got = build(e, e.get("kind", "line"))
        if got:
            n += 1
            print("生成 %s（%.0f KB）" % (got.name, got.stat().st_size / 1024))
    print("共 %d 期" % n)


if __name__ == "__main__":
    main()
