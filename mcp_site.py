# -*- coding: utf-8 -*-
"""把转写站点包成 MCP 接口（JSON-RPC 2.0 over HTTP POST /mcp）。

为什么放在站点里、而不是另起一个进程：
这个站点的 /api/* 已经把该算的都算好了——22 MB 检索索引常驻内存、classify.json
按 mtime 自动重载、逐句和云端粗稿的取舍、跨 P 时间换算。MCP 端如果另起一份逻辑，
两边迟早给出不一样的结果（这个项目已经栽过「同一指标两个口径」）。所以这里只做
协议适配，取数一律回落到本站已有的 /api/，宁可多一跳本地 HTTP，也不复制判据。

为什么自调 HTTP 而不是直接调 Handler 的方法：
_api_* 是「边算边往 self.wfile 写」的写法，复用它们就得把响应体劫走。自调
http://127.0.0.1:<本端口>/api/... 零侵入，线程池（ThreadingTCPServer）不会自锁，
本地一跳是毫秒级，比改三个已有接口安全得多。

传输层的取舍：
- 只实现 POST。客户端发 GET /mcp（想建 SSE 流）会拿到 405 + Allow: POST，
  streamable HTTP 允许服务端直接回 application/json，主流客户端会照常工作。
- 通知（没有 id 的帧）一律回 202 空体，这是规范要求，回 JSON 会让客户端发懵。
- 工具内部失败用 isError=true + 一句人话；栈对模型没用，对用户是噪声。
"""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

from config import CFG

PROTOCOL = "2024-11-05"
SERVER_NAME = "transcript-site"
SERVER_VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent


# ── 内部 HTTP：只打自己的 /api/ ──────────────────────────────────
def _get(base, path, timeout=30):
    with urllib.request.urlopen(base + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(base, path, obj=None, timeout=180):
    data = json.dumps(obj or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _classify():
    return json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))


def _flag(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def _hms(sec):
    sec = max(0, int(float(sec)))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%02d:%02d" % (m, s))


def _watch(date, bvid, t=None):
    u = "/watch/%s_%s.html" % (date, bvid)
    if t not in (None, ""):
        u += "?t=%d" % int(float(t))
    return u


# ── 工具实现 ────────────────────────────────────────────────────
def t_status(base, a):
    cat = _classify()
    # 「粗稿」不能直接数 _cloud/*.json：逐句稿也有云端副本，那样会把同一期算两遍，
    # 减出来甚至会是负数（第一次跑就印了「无稿 -68」）。只有「没有逐句、只剩粗稿」
    # 才算粗稿这一类。
    done_stems = {p.stem for p in (ROOT / "transcripts").glob("*.done")}
    cloud_stems = {p.stem for p in (ROOT / "transcripts" / "_cloud").glob("*.json")}
    line_only = len(done_stems)
    cloud_only = len(cloud_stems - done_stems)
    beat, age = 0, None
    hb = ROOT / "logs" / "queue_loop.lock" / "hb"
    if hb.exists():
        try:
            beat = int(hb.read_text(encoding="utf-8").strip())
            age = int(time.time() - beat)
        except (OSError, ValueError):
            pass
    total = len(cat)
    lines = ["条目 %d（逐句 %d / 只有粗稿 %d / 无稿 %d）"
             % (total, line_only, cloud_only, total - line_only - cloud_only)]
    if age is None:
        lines.append("守护：没在跑（没有心跳文件）")
    elif age < 600:
        lines.append("守护：在跑（心跳 %d 秒前）" % age)
    else:
        lines.append("守护：已停（心跳 %d 分钟前）" % (age // 60))
    log = ROOT / "logs" / "queue_loop.log"
    if log.exists():
        tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
        lines += ["", "最近日志："] + tail
    return "\n".join(lines)


def t_episodes(base, a):
    cat = _classify()
    kind = (a.get("kind") or "all").strip()
    only = (a.get("only") or "all").strip()
    limit = int(a.get("limit") or 40)
    rows = []
    for bv, e in cat.items():
        if kind != "all" and e.get("label") != kind:
            continue
        has = _flag(e.get("has_transcript"))
        cld = _flag(e.get("has_cloud"))
        if only == "transcribed" and not has:
            continue
        if only == "pending" and (has or cld):
            continue
        if only == "cloud" and not cld:
            continue
        rows.append((e.get("date", ""), bv, e))
    rows.sort(reverse=True)
    out = ["%d 条（%s / %s），按日期倒序：" % (len(rows), kind, only)]
    for d, bv, e in rows[:limit]:
        no = ("第%s期 " % e["no"]) if _flag(e.get("in_episodes")) else ""
        state = "逐句" if _flag(e.get("has_transcript")) else ("粗稿" if _flag(e.get("has_cloud")) else "待转写")
        title = (e.get("title") or "")
        if CFG.get("brand"):
            title = title.replace(CFG["brand"] + " ", "", 1)
        out.append("%s %s%s %s %s %s  %s" % (
            d, no, bv, e.get("label", ""), e.get("length", ""), state, title))
    if len(rows) > limit:
        out.append("… 还有 %d 条，调 limit 取更多" % (len(rows) - limit))
    return "\n".join(out)


def t_episode(base, a):
    cat = _classify()
    bv = (a.get("bvid") or "").strip()
    date = (a.get("date") or "").strip()
    hit = None
    if bv:
        hit = (bv, cat.get(bv))
    elif date:
        for b, e in cat.items():
            if e.get("date") == date:
                hit = (b, e)
                break
    if not hit or not hit[1]:
        return "没找到这一条。用 site_episodes 先看清单。"
    bvid, e = hit
    lines = [
        "%s %s" % (e.get("date", ""), e.get("title", "")),
        "BV %s ／ %s ／ %s ／ %s 个分P ／ %s" % (
            bvid, e.get("label", ""), e.get("length", ""),
            e.get("pages", "?"), "已收录系列" if _flag(e.get("in_episodes")) else "系列外投稿"),
        "原片 https://www.bilibili.com/video/%s" % bvid,
        "对照页 %s" % _watch(e.get("date", ""), bvid),
    ]
    if _flag(e.get("has_transcript")):
        lines.append("稿件：逐句时间码")
    elif _flag(e.get("has_cloud")):
        lines.append("稿件：只有云端粗稿（300 秒一块，时间按字数估算）")
    else:
        lines.append("稿件：还没有")
    return "\n".join(lines)


def t_search(base, a):
    q = (a.get("q") or "").strip()
    if not q:
        raise RuntimeError("q 不能为空")
    limit = int(a.get("limit") or 20)
    r = _get(base, "/api/search?" + urllib.parse.urlencode({"q": q}))
    if not r.get("ok"):
        raise RuntimeError(r.get("err") or "检索失败")
    items = r.get("items") or []
    out = ["命中 %d 句，取前 %d：" % (r.get("n", 0), min(limit, len(items)))]
    for h in items[:limit]:
        txt = (h.get("x") or "").replace("\n", " ")
        no = ("第%s期 " % h["n"]) if h.get("n") else ""
        out.append("%s %s %s%s  %s" % (
            h.get("d", ""), _hms(h.get("t", 0)), no,
            _watch(h.get("d", ""), h.get("b", ""), h.get("pt")), txt[:120]))
    return "\n".join(out)


def t_segments(base, a):
    bv = (a.get("bvid") or "").strip()
    if not bv:
        raise RuntimeError("bvid 不能为空")
    off = max(0, int(a.get("offset") or 0))
    limit = int(a.get("limit") or 200)
    r = _get(base, "/api/segs?" + urllib.parse.urlencode({"bv": bv}))
    if not r.get("ok"):
        raise RuntimeError(r.get("err") or "取不到逐句")
    segs = r.get("segs") or []
    head = "%s ／ %s ／ 共 %d 句（offset %d）" % (
        bv, {"line": "逐句", "cloud": "云端粗稿", "none": "无稿"}.get(r.get("kind"), r.get("kind")),
        len(segs), off)
    body = []
    for i, s in enumerate(segs[off:off + limit], start=off):
        body.append("%4d %s %s" % (i, _hms(s[0]), str(s[1])[:200]))
    if not body:
        return head + "\n（这一段没有内容）"
    return head + "\n" + "\n".join(body)


def t_rebuild(base, a):
    t0 = time.time()
    r = _post(base, "/api/rebuild", {}, timeout=600)
    tail = [str(x) for x in (r.get("lines") or [])][-5:]
    return "%.1f 秒 ／ %s\n%s" % (time.time() - t0, "成功" if r.get("ok") else "失败",
                                  "\n".join(tail) if tail else json.dumps(r, ensure_ascii=False)[:300])


TOOLS = [
    ("site_status", "转写进度与守护状态：逐句/粗稿/待转写各多少条，转写守护还活着没有，队列日志末三行。",
     {}, t_status),
    ("site_episodes", "列出条目：日期、期次、BV、分类、时长、有没有稿。可按分类和稿件状态筛。",
     {"kind": {"type": "string", "description": "all / 聊天 / 游戏，默认 all"},
      "only": {"type": "string", "description": "all / transcribed / cloud / pending，默认 all"},
      "limit": {"type": "integer", "description": "默认 40"}}, t_episodes),
    ("site_episode", "单条详情：标题、时长、分P数、原片链接、对照页链接、有没有稿。bvid 与 date 二选一。",
     {"bvid": {"type": "string"}, "date": {"type": "string", "description": "YYYY-MM-DD"}}, t_episode),
    ("site_search", "在全部逐句稿里全文检索（多个词用空格，要求同时命中），返回日期、时间码、对照页深链。",
     {"q": {"type": "string", "description": "要找的词"},
      "limit": {"type": "integer", "description": "默认 20"}}, t_search),
    ("site_segments", "取某一期的逐句稿。云端粗稿也可以取，但它的时间是按字数估算的。",
     {"bvid": {"type": "string"}, "offset": {"type": "integer", "description": "从第几句开始，默认 0"},
      "limit": {"type": "integer", "description": "取几句，默认 200"}}, t_segments),
    ("site_rebuild", "重建页面、清单、对照页和 Word（约十几秒）。改过错字或新稿落地后跑这个。",
     {}, t_rebuild),
]

_BY_NAME = {n: (d, s, f) for n, d, s, f in TOOLS}


# ── 协议 ────────────────────────────────────────────────────────
def _ok(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _err(rid, code, msg):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def handle(payload, base):
    """处理一条 JSON-RPC。通知返回 None（调用方回 202 空体）。"""
    if not isinstance(payload, dict):
        return _err(None, -32600, "只接受单条 JSON-RPC 对象")
    method = payload.get("method") or ""
    rid = payload.get("id")
    has_id = "id" in payload and rid is not None
    if not method:
        return _err(rid, -32600, "缺 method") if has_id else None
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        return _ok(rid, {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _ok(rid, {})
    if method == "tools/list":
        return _ok(rid, {"tools": [
            {"name": n, "description": d,
             "inputSchema": {"type": "object", "properties": s}}
            for n, d, s, _ in TOOLS]})
    if method == "tools/call":
        p = payload.get("params") or {}
        name = p.get("name")
        if name not in _BY_NAME:
            return _err(rid, -32602, "没有这个工具：%s" % name)
        _d, _s, fn = _BY_NAME[name]
        try:
            text = fn(base, p.get("arguments") or {})
        except Exception as e:
            return _ok(rid, {"content": [{"type": "text",
                                          "text": "%s: %s" % (type(e).__name__, e)}],
                             "isError": True})
        return _ok(rid, {"content": [{"type": "text", "text": text}], "isError": False})
    return _err(rid, -32601, "不支持的方法：%s" % method) if has_id else None
