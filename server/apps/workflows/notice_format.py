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
_LEADING_SYMBOLS_RE = re.compile(r"^[^\w【《“\"(（「『\[]+")  # 行首的 ❗、🕑、⚠️ 等符号
_HEAD_RE = re.compile(r"^(紧急)?(重要通知|通知|公告|提醒)\s*([:：]\s*|$)")
_GREETING_RE = re.compile(r"^(各位|亲爱的|同学们|大家好|Hi|hi|您好|你好)")
_SENTENCE_END = "。！!；;？?"
_DIGITS_RE = re.compile(r"\d+")
_URL_RE = re.compile(r"https?://[^\s，,。；;)）]+")
_CN_DIGITS = "零一二三四五六七八九"
HIGHLIGHT_MAX_LINES = 6
HIGHLIGHT_MAX_CHARS = 60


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
        line = _LEADING_SYMBOLS_RE.sub("", line)
        line = _HEAD_RE.sub("", line).strip()
        if len(line) < 2:
            continue
        candidates.append(line)
    for line in candidates:
        if not _GREETING_RE.match(line):
            return _clip(line)
    return _clip(candidates[0]) if candidates else ""


def _number_in_source(run: str, source: str) -> bool:
    """数字必须作为完整的数出现在原文里（“3”不能借“30”通过）；
    个位数也可以对应原文里紧挨量词的中文数字，如“一分”“三人”。"""
    if re.search(rf"(?<!\d){run}(?!\d)", source):
        return True
    if len(run) == 1:
        return re.search(_CN_DIGITS[int(run)] + "[分人个次名天周位组项点]", source) is not None
    return False


def grounded_highlights(lines, source: str, exclude: tuple[str, ...] = ()) -> list[str]:
    """第 16 批：只保留“有据可查”的要点。

    每行里的数字都要在原文里出现（个位数也可以对应原文里的“一”“二”等），
    链接也必须是原文里的；超长、重复的行丢掉，最多保留 6 行。
    exclude 里的内容（卡片上已经单独显示的地点、链接）出现在某行里时，这行不再重复。
    模型把“周三”写成“星期三”这类改写可以接受，但不能凭空多出日期、人数或链接。
    """
    out: list[str] = []
    for raw in lines or []:
        line = " ".join(str(raw).split()).strip(" ·•-—")
        if not line or len(line) > HIGHLIGHT_MAX_CHARS or line in out:
            continue
        if any(value and value in line for value in exclude):
            continue
        if any(url not in source for url in _URL_RE.findall(line)):
            continue
        digits_ok = all(_number_in_source(run, source) for run in _DIGITS_RE.findall(line))
        if not digits_ok:
            continue
        out.append(line)
        if len(out) >= HIGHLIGHT_MAX_LINES:
            break
    return out
