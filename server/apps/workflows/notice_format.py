"""通知排版（第 15 批）：纯函数，不访问数据库。

老师常把整篇通知粘贴进来：带 \\r\\n、行首大段空格、连续空行。这里负责
- 判断是不是“长通知”（多行且超过 40 字，或一整段超过 150 字）；
- 把原文整理成干净的正文：统一换行、去掉每行首尾空白、连续空行只留一行；
- 规则识别时从长通知里取一个短标题（不开深度思考也不会把整段当标题）。
正文只做排版，不改写、不删减内容。
"""

import re

LONG_TEXT_CHARS = 40
SINGLE_LINE_LONG_CHARS = 150
TITLE_MAX = 30

_SPACES_RE = re.compile(r"[ \t　\xa0]{2,}")
_MENTION_RE = re.compile(r"^@\S+(\s+|$)")
_HEAD_RE = re.compile(r"^(紧急)?(重要通知|通知|公告|提醒)\s*([:：]\s*|$)")
_GREETING_RE = re.compile(r"^(各位|亲爱的|同学们|大家好|Hi|hi|您好|你好)")
_SENTENCE_END = "。！!；;？?"


def is_long_text(text: str) -> bool:
    """多行且超过 40 字，或一整段超过 150 字，才算粘贴来的长通知。

    一行的普通通知（哪怕六七十字）仍按原来的规则取标题，只是标题截到 30 字。
    """
    stripped = (text or "").strip()
    multi_line = "\n" in stripped or "\r" in stripped
    return (multi_line and len(stripped) > LONG_TEXT_CHARS) or len(stripped) > SINGLE_LINE_LONG_CHARS


def normalize_body(text: str) -> str:
    """整理排版：统一换行、去每行首尾空白、连续空白压成一个空格、连续空行只留一行。"""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    for raw in lines:
        line = _SPACES_RE.sub(" ", raw.strip())
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(line)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def clip_title(line: str) -> str:
    """标题最长 30 字：优先在句号等处断开，否则截断加省略号。"""
    return _clip(line)


def _clip(line: str) -> str:
    line = line.strip(" ，,。：:；;、")
    if len(line) <= TITLE_MAX:
        return line
    for index, char in enumerate(line[:TITLE_MAX]):
        if char in _SENTENCE_END and index >= 6:
            return line[:index]
    return line[: TITLE_MAX - 1] + "…"


def short_title(text: str) -> str:
    """从长通知里取标题：跳过“@所有人”、单独的“通知：”和问候语，取第一句有内容的话。"""
    candidates = []
    for raw in normalize_body(text).split("\n"):
        line = _MENTION_RE.sub("", raw.strip())
        line = _HEAD_RE.sub("", line).strip()
        if len(line) < 2:
            continue
        candidates.append(line)
    for line in candidates:
        if not _GREETING_RE.match(line):
            return _clip(line)
    return _clip(candidates[0]) if candidates else ""
