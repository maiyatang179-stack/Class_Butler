"""管理页面的班级查询入口。

get_authorized_class 仅供管理页面（名册、通知管理等）使用：只允许
管理员、本班老师、本班学委（managed_class_ids 内的班级），学生与
外班老师一律 404。面向学生的页面（群聊、长期分组、我的班级）用
visible_rooms 或 permissions.can_view_class。

D-1：本班老师查询（学委代发用）也统一放在这里。
"""

from django.core.exceptions import ValidationError
from django.http import Http404

from apps.roster.models import ClassRole, Classroom
from apps.roster.permissions import managed_class_ids


def get_authorized_class(user, class_id) -> Classroom:
    try:
        classroom = Classroom.objects.get(pk=class_id)
    except (Classroom.DoesNotExist, ValueError, TypeError, ValidationError) as e:
        raise Http404 from e
    if classroom.pk not in managed_class_ids(user):
        raise Http404
    return classroom


def list_authorized_classes(user):
    return Classroom.objects.filter(id__in=managed_class_ids(user)).order_by("name")


def class_teachers(classroom) -> list:
    """本班老师用户列表（ClassRole role=teacher，D-1：供学委代发使用）。"""
    return [
        role.web_user
        for role in ClassRole.objects.filter(
            classroom=classroom, role=ClassRole.ROLE_TEACHER
        ).select_related("web_user")
    ]

def active_class_plan(classroom):
    """当前生效的长期小组方案（scope=class 且 active），没有返回 None。"""
    from apps.roster.models import TeamPlan

    return TeamPlan.objects.filter(classroom=classroom, scope="class", active=True).first()


def team_of(membership, plan):
    """该成员在方案里所在的小组（Team），没分组返回 None。"""
    from apps.roster.models import TeamMember

    row = (
        TeamMember.objects.filter(plan=plan, membership=membership)
        .select_related("team")
        .first()
    )
    return row.team if row is not None else None


def unassigned_members(plan):
    """方案里还没分组的学生（本班 active Membership 且无 TeamMember 行）。"""
    from apps.roster.models import Membership, TeamMember

    return Membership.objects.filter(
        classroom=plan.classroom, active=True
    ).exclude(
        pk__in=TeamMember.objects.filter(plan=plan).values("membership")
    ).select_related("student")
