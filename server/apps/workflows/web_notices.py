"""网站待办与通知快照查询：个人任务与当前修订的只读视图。

第 5A 批起发布入口移至助手对话窗口（assistant_flow），
群聊 @班务助手 的解析预览逻辑已随之移除。
第 5B 批新增学委代发的老师提醒查询与"知道了"写入（入口层只调用）。
"""

from django.db.models import F, JSONField, OuterRef, Subquery
from django.utils import timezone

from apps.notices.models import Assignment, Notice, NoticeRevision
from apps.roster.models import Membership


def personal(user):
    rooms = Membership.objects.filter(student__web_user=user, active=True).values("classroom_id")
    return Assignment.objects.filter(student__web_user=user, classroom_id__in=rooms, revoked_at__isnull=True)


def with_revision(rows):
    rev = NoticeRevision.objects.filter(notice_id=OuterRef("notice_id"), revision=OuterRef("notice__current_revision"))
    return rows.annotate(title=Subquery(rev.values("title")[:1]), due=Subquery(rev.values("due_at")[:1]),
                         reminder=Subquery(rev.values("remind_at")[:1]),
                         details=Subquery(rev.values("details")[:1], output_field=JSONField()))


def current_revisions(notice_ids):
    return {r.notice_id: r for r in NoticeRevision.objects.filter(
        notice_id__in=notice_ids, revision=F("notice__current_revision"))}


def on_behalf_notices(user):
    """学委代发的未知晓提醒：只有被代发的老师能看到（5B REQ-A-05）。"""
    notices = Notice.objects.filter(
        on_behalf_of=user, teacher_seen_at__isnull=True, status=Notice.STATUS_ACTIVE,
    ).select_related("classroom", "published_by").order_by("-created_at")
    revisions = current_revisions([n.pk for n in notices])
    rows = []
    for notice in notices:
        revision = revisions.get(notice.pk)
        if revision is None:
            continue
        notice.current_title = revision.title
        notice.publisher_name = (notice.published_by.get_full_name()
                                 or notice.published_by.username) if notice.published_by else ""
        rows.append(notice)
    return rows


def ack_teacher_notice(user, notice_id) -> bool:
    """被代发老师点"知道了"：写 teacher_seen_at；只有本尊生效。"""
    updated = Notice.objects.filter(
        pk=notice_id, on_behalf_of=user, teacher_seen_at__isnull=True
    ).update(teacher_seen_at=timezone.now())
    return bool(updated)
