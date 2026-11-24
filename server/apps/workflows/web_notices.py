"""网站待办与通知快照查询：个人任务与当前修订的只读视图。

第 5A 批起发布入口移至助手对话窗口（assistant_flow），
群聊 @班务助手 的解析预览逻辑已随之移除。
"""

from django.db.models import F, OuterRef, Subquery

from apps.notices.models import Assignment, NoticeRevision
from apps.roster.models import Membership


def personal(user):
    rooms = Membership.objects.filter(student__web_user=user, active=True).values("classroom_id")
    return Assignment.objects.filter(student__web_user=user, classroom_id__in=rooms, revoked_at__isnull=True)


def with_revision(rows):
    rev = NoticeRevision.objects.filter(notice_id=OuterRef("notice_id"), revision=OuterRef("notice__current_revision"))
    return rows.annotate(title=Subquery(rev.values("title")[:1]), due=Subquery(rev.values("due_at")[:1]),
                         reminder=Subquery(rev.values("remind_at")[:1]))


def current_revisions(notice_ids):
    return {r.notice_id: r for r in NoticeRevision.objects.filter(
        notice_id__in=notice_ids, revision=F("notice__current_revision"))}
