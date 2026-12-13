# -*- coding: utf-8 -*-
"""全站共用的头尾片段。

做这个的原因是「统一设计语言」不能靠四份复制粘贴的 CSS 各自演进——
改一次颜色要动四个生成器，漏一个就不一致。这里只放真正共用的东西：
样式表引用、顶栏、页脚、意见箱、meta。页面特有的样式仍留在各自生成器里。

换 UP 主/换源只改 config.json，这里不出现任何写死的名字。
"""
from pathlib import Path

from config import CFG, full_title

ROOT = Path(__file__).resolve().parent
FILES = CFG["files"]

# (key, 文件名, 顶栏文字)。顺序就是顶栏顺序。
# 这里没有「源码页」：那一页列的是本机磁盘上的代码路径与实例配置，
# 只对项目作者有用，放到别人跑出来的站点上是多余的。
# board 用 .get 兜一层：万一哪份 config 没有这个键，其余页面不该跟着崩。
NAV = [
    ("index", FILES["index"], "期次索引"),
    ("catalog", FILES["catalog"], "全量清单"),
    ("site", FILES["site"], "双轨总览"),
    ("board", FILES.get("board", "任务看板.html"), "任务看板"),
]

DESC = ("%s 的「%s」系列直播回放：自动配对转写、按画面尺寸区分聊天/游戏、逐句对照可跳原片。"
        % (CFG["up_name"], full_title()))


def head(prefix: str = "", page: str = "") -> str:
    """放在 <head> 里、页面内联 <style> 之前。

    prefix：页面在子目录时传 "../"，让 web/base.css 的相对路径算对。

    CSS 带 mtime 版本号：不带的话浏览器会拿旧的 base.css 死缓存，
    改了样式却看不到变化——「我这边毛玻璃没了」有一半是这么来的。
    """
    try:
        ver = int((ROOT / "web" / "base.css").stat().st_mtime)
    except OSError:
        ver = 0
    return (
        '<link rel="icon" href="data:,">\n'
        '<link rel="stylesheet" href="%sweb/base.css?v=%d">\n'
        '<meta name="description" content="%s">\n'
        '<meta name="theme-color" content="#f6f5f2">\n'
        '<meta property="og:type" content="website">\n'
        '<meta property="og:title" content="%s · %s">\n'
        '<meta property="og:description" content="%s">\n'
    ) % (prefix, ver, DESC, full_title(), _label(page), DESC)


def _label(page: str) -> str:
    for k, _p, label in NAV:
        if k == page:
            return label
    return "直播回放整理"


def nav(active: str, prefix: str = "", home: str = None, belongs_to: str = None) -> str:
    """顶栏 + 跳到主内容。紧跟在 <body> 后面。

    prefix：子目录页面传 "../"。
    home：首页链接（对照页回到主索引用），默认与 prefix 组合。
    belongs_to：子页（逐句对照）挂在某个导航项下面时传它的 key。
        这时那一项标 aria-current="true"（你在这个区块里），
        而不是 aria-current="page"（你就是这一页）——两者版本不同，别混用。
    """
    items = []
    for key, path, label in NAV:
        if key == active:
            cur = ' aria-current="page"'
        elif key == belongs_to:
            cur = ' aria-current="true"'
        else:
            cur = ""
        items.append('<a href="%s%s"%s>%s</a>' % (prefix, path, cur, label))
    home_href = home if home is not None else prefix + NAV[0][1]
    return (
        '<a class="skip" href="#main">跳到主要内容</a>\n'
        '<div class="topnav">'
        '<a class="brand" href="%s">%s <span>%s</span></a>'
        '<nav>%s</nav>'
        '</div>\n'
        # 窄屏顶栏是横向滚动条。第一项之后的页面一打开，当前项可能在视口外，
        # 只显示半截——把当前项滚到能看见的位置，别只滚页面。
        '<script>(function(){var n=document.querySelector(".topnav nav");'
        'var a=n&&n.querySelector("a[aria-current]");'
        'if(a)n.scrollLeft=a.offsetLeft-8;})();</script>\n'
    ) % (home_href, CFG["brand"], CFG["series"], "".join(items))


def foot(note: str = "", prefix: str = "", extra: str = "") -> str:
    """页脚。只放本页的免责/来源说明。

    原来这里还有「意见箱」和「源码」两个入口，12-01 按要求去掉了：
    这套东西是给自己看的，页脚不需要再摆两个操作入口。
    feedback_ui() 函数保留着（其他地方仍可单独引用），只是不再自动挂到页脚。
    """
    return (
        '<footer class="pfoot">'
        '<span class="note">%s</span>'
        '%s'
        '</footer>\n' % (note, extra)
    )


def feedback_ui(prefix: str = "") -> str:
    """意见箱弹层。没有服务端时降级成「复制内容」，不摆一个提交不了的按钮。"""
    return """
<div class="fbx" id="fb" hidden>
  <div class="fbx-mask" data-fb-close></div>
  <form class="fbx-panel" id="fbForm" autocomplete="off">
    <button type="button" class="fbx-x" data-fb-close aria-label="关闭">×</button>
    <div class="fbx-kinds" role="radiogroup" aria-label="意见类型">
      <label><input type="radio" name="kind" value="建议" checked><span>建议</span></label>
      <label><input type="radio" name="kind" value="问题"><span>问题</span></label>
      <label><input type="radio" name="kind" value="其他"><span>其他</span></label>
    </div>
    <textarea name="text" rows="6" maxlength="2000" required
              placeholder="哪里不对、想加什么，直接写"></textarea>
    <input name="contact" maxlength="120" placeholder="怎么回你（可不填）">
    <div class="fbx-act">
      <span class="fbx-state" id="fbState"></span>
      <button type="submit" id="fbSend">提交</button>
    </div>
  </form>
</div>
<script>
(function(){
  var box = document.getElementById('fb'), form = document.getElementById('fbForm');
  var state = document.getElementById('fbState');
  if (!box || !form) return;
  function open(){ box.hidden = false; state.textContent = '';
    var t = form.querySelector('[name=text]'); if (t) t.focus(); }
  function close(){ box.hidden = true; }
  document.querySelectorAll('[data-fb]').forEach(function(b){ b.onclick = open; });
  box.querySelectorAll('[data-fb-close]').forEach(function(b){ b.onclick = close; });
  document.addEventListener('keydown', function(e){ if (e.key === 'Escape') close(); });
  form.addEventListener('submit', function(e){
    e.preventDefault();
    var d = new FormData(form);
    var body = {
      kind: d.get('kind') || '建议',
      text: (d.get('text') || '').trim(),
      contact: (d.get('contact') || '').trim(),
      page: decodeURIComponent(location.pathname) + location.hash
    };
    if (!body.text) { state.textContent = '还没写内容'; return; }
    state.textContent = '发送中…';
    fetch('__PREFIX__api/feedback', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    }).then(function(r){ return r.json(); }).then(function(j){
      if (!j.ok) throw new Error(j.err || '服务端拒收');
      state.textContent = '已收到';
      form.reset();
      setTimeout(close, 900);
    }).catch(function(err){
      // 没开本地服务（file:// 或端口没起）时，别让人白写一屏字
      if (navigator.clipboard) navigator.clipboard.writeText(body.text);
      state.textContent = '没连上本地服务，内容已复制';
    });
  });
})();
</script>
""".replace("__PREFIX__", prefix)
