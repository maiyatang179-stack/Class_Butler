from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.roster.models import ClassRole, Classroom, GroupChoice, GroupPlan, Membership


def can_manage(user, classroom):
    return user.is_superuser or ClassRole.objects.filter(classroom=classroom, web_user=user).exists()


@transaction.atomic
def change_groups(user, classroom_id, data):
    room = Classroom.objects.select_for_update().get(pk=classroom_id)
    manager = can_manage(user, room)
    action = data.get("action")
    if action in ("create", "close", "assign", "lock") and not manager:
        raise Http404
    members = Membership.objects.filter(classroom=room, active=True)
    if action == "create":
        if GroupPlan.objects.filter(classroom=room, active=True).exists():
            raise ValueError("请先结束当前分组，再发起新的分组。")
        names = [n.strip() for n in data.get("names", "").splitlines() if n.strip()]
        title = data.get("title", "").strip()
        if not title or len(title) > 100 or not 1 <= len(names) <= 50 or any(len(n) > 64 for n in names) or len(set(names)) != len(names):
            raise ValueError("请填写方案名称和 1 至 50 个不重复的小组名称，每行一个，每组名称最多 64 字。")
        if data.get("mode") not in ("self", "fixed"):
            raise ValueError("请选择分组方式。")
        GroupPlan.objects.create(classroom=room, title=title, names=names, mode=data["mode"])
        members.update(group_key="")
        return
    plan_key = str(data.get("plan_id", ""))
    if not plan_key.isdecimal():
        raise ValueError("请刷新分组页面后再操作。")
    plan = GroupPlan.objects.filter(classroom=room, active=True, pk=plan_key).first()
    if plan is None:
        raise ValueError("分组已结束或已变更，请刷新后重试。")
    if action == "close":
        plan.active = False
        plan.closed_at = timezone.now()
        plan.save(update_fields=["active", "closed_at"])
        members.update(group_key="")
    elif action == "lock":
        plan.mode = "fixed"
        plan.save(update_fields=["mode"])
    elif action == "assign":
        for member in members:
            name = data.get(f"student_{member.student_id}", "")
            if name and name not in plan.names:
                raise ValueError("小组名称无效。")
            GroupChoice.objects.update_or_create(plan=plan, student=member.student, defaults={"group_name": name})
            member.group_key = name
            member.save(update_fields=["group_key"])
    elif action == "join":
        if plan.mode != "self":
            raise ValueError("本次分组由老师或学委指定。")
        member = members.filter(student__web_user=user).first()
        if member is None:
            raise Http404
        name = data.get("group_name", "")
        if name not in plan.names:
            raise ValueError("请选择本次方案中的小组。")
        GroupChoice.objects.update_or_create(plan=plan, student=member.student, defaults={"group_name": name})
        member.group_key = name
        member.save(update_fields=["group_key"])
    else:
        raise ValueError("操作无效。")
