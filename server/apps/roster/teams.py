"""长期小组业务逻辑（6A）：新建方案、调整分组、结束方案、学生加入。

统一入口 change_teams：锁班级行后按 action 分发；管理动作（create/
assign/close）只允许老师与管理员，学委只读在 Http404 处拦截。
6B：临时组队（scope=notice）的建方案、学生加入、随机补齐。
"""

import math
import random
import re

from django.db import transaction
from django.db.models import Count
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
    """保存成员分配：只处理表单里实际出现的 student_<id> 字段。

    表单里没出现的同学保持原分组不动（部分表单只列未分组同学）；
    字段存在但值为空（选了“暂不分组”）时才移出小组。
    """
    plan = _active_plan(room, str(data.get("plan_id", "")))
    teams = {team.name: team for team in Team.objects.filter(plan=plan)}
    members = Membership.objects.filter(classroom=room, active=True).select_related("student")
    for member in members:
        key = f"student_{member.student_id}"
        if key not in data:
            continue
        name = data.get(key) or ""
        if name and name not in teams:
            raise ValueError("小组名称无效。")
        if name:
            TeamMember.objects.update_or_create(
                plan=plan, membership=member, defaults={"team": teams[name]}
            )
        else:
            TeamMember.objects.filter(plan=plan, membership=member).delete()


_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_NUM_CHARS = "".join(_CN_DIGITS) + "十"


def _cn_number_value(text: str) -> int | None:
    """中文数字串转数值（支持一至九十九）；不是中文数字返回 None。"""
    if not text or any(ch not in _CN_NUM_CHARS for ch in text):
        return None
    if "十" in text:
        parts = text.split("十")
        if len(parts) != 2 or (parts[0] and parts[0] not in _CN_DIGITS):
            return None
        tens = _CN_DIGITS.get(parts[0], 1) if parts[0] else 1
        ones = _CN_DIGITS.get(parts[1], 0) if parts[1] else 0
        if parts[1] and parts[1] not in _CN_DIGITS:
            return None
        return tens * 10 + ones
    if len(text) == 1:
        return _CN_DIGITS.get(text)
    return None


def _natural_name_key(name: str) -> tuple:
    """组名自然排序键：阿拉伯数字与中文数字段按数值比较。

    “第2组”排在“第10组”前，“第一组/第二组/第三组”按一二三数值序，
    避免中文码点序（一<三<二）造成的错乱。
    """
    key = []
    for part in re.split(r"(\d+|[" + _CN_NUM_CHARS + r"]+)", name):
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
            continue
        value = _cn_number_value(part)
        if value is not None:
            key.append((0, value))
        else:
            key.append((1, part))
    return tuple(key)


def ordered_teams(teams) -> list:
    """小组显示顺序：按 Team.sort，sort 相同时按组名自然序。

    旧数据迁移或名册导入可能产生与组名矛盾的 sort（如“第三组”
    sort=1、“第二组”sort=2）；此时按组名自然序兜底，保证页面顺序
    符合直觉。正常数据（sort 与组名顺序一致）不受影响。
    """
    teams = list(teams)
    by_sort = sorted(teams, key=lambda t: (t.sort, _natural_name_key(t.name), t.pk))
    by_name = sorted(teams, key=lambda t: (_natural_name_key(t.name), t.pk))
    if [t.pk for t in by_sort] != [t.pk for t in by_name]:
        return by_name
    return by_sort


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

def create_temp_plan(classroom, title, team_size, mode, join_deadline=None) -> TeamPlan:
    """6B：为一条通知创建临时组队方案（scope=notice）。

    组数 = ceil(本班 active 人数 / team_size)，组名依次为“第1组”“第2组”……。
    """
    if mode not in (TeamPlan.MODE_SELF, TeamPlan.MODE_RANDOM):
        raise ValueError("临时组队方式无效。")
    if not isinstance(team_size, int) or isinstance(team_size, bool) or team_size < 1:
        raise ValueError("每组人数应为正整数。")
    member_count = Membership.objects.filter(classroom=classroom, active=True).count()
    team_count = math.ceil(member_count / team_size) if member_count else 0
    plan = TeamPlan.objects.create(
        classroom=classroom,
        scope=TeamPlan.SCOPE_NOTICE,
        title=title,
        mode=mode,
        active=True,
        team_size=team_size,
        join_deadline=join_deadline,
    )
    Team.objects.bulk_create(
        [Team(plan=plan, name=f"第{index}组", sort=index - 1) for index in range(1, team_count + 1)]
    )
    return plan


def join_temp_team(user, plan, team_name) -> None:
    """6B：学生加入临时组队的小组。

    只能在学生自选模式、组队截止时间之前、且该组没满时加入。
    F-1：事务内先锁方案行再查人数写入，两个学生同时抢最后一个名额
    不会超上限；F-2：方案已结束或不是临时组队方案时拒绝。
    """
    with transaction.atomic():
        plan = TeamPlan.objects.select_for_update().get(pk=plan.pk)
        if not plan.active:
            raise ValueError("组队已结束。")
        if plan.scope != TeamPlan.SCOPE_NOTICE:
            raise ValueError("这不是临时组队方案，不能在这里加入。")
        if plan.mode != TeamPlan.MODE_SELF:
            raise ValueError("本次组队由系统分配，不能自选。")
        if plan.join_deadline is not None and timezone.now() > plan.join_deadline:
            raise ValueError("组队时间已截止，不能再加入。")
        member = Membership.objects.filter(
            classroom=plan.classroom, student__web_user=user, active=True
        ).first()
        if member is None:
            raise Http404
        team = Team.objects.filter(plan=plan, name=team_name).first()
        if team is None:
            raise ValueError("请选择本次组队中的小组。")
        if plan.team_size is not None and (
            TeamMember.objects.filter(team=team).exclude(membership=member).count() >= plan.team_size
        ):
            raise ValueError("这个小组已经满了，请选别的组。")
        TeamMember.objects.update_or_create(plan=plan, membership=member, defaults={"team": team})


def random_fill(plan) -> int:
    """6B：把还没分组的人随机放进没满的组，优先放人最少的组。

    返回本次补齐的人数。F-1：事务内先锁方案行，防止并发加入与
    补齐同时写人导致超上限。
    """
    with transaction.atomic():
        plan = TeamPlan.objects.select_for_update().get(pk=plan.pk)
        unassigned = list(
            Membership.objects.filter(classroom=plan.classroom, active=True)
            .exclude(pk__in=TeamMember.objects.filter(plan=plan).values("membership"))
        )
        random.shuffle(unassigned)
        filled = 0
        for member in unassigned:
            teams = Team.objects.filter(plan=plan).annotate(member_count=Count("teammember"))
            if plan.team_size is not None:
                teams = teams.filter(member_count__lt=plan.team_size)
            team = teams.order_by("member_count", "sort", "pk").first()
            if team is None:
                break
            TeamMember.objects.create(plan=plan, team=team, membership=member)
            filled += 1
        return filled
