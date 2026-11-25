"""6B 临时组队：建方案、学生加入、随机补齐的业务规则。"""

from datetime import UTC, datetime, timedelta

import pytest

from apps.roster.models import Membership, Student, Team, TeamMember, TeamPlan
from apps.roster.teams import create_temp_plan, join_temp_team, random_fill

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: _NOW)
    return _NOW


def _student_with_account(django_user_model, classroom, no, name):
    user = django_user_model.objects.create_user(f"temp_{no}", password="pw")
    student = Student.objects.create(student_no=no, name=name, web_user=user)
    return user, Membership.objects.create(classroom=classroom, student=student, active=True)


def test_create_temp_plan_makes_ceil_teams(two_classes, frozen_now):
    """组数 = ceil(本班 active 人数 / team_size)，组名依次为第1组、第2组……。"""
    room = two_classes.class_a
    assert Membership.objects.filter(classroom=room, active=True).count() == 7
    plan = create_temp_plan(room, "交实训报告", 3, "self", _NOW + timedelta(hours=10))
    assert plan.scope == TeamPlan.SCOPE_NOTICE
    assert (plan.mode, plan.team_size) == ("self", 3)
    assert [t.name for t in Team.objects.filter(plan=plan).order_by("sort", "pk")] == [
        "第1组", "第2组", "第3组",
    ], "ceil(7/3)=3 组"

    plan2 = create_temp_plan(room, "整除", 2, "random")
    assert Team.objects.filter(plan=plan2).count() == 4, "ceil(7/2)=4 组"
    assert plan2.join_deadline is None


def test_join_temp_team_full_team_rejected(two_classes, frozen_now, django_user_model):
    """满员（人数 >= team_size）后不能再加入。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "组队", 2, "self", _NOW + timedelta(hours=1))
    u1, _ = _student_with_account(django_user_model, room, "T101", "甲一")
    u2, _ = _student_with_account(django_user_model, room, "T102", "甲二")
    u3, _ = _student_with_account(django_user_model, room, "T103", "甲三")

    join_temp_team(u1, plan, "第1组")
    join_temp_team(u2, plan, "第1组")
    with pytest.raises(ValueError, match="已经满"):
        join_temp_team(u3, plan, "第1组")
    join_temp_team(u3, plan, "第2组")


def test_join_temp_team_deadline_passed_rejected(two_classes, frozen_now, django_user_model, monkeypatch):
    """过了组队截止时间不能加入。"""
    import django.utils.timezone as djtz

    room = two_classes.class_a
    plan = create_temp_plan(room, "组队", 3, "self", _NOW + timedelta(hours=1))
    user, _ = _student_with_account(django_user_model, room, "T201", "乙一")
    join_temp_team(user, plan, "第1组")

    later = _NOW + timedelta(hours=2)
    monkeypatch.setattr(djtz, "now", lambda: later)
    u2, _ = _student_with_account(django_user_model, room, "T202", "乙二")
    with pytest.raises(ValueError, match="截止"):
        join_temp_team(u2, plan, "第2组")


def test_join_temp_team_rejects_random_mode(two_classes, frozen_now, django_user_model):
    """系统随机模式不能自选加入。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "随机", 3, "random")
    user, _ = _student_with_account(django_user_model, room, "T301", "丙一")
    with pytest.raises(ValueError, match="不能自选"):
        join_temp_team(user, plan, "第1组")


def test_random_fill_balances_teams(two_classes, frozen_now):
    """随机补齐后人人都有组，任意两组人数相差不超过 1。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "随机组队", 3, "random")
    filled = random_fill(plan)
    assert filled == 7
    counts = [
        TeamMember.objects.filter(team=t).count()
        for t in Team.objects.filter(plan=plan)
    ]
    assert sum(counts) == 7, "随机补齐后人人都有组"
    assert max(counts) - min(counts) <= 1, "每组人数相差不超过 1"


def test_random_fill_keeps_existing_and_fills_least_first(two_classes, frozen_now, django_user_model):
    """已分组的不动；补齐时优先放人最少的没满的组。"""
    room = two_classes.class_a
    u1, m1 = _student_with_account(django_user_model, room, "T401", "丁一")
    u2, m2 = _student_with_account(django_user_model, room, "T402", "丁二")
    assert Membership.objects.filter(classroom=room, active=True).count() == 9
    plan = create_temp_plan(room, "混合", 4, "self", _NOW + timedelta(hours=1))
    assert Team.objects.filter(plan=plan).count() == 3, "ceil(9/4)=3 组"
    join_temp_team(u1, plan, "第1组")
    join_temp_team(u2, plan, "第2组")

    filled = random_fill(plan)
    assert filled == 7, "9 人中已有 2 人分组，补齐其余 7 人"
    assert TeamMember.objects.filter(plan=plan, membership=m1).first().team.name == "第1组"
    assert TeamMember.objects.filter(plan=plan, membership=m2).first().team.name == "第2组"
    counts = sorted(
        TeamMember.objects.filter(team=t).count() for t in Team.objects.filter(plan=plan)
    )
    assert sum(counts) == 9, "补齐后人人都有组"
    assert max(counts) - min(counts) <= 1

def test_join_temp_team_re_reads_plan_state(two_classes, frozen_now, django_user_model):
    """F-1/F-2：加入前在锁事务里重读方案行——传入的内存对象过期时以数据库为准。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "组队", 3, "self", _NOW + timedelta(hours=1))
    user, _ = _student_with_account(django_user_model, room, "T501", "戊一")
    TeamPlan.objects.filter(pk=plan.pk).update(active=False)
    with pytest.raises(ValueError, match="组队已结束"):
        join_temp_team(user, plan, "第1组")
    assert not TeamMember.objects.filter(plan=plan).exists()


def test_join_temp_team_rejects_class_scope(two_classes, frozen_now, django_user_model):
    """F-2：scope 不是 notice 的方案（长期小组）不能在这里加入。"""
    room = two_classes.class_a
    plan = TeamPlan.objects.create(
        classroom=room, scope="class", title="长期小组", mode="self", active=True, team_size=3
    )
    Team.objects.create(plan=plan, name="第一组", sort=0)
    user, _ = _student_with_account(django_user_model, room, "T502", "戊二")
    with pytest.raises(ValueError, match="临时组队方案"):
        join_temp_team(user, plan, "第一组")


def test_join_temp_team_last_slot_not_oversized(two_classes, frozen_now, django_user_model):
    """F-1：两人抢最后一个名额，后到者被拒，组内人数不超过 team_size。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "抢名额", 1, "self", _NOW + timedelta(hours=1))
    u1, _ = _student_with_account(django_user_model, room, "T503", "己一")
    u2, _ = _student_with_account(django_user_model, room, "T504", "己二")
    join_temp_team(u1, plan, "第1组")
    with pytest.raises(ValueError, match="已经满"):
        join_temp_team(u2, plan, "第1组")
    assert TeamMember.objects.filter(team__plan=plan).count() == 1


def test_random_fill_re_reads_plan_state(two_classes, frozen_now):
    """F-1：random_fill 在锁事务里重读方案行，以数据库的 team_size 为准。"""
    room = two_classes.class_a
    plan = create_temp_plan(room, "随机", 3, "random")
    assert Membership.objects.filter(classroom=room, active=True).count() == 7
    # 内存对象还是 3；数据库改成 2 后：3 组 × 每组 2 人 = 6，第 7 人无组可进
    TeamPlan.objects.filter(pk=plan.pk).update(team_size=2)
    filled = random_fill(plan)
    assert filled == 6, "按数据库的 team_size=2 分组，只能装下 6 人"
    for team in Team.objects.filter(plan=plan):
        assert TeamMember.objects.filter(team=team).count() <= 2
