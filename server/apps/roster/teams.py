"""长期小组业务逻辑（6A）：新建方案、调整分组、结束方案、学生加入。

统一入口 change_teams：锁班级行后按 action 分发；管理动作（create/
assign/close）只允许老师与管理员，学委只读在 Http404 处拦截。
"""

from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.roster.models import Classroom, Membership, Team, TeamMember, TeamPlan
from apps.roster.permissions import can_manage_class


@transaction.atomic
def change_teams(user, classroom_id, data) -> None:
    room = Classroom.objects.select_for_update().get(pk=classroom_id)
    manager = can_manage_class(user, room)
    action = data.get("action")
    if action in ("create", "assign", "close") and not manager:
        raise Http404
    if action == "create":
        create_plan(room, data)
    elif action == "assign":
        assign_members(room, data)
    elif action == "close":
        close_plan(room, data)
    elif action == "join":
        join_team(user, room, data)
    else:
        raise ValueError("操作无效。")


def _active_plan(room, plan_key: str) -> TeamPlan:
    if not plan_key.isdecimal():
        raise ValueError("请刷新分组页面后再操作。")
    plan = TeamPlan.objects.filter(
        classroom=room, scope="class", active=True, pk=plan_key
    ).first()
    if plan is None:
        raise ValueError("方案已结束或已变更，请刷新后重试。")
    return plan


def create_plan(room, data) -> None:
    if TeamPlan.objects.filter(classroom=room, scope="class", active=True).exists():
        raise ValueError("请先结束当前方案，再发起新的方案。")
    names = [n.strip() for n in data.get("names", "").splitlines() if n.strip()]
    title = data.get("title", "").strip()
    if (
        not title or len(title) > 100
        or not 1 <= len(names) <= 50
        or any(len(n) > 64 for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("请填写方案名称和 1 至 50 个不重复的小组名称，每行一个，每组名称最多 64 字。")
    if data.get("mode") not in ("self", "fixed"):
        raise ValueError("请选择分组方式。")
    plan = TeamPlan.objects.create(classroom=room, title=title, mode=data["mode"])
    Team.objects.bulk_create(
        [Team(plan=plan, name=name, sort=index) for index, name in enumerate(names)]
    )


def assign_members(room, data) -> None:
    plan = _active_plan(room, str(data.get("plan_id", "")))
    teams = {team.name: team for team in Team.objects.filter(plan=plan)}
    members = Membership.objects.filter(classroom=room, active=True).select_related("student")
    for member in members:
        name = data.get(f"student_{member.student_id}", "")
        if name and name not in teams:
            raise ValueError("小组名称无效。")
        if name:
            TeamMember.objects.update_or_create(
                plan=plan, membership=member, defaults={"team": teams[name]}
            )
        else:
            TeamMember.objects.filter(plan=plan, membership=member).delete()


def close_plan(room, data) -> None:
    plan = _active_plan(room, str(data.get("plan_id", "")))
    plan.active = False
    plan.closed_at = timezone.now()
    plan.save(update_fields=["active", "closed_at"])


def join_team(user, room, data) -> None:
    plan = _active_plan(room, str(data.get("plan_id", "")))
    if plan.mode != "self":
        raise ValueError("本次分组由老师指定，不能自选。")
    member = Membership.objects.filter(
        classroom=room, student__web_user=user, active=True
    ).first()
    if member is None:
        raise Http404
    name = data.get("group_name", "")
    team = Team.objects.filter(plan=plan, name=name).first()
    if team is None:
        raise ValueError("请选择本次方案中的小组。")
    TeamMember.objects.update_or_create(plan=plan, membership=member, defaults={"team": team})
