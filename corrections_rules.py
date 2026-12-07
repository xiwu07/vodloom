# -*- coding: utf-8 -*-
"""统一入口：聚合两个错词规则库，供历史批量纠正与新转写内联纠正共用。

分库原因（用户要求）：语气词 / 问候语 与 其他错词性质不同，各放一个库，
方便单独审阅、单独启停、单独补充。

  greetings_rules.py   语气词、打招呼（Hi / Hello / Hi + 昵称）
  terms_rules.py       游戏名、礼物名、专有名词、同音错字

本模块只做聚合，不自己定义规则，避免「两边规则不一致」。
"""
from greetings_rules import RULES as GREETING_RULES, PENDING, PROTECTED
from terms_rules import RULES as TERM_RULES, CONTEXTUAL, KEEP, KNOWN_LOSS

# 合并后按长度降序：长规则先替换，避免短规则把长词截掉
RULES = dict(GREETING_RULES)
RULES.update(TERM_RULES)
RULES.update(CONTEXTUAL)
_ORDER = sorted(RULES.items(), key=lambda kv: -len(kv[0]))


def apply(text: str) -> str:
    """对一段文本应用全部已确认的纠正规则。"""
    if not text:
        return text
    for a, b in _ORDER:
        if a in text:
            text = text.replace(a, b)
    return text


def apply_rows(rows):
    """对 [{start,end,text}, ...] 就地纠正 text。"""
    for r in rows:
        r["text"] = apply(r.get("text", ""))
    return rows


def self_check():
    """回归测试：两个库的保护词都不能被改坏。"""
    from greetings_rules import self_check as g
    from terms_rules import self_check as t
    return g() + t()


# whisper 在静音段、片边界、片尾会自动"补"一句频道套话，不是人说的话。
# 这些片段在任何真实对话里都不会出现，所以按子串判定即可，不需要上下文。
# 只做展示层过滤：源文件保持原样，方便回查，也避免动 srt 的时间轴。
NOISE = ("请不吝点赞", "明镜与点点", "字幕由", "字幕志愿者",
         "Amara.org", "MING PAO CANADA", "优优独播剧场", "小雅直播")


def is_noise(text: str) -> bool:
    return any(k in (text or "") for k in NOISE)


def drop_noise(rows):
    """从 [{start,text}, ...] 里去掉幻觉片段。"""
    return [r for r in rows if not is_noise(r.get("text"))]


if __name__ == "__main__":
    print("规则总数 %d（问候 %d / 其他 %d / 上下文 %d）"
          % (len(RULES), len(GREETING_RULES), len(TERM_RULES), len(CONTEXTUAL)))
    bad = self_check()
    print("保护词回归测试:", "全部通过" if not bad else bad)
    demo = "Hi 晚上好，谢谢无锡的灯牌，我在打无畏7月，的粉牌收到了"
    print("示例:", demo, "→", apply(demo))
