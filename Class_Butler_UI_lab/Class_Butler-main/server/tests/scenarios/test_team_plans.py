"""6A 长期小组：新模型约束与业务生命周期（create/join/assign/close）。"""

from datetime import UTC, datetime, timedelta

import pytest
from django.db import IntegrityError
from django.http import Http404
from django.utils import timezone

from apps.roster.models import Membership, Team, TeamMember, TeamPlan
from apps.roster.teams import change_teams
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: _NOW)
    return _NOW


def test_unique_constraints(two_classes):
    """同班只能有一个 scope=class 且 active 的方案；组名与组员在方案内唯一。"""
    from django.db import transaction

    room = two_classes.class_a
    plan = TeamPlan.objects.create(classroom=room, title="方案一", mode="self", active=True)
    Team.objects.create(plan=plan, name="第一组", sort=0)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            TeamPlan.objects.create(classroom=room, title="方案二", mode="self", active=True)
    # 已结束的方案不占用 active 名额
    TeamPlan.objects.create(
        classroom=room, title="旧方案", mode="fixed", active=False,
        created_at=_NOW - timedelta(days=10), closed_at=_NOW - timedelta(days=1),
    )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Team.objects.create(plan=plan, name="第一组", sort=1)
    member = Membership.objects.filter(classroom=room).first()
    team = Team.objects.create(plan=plan, name="第二组", sort=1)
    TeamMember.objects.create(plan=plan, team=team, membership=member)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            TeamMember.objects.create(plan=plan, team=team, membership=member)


def test_teams_lifecycle_and_publish_snapshot(two_classes, django_user_model, frozen_now):
    """建方案→学生加入→按组发布→结束方案：快照与收件人从 TeamMember 取。"""
    room = two_classes.class_a
    owner = two_classes.user_a
    member = Membership.objects.filter(classroom=room).select_related("student").first()
    user = django_user_model.objects.create_user("team-student")
    member.student.web_user = user
    member.student.save()

    change_teams(owner, room.pk, {"action": "create", "title": "实训课", "mode": "self", "names": "甲组\n乙组"})
    plan = TeamPlan.objects.get(classroom=room, scope="class", active=True)
    assert [t.name for t in Team.objects.filter(plan=plan).order_by("sort", "pk")] == ["甲组", "乙组"]

    change_teams(user, room.pk, {"action": "join", "plan_id": plan.pk, "group_name": "甲组"})
    assert TeamMember.objects.get(plan=plan, membership=member).team.name == "甲组"

    item = PublishItem("报告", "group", "甲组", timezone.now() + timedelta(days=1), 60, "报告")
    notice = publish_notice(classroom=room, author=owner, item=item)
    revision = notice.noticerevision_set.get(revision=1)
    assert revision.team_plan_id == plan.pk
    assert revision.audience_snapshot[0]["group_key"] == "甲组"
    assert notice.assignment_set.get().student_id == member.student_id
    assert notice.assignment_set.get().target_group_at_publish == "甲组"

    # 老师指定模式下学生不能自选加入
    change_teams(owner, room.pk, {"action": "assign", "plan_id": plan.pk,
                                  f"student_{member.student_id}": "乙组"})
    assert TeamMember.objects.get(plan=plan, membership=member).team.name == "乙组"
    # 结束方案：TeamMember 保留、历史快照不变、可再新建
    change_teams(owner, room.pk, {"action": "close", "plan_id": plan.pk})
    plan.refresh_from_db()
    assert plan.active is False
    assert plan.closed_at == frozen_now
    assert TeamMember.objects.filter(plan=plan).count() == 1
    assert notice.assignment_set.get().target_group_at_publish == "甲组"

    change_teams(owner, room.pk, {"action": "create", "title": "下一课", "mode": "fixed", "names": "新组"})
    new_plan = TeamPlan.objects.get(classroom=room, scope="class", active=True)
    with pytest.raises(ValueError):
        change_teams(user, room.pk, {"action": "join", "plan_id": new_plan.pk, "group_name": "新组"})
    with pytest.raises(ValueError):
        change_teams(user, room.pk, {"action": "join", "plan_id": plan.pk, "group_name": "甲组"})
    with pytest.raises(Http404):
        change_teams(two_classes.user_b, room.pk, {"action": "close", "plan_id": new_plan.pk})

    # assign 空值移出组
    change_teams(owner, room.pk, {"action": "assign", "plan_id": new_plan.pk, f"student_{member.student_id}": "新组"})
    assert TeamMember.objects.get(plan=new_plan, membership=member).team.name == "新组"
    change_teams(owner, room.pk, {"action": "assign", "plan_id": new_plan.pk, f"student_{member.student_id}": ""})
    assert not TeamMember.objects.filter(plan=new_plan, membership=member).exists()

def test_classwide_publish_records_team_names_in_snapshot(two_classes, frozen_now):
    """E-4：发全班时只要有 active 方案，快照与任务也记录每个人当时的组名。"""
    room = two_classes.class_a
    owner = two_classes.user_a
    memberships = list(
        Membership.objects.filter(classroom=room, active=True).select_related("student")
    )
    plan = TeamPlan.objects.create(classroom=room, title="实训课", mode="fixed", active=True)
    team_a = Team.objects.create(plan=plan, name="甲组", sort=0)
    team_b = Team.objects.create(plan=plan, name="乙组", sort=1)
    TeamMember.objects.create(plan=plan, team=team_a, membership=memberships[0])
    TeamMember.objects.create(plan=plan, team=team_b, membership=memberships[1])

    item = PublishItem("全班通知", "class", "", timezone.now() + timedelta(days=1), 60, "全班通知")
    notice = publish_notice(classroom=room, author=owner, item=item)
    revision = notice.noticerevision_set.get(revision=1)
    assert revision.team_plan_id is None, "发全班时 team_plan 仍为空"
    snapshot = {row["student_no"]: row["group_key"] for row in revision.audience_snapshot}
    assert snapshot[memberships[0].student.student_no] == "甲组"
    assert snapshot[memberships[1].student.student_no] == "乙组"
    assert snapshot[memberships[2].student.student_no] == "", "没分组的学生组名为空"
    assignments = {a.student_id: a.target_group_at_publish for a in notice.assignment_set.all()}
    assert assignments[memberships[0].student_id] == "甲组"
    assert assignments[memberships[1].student_id] == "乙组"
    assert assignments[memberships[2].student_id] == ""
