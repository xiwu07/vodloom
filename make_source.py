# -*- coding: utf-8 -*-
"""生成「项目源码」页 + 脱敏源码包（dist/replay-kit.zip）。

两个产物，两种读者：
  - 页面给**你自己**看：列的是磁盘上真实的代码，含本机路径和实例配置；
  - zip 给**别人**用：只有代码 + 示例配置，一期视频、一张截图、一条转写都不带。

为什么页面上不直接读 zip 里的内容：zip 里的 config 是空的，
照着它看不出这套东西实际怎么跑。看真实代码、拿通用包，各取所需。

    python make_source.py
"""
from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

import weblib
from config import CFG, full_title

ROOT = Path(__file__).resolve().parent
OUT = ROOT / CFG["files"]["source"]
DIST = ROOT / "dist"
ZIP = DIST / "vodloom.zip"
DATA = ROOT / "data" / "source_files.json"

# 分组顺序即页面上的顺序：从「这是什么东西」到「页面怎么长出来的」。
# 没列进来的 .py（_audit_pages、term_audit、_shot_* 这类一次性脚本）不进包——
# 它们依赖本机数据和临时目录，给了别人也跑不起来，只会让包看起来虚胖。
GROUPS = [
    ("配置", ["config.py", "config.example.json", "requirements.txt"]),
    ("数据源", ["sources/__init__.py", "sources/base.py",
               "sources/bilibili.py", "sources/douyin.py",
               "bili_client.py", "ffutil.py"]),
    ("发现与分类", ["classify.py"]),
    ("抓取与转写", ["fetch_pages.py", "fetch_audio.py", "advance.py",
                   "asr_cloud.py", "50_condense.py", "cloud_clean.py",
                   "cloud_split.py"]),
    ("转写后端", ["transcribers/__init__.py", "transcribers/base.py",
                 "transcribers/local.py", "transcribers/openai_http.py"]),
    ("词表纠正", ["terms_rules.py", "greetings_rules.py",
                 "corrections_rules.py", "apply_terms.py", "apply_fixes.py"]),
    ("质检与同步", ["sync_all.py", "check_health.py", "page_map.py"]),
    ("页面生成", ["make_page.py", "make_site.py", "make_catalog.py",
                 "make_watch.py", "make_side_by_side.py", "make_source.py",
                 "weblib.py"]),
    ("本地服务", ["serve_site.py", "serve_player.py", "start_site.py",
                 "mcp_site.py", "task_probe.py", "feedback.py"]),
    ("前端", ["web/base.css"]),
    ("说明", ["README.md", "LICENSE"]),
]

# 下划线开头的是本机一次性脚本（调试、探针、审计），不进包。
# 除它之外，目录里任何 .py 都必须出现在上面的分组里——
# 否则 collect() 会自动把它归到「其他」并打印出来。
SKIP_PREFIX = "_"

# 只有这些后缀算代码。图片、音频、json 数据一律不进。
KIT_EXTRA = {"config.example.json", "README.md", "requirements.txt"}


def lang_of(name: str) -> str:
    if name.endswith(".py"):
        return "py"
    if name.endswith(".css"):
        return "css"
    if name.endswith(".json"):
        return "json"
    return "md"


def _find_ungrouped() -> list:
    """扫目录，找出既没分组、也不是一次性脚本的代码文件。

    为什么要这一步：GROUPS 是手写白名单，加了新模块不回来补，包就悄悄缺一块——
    不报错，只是别人 clone 下来 import 就挂。这个函数把「悄悄缺」变成「显式列出来」。
    """
    grouped = {n for _, names in GROUPS for n in names}
    found = []
    for f in sorted(ROOT.glob("*.py")):
        if not f.name.startswith(SKIP_PREFIX) and f.name not in grouped:
            found.append(f.name)
    for sub, exts in (("sources", (".py",)), ("web", (".css",)), ("mcp", (".py",))):
        d = ROOT / sub
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            rel = "%s/%s" % (sub, f.name)
            if f.is_file() and f.suffix in exts and not f.name.startswith(SKIP_PREFIX) \
                    and rel not in grouped and f.name != "__init__.py":
                found.append(rel)
    return found


def collect() -> list[dict]:
    """按 GROUPS 收文件，顺带算出每个文件的行数和体积。"""
    extra = _find_ungrouped()
    if extra:
        print("！以下文件没在 GROUPS 里分组，自动归入「其他」：")
        for x in extra:
            print("    " + x)
        GROUPS.append(("其他", extra))

    out = []
    for group, names in GROUPS:
        for rel in names:
            p = ROOT / rel
            if not p.exists():
                print("  跳过（不存在）：%s" % rel)
                continue
            text = p.read_text(encoding="utf-8")
            out.append({
                "path": rel,
                "group": group,
                "lang": lang_of(rel),
                # 未实测的适配器在页面上要挂标记，别让人以为拿来就能跑
                "note": "未实测" if rel.endswith("douyin.py") else "",
                "lines": text.count("\n") + 1,
                "bytes": len(text.encode("utf-8")),
                "code": text,
            })
    return out


def build_zip(files: list[dict]) -> tuple[int, int]:
    """打包。只打 GROUPS 里点名的文件，不递归扫目录——递归一定会扫进 data/ 和 shots/。"""
    DIST.mkdir(exist_ok=True)
    tmp = ZIP.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            # zip 内统一放在 replay-kit/ 下，解压不会散一地
            z.writestr("vodloom/" + f["path"], f["code"])
        z.writestr("vodloom/.gitignore",
                   "config.json\nlogs/\ndata/\nshots/\ntranscripts/\nwatch/\ndocx/\ndist/\n"
                   "pages.json\nepisodes.json\nclassify.json\n.cloud_key\n.sf_key\n"
                   "models/\nbin/\n__pycache__/\n")
    tmp.replace(ZIP)
    return len(files), ZIP.stat().st_size


CSS = """
  * { box-sizing:border-box; }
  body { margin:0; background:var(--paper); color:var(--ink);
         font-family:"PingFang SC","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif; }
  .wrap { max-width:1180px; margin:0 auto; padding:40px 22px 80px; }
  h1 { font-size:26px; margin:0 0 10px; letter-spacing:-.3px; }
  .stats { margin:18px 0 20px; }
  .lead { font-size:14px; line-height:1.8; color:var(--ink-2); max-width:70ch; }

  .kit { display:flex; gap:16px; align-items:center; flex-wrap:wrap;
         background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
         padding:14px 18px; margin:22px 0 26px; }
  .kit b { font-size:14px; }
  .kit .sub { font-size:12px; color:var(--muted); margin-top:3px; }
  .kit .sz { font-size:12px; font-weight:400; color:var(--muted); margin-left:6px; }
  .kit .grow { flex:1; }
  .kit a.dl { font-size:13px; text-decoration:none; color:#fff; background:var(--ink);
              border:1px solid var(--ink); border-radius:var(--r-pill); padding:8px 18px; }
  .kit a.dl:hover { background:#333; }

  .pane { display:grid; grid-template-columns:264px minmax(0,1fr); gap:18px; align-items:start; }
  .tree { position:sticky; top:64px; background:var(--surface); border:1px solid var(--line);
          border-radius:var(--r-lg); padding:10px 8px; max-height:calc(100vh - 100px); overflow:auto; }
  .tree h3 { font-size:11px; font-weight:600; color:var(--muted); letter-spacing:.6px;
             margin:12px 8px 5px; text-transform:uppercase; }
  .tree h3:first-child { margin-top:2px; }
  .tree a { display:flex; justify-content:space-between; gap:8px; padding:5px 8px;
            border-radius:var(--r-sm); font-size:13px; color:var(--ink-3);
            text-decoration:none; line-height:1.5; }
  .tree a:hover { background:var(--surface-3); color:var(--ink); }
  .tree a.on { background:var(--ink); color:#fff; }
  .tree a.on .n { color:rgba(255,255,255,.6); }
  .tree .n { font-size:11px; color:var(--faint); font-variant-numeric:tabular-nums; flex:none; }
  .tree .tag { font-size:10px; border:1px solid var(--warn-line); background:var(--warn-bg);
               color:var(--accent); border-radius:5px; padding:0 4px; margin-left:4px; }

  .viewer { background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
            overflow:hidden; min-height:420px; }
  .vhead { display:flex; align-items:center; gap:10px; padding:10px 14px;
           border-bottom:1px solid var(--line-2); background:var(--surface-2); }
  .vhead .path { font-size:13px; font-weight:600; font-family:ui-monospace,Menlo,monospace; }
  .vhead .meta { font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; }
  .vhead .grow { flex:1; }
  .vhead button { font:inherit; font-size:12px; padding:4px 12px; border-radius:var(--r-pill);
                  border:1px solid var(--line); background:var(--surface); color:var(--ink-3);
                  cursor:pointer; }
  .vhead button:hover { color:var(--ink); border-color:var(--ink-3); }
  pre.code { margin:0; padding:12px 0 22px; overflow:auto; max-height:calc(100vh - 190px);
             font:12.5px/1.75 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
             tab-size:4; }
  pre.code .ln { display:flex; }
  pre.code .ln:hover { background:var(--surface-2); }
  pre.code .no { flex:none; width:52px; text-align:right; padding-right:14px;
                 color:var(--faint); user-select:none; }
  pre.code .tx { white-space:pre; padding-right:20px; }
  pre.code .cm { color:var(--muted); }   /* 整行注释压灰，代码才浮出来 */
  .empty { padding:60px 20px; text-align:center; color:var(--muted); font-size:13px; }

  @media (max-width: 820px) {
    .wrap { padding:22px 14px 64px; }
    h1 { font-size:21px; }
    .pane { grid-template-columns:1fr; }
    .tree { position:static; max-height:none; display:flex; gap:6px; overflow-x:auto;
            padding:8px; border-radius:var(--r-md); }
    .tree h3 { display:none; }
    .tree div { display:contents; }
    /* 窄屏上 .grow 会把按钮挤到单独一行、又靠右悬着，看着像掉出来的。
       整行摆一个按钮，位置就明确了。 */
    .kit .grow { display:none; }
    .kit a.dl { width:100%; text-align:center; }
    .tree a { flex:none; background:var(--surface-3); border-radius:var(--r-pill);
              padding:6px 12px; }
    .tree a.on { background:var(--ink); }
    .tree .n { display:none; }
    pre.code { max-height:none; }
  }
"""

JS = """
const FILES = @@META@@;
const box = document.getElementById('code');
const head = document.querySelector('.vhead');
let cur = null, cache = null;

function esc(s){ return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

function render(f, code){
  const lines = code.split('\\n');
  box.innerHTML = lines.map(function(t, i){
    const cm = /^\\s*(#|\\/\\/|\\*|\\/\\*)/.test(t) ? ' cm' : '';
    return '<div class="ln"><span class="no">' + (i+1) + '</span>'
         + '<span class="tx' + cm + '">' + (esc(t) || ' ') + '</span></div>';
  }).join('');
  document.querySelector('.vhead .path').textContent = f.path;
  document.querySelector('.vhead .meta').textContent =
    f.lines + ' 行 · ' + (f.bytes/1024).toFixed(1) + ' KB';
}

function pick(path){
  if (cur === path) return;
  cur = path;
  document.querySelectorAll('.tree a').forEach(function(a){
    a.classList.toggle('on', a.dataset.path === path);
  });
  const f = FILES.find(function(x){ return x.path === path; });
  if (!f) return;
  const go = function(){
    render(f, cache[path]);
    document.title = path + ' · 源码';
  };
  if (cache) return go();
  box.innerHTML = '<div class="empty">读取中…</div>';
  fetch('data/source_files.json').then(function(r){ return r.json(); }).then(function(j){
    cache = {};
    j.forEach(function(x){ cache[x.path] = x.code; });
    go();
  }).catch(function(){
    box.innerHTML = '<div class="empty">取不到 data/source_files.json，确认用 http 打开本页。</div>';
  });
}

document.querySelectorAll('.tree a').forEach(function(a){
  a.onclick = function(e){ e.preventDefault(); pick(a.dataset.path); };
});
document.getElementById('copy').onclick = function(){
  if (!cache || !cur) return;
  const btn = this;
  navigator.clipboard.writeText(cache[cur]).then(function(){
    btn.textContent = '已复制'; setTimeout(function(){ btn.textContent = '复制'; }, 1200);
  });
};
document.getElementById('save').onclick = function(){
  if (!cache || !cur) return;
  const blob = new Blob([cache[cur]], {type:'text/plain;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = cur.split('/').pop();
  a.click();
  setTimeout(function(){ URL.revokeObjectURL(a.href); }, 2000);
};
if (FILES.length) pick(FILES[0].path);
"""


def tree_html(files: list[dict]) -> str:
    out, last = [], None
    for f in files:
        if f["group"] != last:
            if last is not None:
                out.append("</div>")
            out.append('<h3>%s</h3><div>' % f["group"])
            last = f["group"]
        tag = ('<span class="tag">%s</span>' % f["note"]) if f["note"] else ""
        out.append('<a href="#" data-path="%s"><span>%s%s</span><span class="n">%d</span></a>'
                   % (f["path"], f["path"].split("/")[-1], tag, f["lines"]))
    if last is not None:
        out.append("</div>")
    return "".join(out)


def main() -> int:
    files = collect()
    n, size = build_zip(files)

    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps([{"path": f["path"], "code": f["code"]} for f in files],
                               ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")

    total_lines = sum(f["lines"] for f in files)
    meta = [{"path": f["path"], "lines": f["lines"], "bytes": f["bytes"]} for f in files]

    doc = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@FULL@@ · 项目源码</title>
@@HEAD@@
<style>@@CSS@@</style>
</head>
<body data-page="source">
@@NAV@@
<div class="wrap" id="main">
  <h1>@@FULL@@ · 项目源码</h1>
  <p class="lead">发现稿件 → 抽音频 → 语音识别 → 词表纠正 → 生成页面。左边选文件，右边看代码。</p>

  <div class="stats">
    <div class="card"><div class="k">@@NFILE@@</div><div class="l">文件</div></div>
    <div class="card"><div class="k">@@NLINES@@</div><div class="l">行代码</div></div>
  </div>

  <div class="kit">
    <div>
      <b>replay-kit.zip <span class="sz">@@KITKB@@ KB</span></b>
      <div class="sub">通用版，不含任何一期视频、截图、转写。换源改 config.json。</div>
    </div>
    <span class="grow"></span>
    <a class="dl" href="dist/replay-kit.zip" download>下载</a>
  </div>

  <div class="pane">
    <aside class="tree">@@TREE@@</aside>
    <section class="viewer">
      <div class="vhead">
        <span class="path">—</span><span class="meta"></span>
        <span class="grow"></span>
        <button id="copy">复制</button>
        <button id="save">下载此文件</button>
      </div>
      <pre class="code" id="code"><div class="empty">左边选一个文件</div></pre>
    </section>
  </div>

  @@FOOT@@
</div>
<script>@@JS@@</script>
</body></html>"""

    doc = (doc.replace("@@FULL@@", full_title())
              .replace("@@HEAD@@", weblib.head(page="source"))
              .replace("@@NAV@@", weblib.nav("source"))
              .replace("@@CSS@@", CSS)
              .replace("@@TREE@@", tree_html(files))
              .replace("@@NFILE@@", str(len(files)))
              .replace("@@NLINES@@", format(total_lines, ","))
              .replace("@@KITKB@@", str(int(size / 1024)))
              .replace("@@FOOT@@", weblib.foot(
                  "源码页展示的是本机真实代码；zip 里是同一份代码去掉实例数据后的通用版。"))
              .replace("@@JS@@", JS.replace("@@META@@",
                                            json.dumps(meta, ensure_ascii=False, separators=(",", ":")))))
    OUT.write_text(doc, encoding="utf-8")
    print("已生成 %s（%d 个文件，%d 行）" % (OUT.name, len(files), total_lines))
    print("已打包 %s（%d 个文件，%.0f KB）" % (ZIP.name, n, size / 1024))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
