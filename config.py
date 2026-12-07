# -*- coding: utf-8 -*-
"""全站唯一的配置入口。

为什么要有这一层：
  原来账号名、系列名、UP 主名散落在六个生成器的 f-string 里，
  换一个 UP 主要全文搜索替换，漏一处就是页面上印着别人的名字。
  这里把**展示用的字符串**和**数据源**收进 config.json，代码只认键名。

哪些东西**不**放进来：
  - 期次、BV 号、时长、转写内容——那些是数据，归 episodes.json / classify.json；
  - 目录结构（shots/、transcripts/）——那是约定，写死比配置更可靠。

    from config import CFG
    CFG["brand"]          # '某个账号名'
    CFG["files"]["index"] # '期次索引.html'
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

# 默认值是**中性占位**，不是本机的真实配置。
# 这里故意不写死某个 UP 主的名字：源码包（zip）不带你自己的 config.json，
# 别人解开后如果默认值就是你的号名，页面会顶着一行别人的名字，还查不出从哪来的。
# 真正的值在 config.json 里；缺了它页面会显示下面这几个占位词，一眼就知道要配。
DEFAULTS = {
    "brand": "未命名",
    "series": "系列",
    # 系列名的简写。标题里常把全名写短（「某某系列」→「某某」），
    # 页面剥前缀时要两个都认，否则短写那种会留在标题里。
    "series_aliases": [],
    "up_name": "UP 主",
    # 数据源：bilibili | douyin。只影响「发现新稿件」这一步走哪个适配器。
    "source": "bilibili",
    "bilibili": {
        "mid": 0,
        # 标题前缀：用于从标题里剥掉账号名、识别系列归属
        "title_prefix": "",
    },
    "douyin": {
        # 抖音主页的 sec_uid（不是抖音号）。留空则只能单条导入。
        "sec_uid": "",
        # 网页端 cookie（含 sessionid）。抖音的 web 接口不带 cookie 拿不到列表。
        "cookie": "",
    },
    # 转写参数。换主播、换语言、换模型都改这里，不动代码。
    "asr": {
        # 后端：local（本地 whisper）/ openai_http（任意 OpenAI 兼容接口）
        # 也可以写 "你的模块:你的类名"，指向自己实现的后端。
        "backend": "local",
        # large-v3-turbo（准，CPU 上 1–4 倍速）/ small（快一倍，中文会系统性漏内容）
        "local_model": "large-v3-turbo",
        "language": "zh",
        # 只放风格指令，不放专名：initial_prompt 只在第一个 30 秒窗口有效。
        "prompt": "以下是普通话直播录音。用简体中文，保留语气词，不要润色。",
        # 专名靠它，每个窗口重注入。顿号或逗号分隔都行，例如：
        # "主播名、游戏名、常驻观众A、常驻观众B"
        # 注意：openai_http 后端没有热词机制，专名只能塞进 prompt（限 224 token）。
        "hotwords": "",
        # 每片多少秒。默认 10 分钟：够短能随时中断，够长不至于切太碎。
        # 用云端接口时注意文件上限（常见 25 MB），10 分钟 wav 约 19 MB。
        "piece_seconds": 600,
        # 模型目录。留空用项目下的 models/，也可以指向已有的模型缓存。
        "model_path": "",
        # 本地后端的线程数。0 = 用默认（4）。实测 8 线程反而更慢，别乱调大。
        "threads": 0,
        # 云端后端。base_url 填到 /v1 为止，会自动接 /audio/transcriptions。
        "http": {
            "base_url": "",
            "url": "",
            "model": "whisper-large-v3-turbo",
            # key 只从环境变量读，不写进 config.json
            "api_key_env": "VODLOOM_ASR_KEY",
            "timeout": 900,
            # 有的服务不认 timestamp_granularities，会 400，关掉即可
            "request_timestamps": True,
        },
    },
    # 分类判据。默认按画面尺寸二分，不依赖标题。
    "classify": {
        # 辅助分段的游戏术语。留空用内置的通用射击/竞技词表。
        "game_words": [],
    },
    "files": {
        "index": "期次索引.html",
        "catalog": "全量清单.html",
        "site": "双轨总览.html",
        "board": "任务看板.html",
        "source": "项目源码.html",
    },
}


def _merge(base: dict, over: dict) -> dict:
    """深合并：config.json 只需要写跟默认值不同的键。"""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: Path | None = None) -> dict:
    p = path or CONFIG_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except json.JSONDecodeError as e:
        # 配置写坏时不要静默回落到默认值——那样页面上会出现别人的名字，还查不出原因
        raise SystemExit("config.json 不是合法 JSON（第 %d 行）：%s" % (e.lineno, e.msg))
    return _merge(DEFAULTS, raw)


CFG = load()


def get(key: str, default=None):
    """点号取键：get('bilibili.mid')。"""
    cur = CFG
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def full_title() -> str:
    """「账号名 系列名」——页面上所有主标题的前半段。"""
    return ("%s %s" % (CFG["brand"], CFG["series"])).strip()


# 平台在页面上要印成中文：「B站原片」不是「bilibili原片」。
# 换源之后这几个字全站跟着变——写死的话，接抖音的号会在按钮上印着 B站。
_PLATFORM = {"bilibili": "B站", "douyin": "抖音"}


def platform() -> str:
    """当前数据源的中文名；不认识的源退成「原平台」。"""
    name = (CFG.get("source") or "").strip()
    return _PLATFORM.get(name, "原平台")
