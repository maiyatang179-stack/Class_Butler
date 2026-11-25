"""班务助手私聊投递：发布、修改、取消通知时给相关学生发站内私聊。

投递函数自身不开事务，必须由调用方（发布/修订/取消三个编排入口）在
同一事务内调用，保证业务写入与私聊投递原子生效。
"""

from dataclasses import dataclass
from zoneinfo import ZoneInfo

from apps.chat.models import DirectMessage
from apps.notices.models import NoticeRevision
from apps.workflows.notice_templates import time_label


@dataclass
class DeliveryReport:
    sent: int
    skipped: int


def _format_local(dt, tz_name: str) -> str:
    local = dt.astimezone(ZoneInfo(tz_name))
    return f"{local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d}"


def _prefix(notice) -> str:
    return f"【{notice.classroom.name}｜{notice.short_code}】"


def _display_name(user) -> str:
    if user is None:
        return ""
    return (user.get_full_name() or user.username).strip()


def publish_by_text(notice) -> str:
    """发布身份文案：代发写“陈学委代林老师发布”，本人发布写“林老师发布”。"""
    author = notice.published_by
    teacher = notice.on_behalf_of
    if author is None:
        return ""
    if teacher is not None and teacher.pk != author.pk:
        return f"{_display_name(author)}代{_display_name(teacher)}发布"
    return f"{_display_name(author)}发布"


def _revision_text(notice) -> str:
    revision = NoticeRevision.objects.get(notice=notice, revision=notice.current_revision)
    parts = []
    if revision.due_at is None:
        parts.append(f"{revision.title}。")
    else:
        local = _format_local(revision.due_at, notice.classroom.timezone)
        parts.append(f"{revision.title}，{time_label(notice.template)} {local}。")
    details = revision.details or {}
    if details.get("location"):
        parts.append(f"地点：{details['location']}")
    if details.get("materials"):
        parts.append(f"需带：{details['materials']}")
    if details.get("link"):
        parts.append(f"链接：{details['link']}")
    if details.get("submit_method"):
        parts.append(f"提交方式：{details['submit_method']}")
    by_text = publish_by_text(notice)
    if by_text:
        parts.append(by_text)
    return "\n".join(parts)


def render_notice_text(notice) -> str:
    return f"{_prefix(notice)}{_revision_text(notice)}"


def render_change_text(notice) -> str | None:
    """生成 change 文案；标题与截止时间均未变化时返回 None，调用方应跳过投递。"""
    new = NoticeRevision.objects.get(notice=notice, revision=notice.current_revision)
    old = NoticeRevision.objects.get(notice=notice, revision=notice.current_revision - 1)
    parts = []
    if new.title != old.title:
        parts.append(f"事项改为「{new.title}」")
    if new.due_at != old.due_at:
        local = _format_local(new.due_at, notice.classroom.timezone)
        parts.append(f"截止时间改为 {local}")
    if not parts:
        return None
    return f"{_prefix(notice)}通知已修改：" + "；".join(parts) + "。"


def render_cancel_text(notice) -> str:
    return f"{_prefix(notice)}通知已取消，不用再处理。"


_KIND_TEXT = {
    "new": render_notice_text,
    "change": render_change_text,
    "cancel": render_cancel_text,
}


def notify_students(*, notice, kind: str, text: str | None = None, batch: int = 0, assignment_ids=None) -> DeliveryReport:
    """给该通知所有未撤销任务的学生各发一条私聊。

    kind 为 change、cancel 或 remind 时只投递尚未完成（done_at 为空）的学生；
    没有网站账号（student.web_user 为空）的学生被跳过并计数；
    幂等键为 (assignment, kind, notice_revision, batch)，重复调用不会重复发送。
    batch 为第 7 批新增的批次号：0 留给到点提醒，手动催办从 1 起。
    """
    assignments = notice.assignment_set.filter(revoked_at__isnull=True).select_related("student__web_user")
    if assignment_ids is not None:
        assignments = assignments.filter(pk__in=assignment_ids)
    if kind in ("change", "cancel", "remind"):
        assignments = assignments.filter(done_at__isnull=True)
    rendered = text if text is not None else _KIND_TEXT[kind](notice)
    notice_revision = notice.current_revision
    sent = 0
    skipped = 0
    for assignment in assignments:
        web_user = assignment.student.web_user
        if web_user is None:
            skipped += 1
            continue
        _, created = DirectMessage.objects.get_or_create(
            assignment=assignment,
            kind=kind,
            notice_revision=notice_revision,
            batch=batch,
            defaults={
                "recipient": web_user,
                "classroom": notice.classroom,
                "notice": notice,
                "text": rendered,
            },
        )
        if created:
            sent += 1
    return DeliveryReport(sent=sent, skipped=skipped)
