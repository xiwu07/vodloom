# -*- coding: utf-8 -*-
"""语气词 / 问候语纠正规则。

与 terms_rules.py 分开存放，原因不是技术，是审阅习惯：
打招呼的错法（Hi 写成「嗨」）和专有名词的错法混在一张表里，
一条一条看的时候很容易放过真正危险的那条。拆开各自看，心里有数。

这里**默认是空的**。greetings 的规则比专名规则更难猜——因为「嗨」在中文里
本来就是语气词，不是每个「嗨」都要改成 Hi。

三档：

  RULES     已确认、参与自动纠正
  PENDING   待指认，不参与纠正（避免猜）
  PROTECTED 明确保护、永不替换的正常词

**攒法**：先统计 `嗨` / `哈` 单独出现的次数，再抽 30 条看上下文。
如果这个号的开场白确实是英文 Hi，那「嗨 + 某个昵称」这种槽位才是该改的；
「聊嗨了」「哈哈哈」一律进 PROTECTED。

一条经验：`RULES` 里放短词是灾难。「嗨 → Hi」这种规则一进去，
「嗨家人们」会变成「Hi 家人们」（对），「嗨呀」会变成「Hi 呀」（错）。
所以这个库里只放**带后缀的短语**，不放单字。
"""
import re

RULES = {
    # 示例格式：
    #   "错写的打招呼": "正确写法",
    #
    #   "嗨晚上": "Hi 晚上",
    #   "哈晚上": "Hi 晚上",
}

# 待确认，暂不生效。确认一条就往 RULES 里挪一条。
PENDING = {}

# 绝不能被上面规则误伤的正常词，仅供审查与回归测试。
PROTECTED = ()


def apply(text: str) -> str:
    """按长度降序替换。

    和 terms_rules.apply 一样的道理：长短语先命中，短规则不会把长词截断。
    """
    if not text:
        return text
    for a, b in sorted(RULES.items(), key=lambda kv: -len(kv[0])):
        if a in text:
            text = text.replace(a, b)
    return text


def self_check() -> list:
    """回归测试：确认保护词不会被改坏。"""
    bad = []
    for w in PROTECTED:
        if apply(w) != w:
            bad.append((w, apply(w)))
    return bad
