"""发布事务：验证授权与收件人，同事务写通知、快照、任务与审计。"""

from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction

from apps.notices.models import Assignment, Notice, NoticeRevision
from apps.roster.models import AuditEvent, Classroom, Membership, Team, TeamMember, TeamPlan
from apps.roster.permissions import can_publish
from apps.workflows.direct_messages import notify_students


class PublishError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class PublishItem:
    title: str
    audience_type: str
    audience_label: str
    due_at: object
    remind_before_minutes: int | None
    evidence: str
    location: str | None = None


def publish_notice(*, classroom: Classroom, author, item: PublishItem,
                   template: str = "other", details: dict | None = None,
                   on_behalf_of=None, notice_team_plan=None) -> Notice:
    """网站发布入口：author 为登录用户，按用户×班级双重校验授权。

    template 与 details 来自助手对话窗口：模板类型与地点、材料、链接等
    明细一并写入通知与快照，供私聊文案和群聊卡片展示。
    on_behalf_of 为学委代发场景中被代发的老师（5B）：published_by 记
    实际发布人，on_behalf_of 记代哪位老师，旧调用不传均为空。
    notice_team_plan 为这条通知关联的组队方案（6B）：临时组队方案或
    长期小组方案，写入 Notice.team_plan，供学生选组与老师补齐使用。
    """
    with transaction.atomic():
        classroom = Classroom.objects.select_for_update().get(pk=classroom.pk)

        if not can_publish(author, classroom):
            raise PublishError("PUBLISH_FORBIDDEN", "发布人未在本班授权名单")

        team_plan = TeamPlan.objects.filter(
            classroom=classroom, scope="class", active=True
        ).first()
        memberships = Membership.objects.filter(classroom=classroom, active=True).select_related("student")
        if item.audience_type == "group":
            team = (
                Team.objects.filter(plan=team_plan, name=item.audience_label).first()
                if team_plan is not None
                else None
            )
            if team is None:
                raise PublishError("INVALID_AUDIENCE", "本班未找到该小组")
            memberships = memberships.filter(
                pk__in=TeamMember.objects.filter(team=team).values("membership_id")
            )
            if not memberships.exists():
                raise PublishError("INVALID_AUDIENCE", "本班未找到该小组")
        memberships = list(memberships)
        # E-4：只要有 active 方案，就把每个人在方案里的组名写进快照与任务，
        # 不论发给全班还是某个小组
        team_names = {}
        if team_plan is not None:
            team_names = {
                row.membership_id: row.team.name
                for row in TeamMember.objects.filter(
                    plan=team_plan, membership_id__in=[m.pk for m in memberships]
                ).select_related("team")
            }

        classroom.next_seq += 1
        classroom.save(update_fields=["next_seq"])
        short_code = f"{classroom.short_prefix}-{classroom.next_seq:03d}"

        notice = Notice.objects.create(
            classroom=classroom,
            short_code=short_code,
            status=Notice.STATUS_ACTIVE,
            template=template,
            current_revision=1,
            created_by=author.username,
            published_by=author,
            on_behalf_of=on_behalf_of,
            team_plan=notice_team_plan,
        )
        remind_at = None
        if item.remind_before_minutes:
            remind_at = item.due_at - timedelta(minutes=item.remind_before_minutes)
        details = dict(details or {})
        if item.location:
            details.setdefault("location", item.location)
        NoticeRevision.objects.create(
            notice=notice,
            revision=1,
            title=item.title,
            source_excerpt=item.evidence,
            due_at=item.due_at,
            remind_at=remind_at,
            details=details,
            team_plan=team_plan if item.audience_type == "group" else None,
            audience_label=item.audience_label,
            audience_snapshot=[
                {"student_id": str(m.student_id), "student_no": m.student.student_no,
                 "group_key": team_names.get(m.pk, "")}
                for m in memberships
            ],
        )

        Assignment.objects.bulk_create(
            Assignment(
                notice=notice,
                student=m.student,
                classroom=classroom,
                target_group_at_publish=team_names.get(m.pk, ""),
            )
            for m in memberships
        )

        report = notify_students(notice=notice, kind="new")

        AuditEvent.objects.create(
            actor=author.username,
            classroom=classroom,
            action="notice.publish",
            object_ref=short_code,
            summary=f"发布「{item.title}」，应收 {len(memberships)} 人，"
            f"私聊已发 {report.sent} 人、{report.skipped} 人无账号",
        )
    return notice
