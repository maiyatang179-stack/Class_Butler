"""第 12 批修复五项：保存误删、返回去向、组队入口、空表单、小组排序。

- 修1：assign_members 只处理表单出现的 student_<id>，未出现者保持原组；
  空值才移出。三情况：只提交 B 时 A 不动、提交 A 空值移出、页面路径。
- 修2：?from=classes 返回箭头与左侧导航“班级”同源（manages_any_class），
  老师/学委/管理员回班级总览，学生回我的班级。
- 修3：待办卡组队入口由 can_view/closed 决定：截止前去选/查看、
  截止或提前结束显示查看、random 未截止不显示。
- 修4：全班已分组时“调整成员”显示“所有同学都已分组”，无空表单。
- 修5：小组名单/下拉/本次组队卡片按 sort 排，sort 与组名矛盾时按
  组名自然序兜底（“第2组”在“第10组”前）。
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse

from apps.roster.models import Membership, Student, Team, TeamMember, TeamPlan
from apps.roster.teams import (
    change_teams,
    create_temp_plan,
    join_temp_team,
    ordered_teams,
)
from apps.workflows.class_dashboard import assignment_team_info
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
_DUE = _NOW + timedelta(days=2)


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: _NOW)
    return _NOW


def _make_student(django_user_model, room, username, no, name):
    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=no, name=name, web_user=user)
    membership = Membership.objects.create(classroom=room, student=student, active=True)
    return user, membership


def _create_fixed_plan(room, owner, names="第一组\n第二组"):
    change_teams(owner, room.pk, {"action": "create", "title": "课堂小组",
                                  "mode": "fixed", "names": names})
    return TeamPlan.objects.get(classroom=room, scope="class", active=True)


def _team_notice(room, author, team_size=2, mode="self", deadline=None):
    plan = create_temp_plan(room, "交实训报告", team_size, mode, deadline)
    notice = publish_notice(
        classroom=room, author=author,
        item=PublishItem("交实训报告", "class", "", _DUE, 60, "交实训报告"),
        notice_team_plan=plan,
    )
    return plan, notice


def _back_href(body: str) -> str:
    start = body.find('class="back" href="') + len('class="back" href="')
    return body[start:body.find('"', start)]


def _nav_classes_href(body: str) -> str:
    start = body.find('<a class="active" href="') if 'class="active" href=' in body else -1
    if start < 0:
        match = re.search(r'href="(/classes/|/my-classes/)"[^>]*title="班级"', body)
        assert match, "应存在班级导航链接"
        return match.group(1)
    start += len('<a class="active" href="')
    return body[start:body.find('"', start)]


class TestAssignKeepsMissing:
    def test_partial_submit_keeps_other_members(self, two_classes, frozen_now,
                                                client, django_user_model):
        """① 先把 A 分到一组，再只提交 B 的分组，A 仍在一组。"""
        room = two_classes.class_a
        plan = _create_fixed_plan(room, two_classes.user_a)
        _, mA = _make_student(django_user_model, room, "fix12_a", "FA01", "保持甲")
        _, mB = _make_student(django_user_model, room, "fix12_b", "FA02", "保持乙")
        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk,
            f"student_{mA.student_id}": "第一组"})

        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk,
            f"student_{mB.student_id}": "第二组"})
        assert TeamMember.objects.get(plan=plan, membership=mA).team.name == "第一组", (
            "只提交 B 的分组时，A 应保持在第一组"
        )
        assert TeamMember.objects.get(plan=plan, membership=mB).team.name == "第二组"

    def test_explicit_empty_value_removes(self, two_classes, frozen_now, django_user_model):
        """② 明确提交 A 为空值，A 被移出小组。"""
        room = two_classes.class_a
        plan = _create_fixed_plan(room, two_classes.user_a)
        _, mA = _make_student(django_user_model, room, "fix12_c", "FA03", "移出丙")
        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk,
            f"student_{mA.student_id}": "第一组"})
        assert TeamMember.objects.filter(plan=plan, membership=mA).exists()

        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk,
            f"student_{mA.student_id}": ""})
        assert not TeamMember.objects.filter(plan=plan, membership=mA).exists(), (
            "明确提交空值应移出小组"
        )

    def test_page_partial_submit_keeps_existing(self, two_classes, frozen_now,
                                                 client, django_user_model):
        """③ 页面路径：调整成员只列未分组同学，保存后已分组同学不变。"""
        room = two_classes.class_a
        plan = _create_fixed_plan(room, two_classes.user_a)
        _, mA = _make_student(django_user_model, room, "fix12_d", "FA04", "页面甲")
        _, mB = _make_student(django_user_model, room, "fix12_e", "FA05", "页面乙")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)

        client.post(url, {"action": "assign", "plan_id": plan.pk,
                          f"student_{mA.student_id}": "第一组"})
        body = client.get(url).content.decode()
        main_zone = body[:body.find("调整已分组的同学")]
        assert f'name="student_{mA.student_id}"' not in main_zone, (
            "已分组同学不应出现在调整成员主表单"
        )

        client.post(url, {"action": "assign", "plan_id": plan.pk,
                          f"student_{mB.student_id}": "第二组"})
        assert TeamMember.objects.get(plan=plan, membership=mA).team.name == "第一组", (
            "页面只提交未分组同学时，已分组同学应保持不变"
        )


class TestBackMatchesNav:
    @pytest.mark.parametrize("username,expected", [
        ("owner_a", "/classes/"),
        ("teacher_a", "/classes/"),
        ("fix12_admin", "/classes/"),
    ], ids=["teacher", "monitor", "admin"])
    def test_staff_back_matches_nav(self, two_classes, client, django_user_model,
                                    username, expected):
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        if username == "fix12_admin":
            user = django_user_model.objects.create_superuser(username, password="pw")
        else:
            user = django_user_model.objects.get(username=username)
        client.force_login(user)
        body = client.get(url + "?from=classes").content.decode()
        assert _nav_classes_href(body) == expected
        if username == "fix12_admin":
            # 第 19 批：管理员的班级总览分“院系 → 班级”两级，返回到这个班所在的院系页
            assert _back_href(body) == "/classes/dept/none/"
        else:
            assert _back_href(body) == expected, "返回箭头与班级导航应指向同一地址"

    def test_student_back_matches_nav(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "fix12_stu", "FA06", "返回生")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(user)
        body = client.get(url + "?from=classes").content.decode()
        assert _back_href(body) == "/my-classes/"
        assert _nav_classes_href(body) == "/my-classes/", "返回箭头与班级导航应指向同一地址"


class TestTaskLinkRules:
    def test_before_deadline_links(self, two_classes, client, django_user_model, frozen_now):
        """截止前：未分组显示去选小组，已分组显示查看小组。"""
        room = two_classes.class_a
        u1, _ = _make_student(django_user_model, room, "fix12_l1", "FL01", "选组甲")
        u2, _ = _make_student(django_user_model, room, "fix12_l2", "FL02", "查看乙")
        plan, notice = _team_notice(room, two_classes.user_a,
                                    deadline=_NOW + timedelta(hours=2))
        join_temp_team(u2, plan, "第1组")
        assert notice.assignment_set.filter(student__web_user=u2).exists()
        for user, expected_text, unexpected_text in (
                (u1, "去选小组", "查看小组"), (u2, "查看小组", "去选小组")):
            client.force_login(user)
            body = client.get(reverse("my-tasks")).content.decode()
            assert expected_text in body
            assert unexpected_text not in body

    def test_after_deadline_shows_view(self, two_classes, client, django_user_model, frozen_now):
        """截止后：显示查看小组，不显示去选小组。"""
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "fix12_l3", "FL03", "截止丙")
        _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert "查看小组" in body
        assert "去选小组" not in body

    def test_plan_closed_early_shows_view(self, two_classes, client, django_user_model, frozen_now):
        """方案提前结束（active=False）：仍显示查看小组。"""
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "fix12_l4", "FL04", "结束丁")
        plan, notice = _team_notice(room, two_classes.user_a,
                                    deadline=_NOW + timedelta(hours=2))
        join_temp_team(user, plan, "第1组")
        plan.active = False
        plan.save(update_fields=["active"])
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert "查看小组" in body, "方案提前结束后应仍能查看小组"
        assert "去选小组" not in body
        assignment = notice.assignment_set.get(student__web_user=user)
        info = assignment_team_info(assignment, now=_NOW)
        assert info["closed"] is True and info["can_view"] is True

    def test_random_mode_no_link_before_deadline(self, two_classes, client,
                                                 django_user_model, frozen_now):
        """系统随机分配且未截止：不显示链接。"""
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "fix12_l5", "FL05", "随机戊")
        _team_notice(room, two_classes.user_a, mode="random",
                     deadline=_NOW + timedelta(hours=2))
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert "去选小组" not in body and "查看小组" not in body


class TestAdjustEmptyState:
    def test_all_grouped_shows_message(self, two_classes, client, django_user_model):
        """全班已分组：显示所有同学都已分组，无空表单与保存按钮。"""
        room = two_classes.class_a
        plan = _create_fixed_plan(room, two_classes.user_a)
        _, mA = _make_student(django_user_model, room, "fix12_m1", "FM01", "满组甲")
        _, mB = _make_student(django_user_model, room, "fix12_m2", "FM02", "满组乙")
        assign_data = {"action": "assign", "plan_id": plan.pk,
                       f"student_{mA.student_id}": "第一组",
                       f"student_{mB.student_id}": "第二组"}
        teams = list(Team.objects.filter(plan=plan).order_by("pk"))
        rest = list(Membership.objects.filter(
            classroom=room, active=True).exclude(pk__in=[mA.pk, mB.pk]))
        for index, membership in enumerate(rest):
            assign_data[f"student_{membership.student_id}"] = teams[index % len(teams)].name
        change_teams(two_classes.user_a, room.pk, assign_data)
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url).content.decode()
        assert "所有同学都已分组" in body
        main_zone = body[:body.find("调整已分组的同学")]
        assert 'value="assign"' not in main_zone, "空表单不应出现保存按钮"
        assert "调整已分组的同学" in body, "调整已分组的折叠区应保留"


class TestTeamOrdering:
    def test_natural_order_fallback(self, two_classes):
        """sort 与组名矛盾时按组名自然序兜底。"""
        plan = TeamPlan.objects.create(
            classroom=two_classes.class_a, title="乱序方案", mode="self")
        Team.objects.create(plan=plan, name="第10组", sort=1)
        Team.objects.create(plan=plan, name="第2组", sort=2)
        Team.objects.create(plan=plan, name="第1组", sort=0)
        names = [t.name for t in ordered_teams(Team.objects.filter(plan=plan))]
        assert names == ["第1组", "第2组", "第10组"], "应按组名自然序排列"

    def test_normal_sort_kept(self, two_classes):
        """sort 与组名顺序一致时保持 sort 排序。"""
        plan = TeamPlan.objects.create(
            classroom=two_classes.class_a, title="正序方案", mode="self")
        Team.objects.create(plan=plan, name="第一组", sort=0)
        Team.objects.create(plan=plan, name="第二组", sort=1)
        Team.objects.create(plan=plan, name="第三组", sort=2)
        names = [t.name for t in ordered_teams(Team.objects.filter(plan=plan))]
        assert names == ["第一组", "第二组", "第三组"]

    def test_groups_page_cards_ordered(self, two_classes, client, django_user_model):
        """页面小组名单按自然序渲染。"""
        room = two_classes.class_a
        plan = TeamPlan.objects.create(
            classroom=room, title="乱序方案", mode="fixed")
        Team.objects.create(plan=plan, name="第三组", sort=1)
        Team.objects.create(plan=plan, name="第二组", sort=2)
        Team.objects.create(plan=plan, name="第一组", sort=0)
        _, m = _make_student(django_user_model, room, "fix12_n1", "FN01", "排序甲")
        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk,
            f"student_{m.student_id}": "第一组"})
        client.force_login(two_classes.user_a)
        body = client.get(reverse("class-groups", args=[room.pk])).content.decode()
        assert body.find("第一组") < body.find("第二组") < body.find("第三组"), (
            "小组名单卡片应按自然顺序排列"
        )

    def test_temp_teams_overview_ordered(self, two_classes, frozen_now):
        """本次组队各组卡片按自然序。"""
        room = two_classes.class_a
        plan, _notice = _team_notice(room, two_classes.user_a, team_size=2)
        team_objs = {t.name: t for t in Team.objects.filter(plan=plan)}
        assert "第3组" in team_objs, "班人数应足以产生至少三个组"
        team_objs["第3组"].sort = 1
        team_objs["第3组"].save(update_fields=["sort"])
        team_objs["第2组"].sort = 2
        team_objs["第2组"].save(update_fields=["sort"])
        from apps.workflows.class_dashboard import temp_teams_overview

        names = [t["name"] for t in temp_teams_overview(plan)]
        assert names == sorted(names, key=lambda n: int(n[1:-1])), (
            f"临时组队卡片应按自然序排列，实际 {names}"
        )
