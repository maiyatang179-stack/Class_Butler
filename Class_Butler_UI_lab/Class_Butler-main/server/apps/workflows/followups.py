"""跟进提醒：手动催办与到点提醒的私聊投递（第 7 批）。

手动催办 30 分钟节流，批次从 1 起；到点提醒按版本一次性投递，
批次固定为 0。投递沿用 direct_messages.notify_students 的幂等键。
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Max, OuterRef, Subquery
from django.utils import timezone

from apps.chat.models import DirectMessage
from apps.notices.models import Notice, NoticeRevision
from apps.workflows.direct_messages import _format_local, _prefix, notify_students
from apps.workflows.notice_templates import time_label

REMIND_INTERVAL = timedelta(minutes=30)


class RemindError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def remind_text(notice) -> str:
    """催办/到点提醒文案：标题 + time_label 时间。"""
    revision = NoticeRevision.objects.get(notice=notice, revision=notice.current_revision)
    parts = [f"提醒：{revision.title}还没完成"]
    if revision.due_at is not None:
        local = _format_local(revision.due_at, notice.classroom.timezone)
        parts.append(f"{time_label(notice.template)} {local}")
    return f"{_prefix(notice)}{'，'.join(parts)}。"


def remind_notice(notice, actor: str, actor_user, now=None) -> int:
    """手动催办：设 nudged_at 并给未完成学生发 kind=remind 私聊。

    同一条通知 30 分钟内只能催办一次（含到点提醒，以最近一次
    nudged_at 判断），太频繁抛 RemindError。返回本次私聊发送人数。
    """
    now = now or timezone.now()
    with transaction.atomic():
        locked = Notice.objects.select_for_update().get(pk=notice.pk)
        if locked.status != Notice.STATUS_ACTIVE:
            raise RemindError(409, "通知已取消或归档，无法催办")
        latest_nudged = (
            locked.assignment_set.filter(nudged_at__isnull=False)
            .order_by("-nudged_at").values_list("nudged_at", flat=True).first()
        )
        if latest_nudged is not None and now - latest_nudged < REMIND_INTERVAL:
            raise RemindError(429, "刚催办过，请 30 分钟后再试")
        max_batch = (
            DirectMessage.objects.filter(
                notice=locked, kind="remind", notice_revision=locked.current_revision
            ).aggregate(value=Max("batch"))["value"]
        )
        batch = (max_batch or 0) + 1
        locked.assignment_set.filter(
            done_at__isnull=True, revoked_at__isnull=True
        ).update(nudged_at=now)
        report = notify_students(
            notice=locked, kind="remind", text=remind_text(locked), batch=batch
        )
        return report.sent


def send_due_reminders(now=None) -> int:
    """到点提醒：active 通知当前版本 remind_at 已到且未发过 batch=0 的，投递一次。

    修订导致版本号变化后，新版本没有 batch=0 记录，会重新发。
    返回本次发送私聊条数。
    """
    now = now or timezone.now()
    sent_total = 0
    current_revision = NoticeRevision.objects.filter(
        notice_id=OuterRef("pk"), revision=OuterRef("current_revision")
    )
    active_notices = Notice.objects.filter(status=Notice.STATUS_ACTIVE).annotate(
        current_remind_at=Subquery(current_revision.values("remind_at")[:1]),
        current_due_at=Subquery(current_revision.values("due_at")[:1]),
    ).filter(current_remind_at__lte=now, current_due_at__gt=now)
    for notice in active_notices:
        with transaction.atomic():
            locked = Notice.objects.select_for_update().get(pk=notice.pk)
            if locked.status != Notice.STATUS_ACTIVE:
                continue
            current = locked.noticerevision_set.filter(revision=locked.current_revision).first()
            if (
                current is None or current.remind_at is None or current.remind_at > now
                or current.due_at is None or current.due_at <= now
            ):
                continue
            already = DirectMessage.objects.filter(
                notice=locked, kind="remind", notice_revision=locked.current_revision, batch=0
            ).exists()
            if already:
                continue
            locked.assignment_set.filter(
                done_at__isnull=True, revoked_at__isnull=True
            ).update(nudged_at=now)
            report = notify_students(
                notice=locked, kind="remind", text=remind_text(locked), batch=0
            )
            sent_total += report.sent
    return sent_total
