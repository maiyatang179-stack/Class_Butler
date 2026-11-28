"""第 12 批：分组叫法、进出路径、页面布局与本次组队换组。

覆盖：叫法统一（班级小组/本次组队）、from 参数返回逻辑、老师页五卡顺序、
学生页我的小组卡置顶、管理动作拒绝、本次组队截止前查看换组、截止后只读页；
Playwright/chrome 实测老师与学生完整进出路径与双视口布局。
"""

from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse
from playwright.sync_api import sync_playwright

from apps.roster.models import Membership, Student, TeamMember, TeamPlan
from apps.roster.teams import change_teams, create_temp_plan, join_temp_team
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


def _create_plan(room, owner, mode="self", names="第一组\n第二组", title="课堂小组"):
    change_teams(owner, room.pk, {"action": "create", "title": title, "mode": mode, "names": names})
    return TeamPlan.objects.get(classroom=room, scope="class", active=True)


def _team_notice(room, author, team_size=2, deadline=None):
    plan = create_temp_plan(room, "交实训报告", team_size, "self", deadline)
    notice = publish_notice(
        classroom=room, author=author,
        item=PublishItem("交实训报告", "class", "", _DUE, 60, "交实训报告"),
        notice_team_plan=plan,
    )
    return plan, notice


def _back_href(body: str) -> str:
    start = body.find('class="back" href="') + len('class="back" href="')
    return body[start:body.find('"', start)]


class TestNaming:
    def test_chat_header_link(self, two_classes, client):
        client.force_login(two_classes.user_a)
        body = client.get(reverse("class-chat", args=[two_classes.class_a.pk])).content.decode()
        assert "班级小组" in body and "课堂分组" not in body
        assert f"/classes/{two_classes.class_a.pk}/groups/?from=chat" in body

    def test_overview_card_link(self, two_classes, client):
        client.force_login(two_classes.user_a)
        body = client.get(reverse("console-overview")).content.decode()
        assert "班级小组" in body and "课堂分组" not in body
        assert f"/classes/{two_classes.class_a.pk}/groups/?from=classes" in body

    def test_my_classes_links(self, two_classes, client, django_user_model):
        user, _ = _make_student(django_user_model, two_classes.class_a, "nav_stu", "N001", "导航生")
        client.force_login(user)
        body = client.get(reverse("my-classes")).content.decode()
        assert "班级小组" in body, "我的班级应有班级小组入口"
        assert "进入群聊" in body, "我的班级应有进入群聊入口"
        assert f"/classes/{two_classes.class_a.pk}/groups/?from=classes" in body
        assert f"/chats/{two_classes.class_a.pk}/" in body

    def test_task_card_links(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, membership = _make_student(django_user_model, room, "nav_stu2", "N002", "待办生")
        plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert "去选小组" in body and "选择小组 ›" not in body

        join_temp_team(user, plan, "第1组")
        body = client.get(reverse("my-tasks")).content.decode()
        assert "查看小组" in body, "已分组后链接叫查看小组"


class TestBackLogic:
    def test_teacher_from_chat(self, two_classes, client):
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url + "?from=chat").content.decode()
        assert _back_href(body) == reverse("class-chat", args=[two_classes.class_a.pk])

    def test_teacher_from_classes(self, two_classes, client):
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url + "?from=classes").content.decode()
        assert _back_href(body) == reverse("console-overview")

    def test_teacher_no_from_acts_as_classes(self, two_classes, client):
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url).content.decode()
        assert _back_href(body) == reverse("console-overview")

    def test_teacher_illegal_from_acts_as_classes(self, two_classes, client):
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url + "?from=evil").content.decode()
        assert _back_href(body) == reverse("console-overview")

    def test_student_from_classes_goes_my_classes(self, two_classes, client, django_user_model):
        user, _ = _make_student(django_user_model, two_classes.class_a, "nav_stu3", "N003", "返回生")
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(user)
        body = client.get(url + "?from=classes").content.decode()
        assert _back_href(body) == reverse("my-classes")

    def test_student_from_chat_goes_chat(self, two_classes, client, django_user_model):
        user, _ = _make_student(django_user_model, two_classes.class_a, "nav_stu4", "N004", "返回乙")
        url = reverse("class-groups", args=[two_classes.class_a.pk])
        client.force_login(user)
        body = client.get(url + "?from=chat").content.decode()
        assert _back_href(body) == reverse("class-chat", args=[two_classes.class_a.pk])

    def test_post_keeps_from_param(self, two_classes, client):
        room = two_classes.class_a
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        resp = client.post(url + "?from=chat", {
            "action": "create", "title": "保留方案", "mode": "self", "names": "一组"})
        assert resp.status_code == 302
        assert resp["Location"].endswith(f"/classes/{room.pk}/groups/?from=chat")

    def test_task_team_back_goes_tasks(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "nav_stu5", "N005", "组队生")
        _, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
        assignment = notice.assignment_set.get(student__web_user=user)
        client.force_login(user)
        body = client.get(reverse("task-team", args=[assignment.pk])).content.decode()
        assert _back_href(body) == reverse("my-tasks")
        assert ">返回待办<" not in body, "底部重复的返回待办文字链接应删除"


class TestTeacherPageOrder:
    def test_overview_card_numbers(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="fixed")
        _make_student(django_user_model, room, "ord_t1", "O001", "顺序甲")
        _make_student(django_user_model, room, "ord_t2", "O002", "顺序乙")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        plan = TeamPlan.objects.get(classroom=room, scope="class", active=True)
        m1 = Membership.objects.get(student__student_no="O001")
        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk, f"student_{m1.student_id}": "第一组"})
        body = client.get(url).content.decode()
        total = Membership.objects.filter(classroom=room, active=True).count()
        assert f"已分组 1 / 共 {total} 人" in body
        assert f"还有 {total - 1} 人没分组" in body
        assert "只影响之后发布的通知" in body

    def test_fixed_mode_adjust_expanded_and_unassigned_only(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="fixed")
        _, m1 = _make_student(django_user_model, room, "ord_t3", "O003", "调整甲")
        _, m2 = _make_student(django_user_model, room, "ord_t4", "O004", "调整乙")
        plan = TeamPlan.objects.get(classroom=room, scope="class", active=True)
        change_teams(two_classes.user_a, room.pk, {
            "action": "assign", "plan_id": plan.pk, f"student_{m1.student_id}": "第一组"})
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url).content.decode()
        assert "调整成员" in body, "老师指定模式调整成员应直接展开"
        assert "手动调整（一般不需要）" not in body
        form_zone = body[body.find("调整成员"):body.find("调整已分组的同学")]
        assert "调整甲" not in form_zone, "调整表单区只列还没分组的学生"
        assert "调整乙" in form_zone
        assert "调整已分组的同学" in body, "已分组调整应默认折叠在 details 里"

    def test_self_mode_adjust_folded(self, two_classes, client):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="self")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url).content.decode()
        assert "手动调整（一般不需要）" in body, "学生自选模式调整块应默认折叠"
        assert "调整成员" not in body

    def test_close_is_last_card(self, two_classes, client):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="fixed")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(two_classes.user_a)
        body = client.get(url).content.decode()
        assert body.rfind("结束方案") > body.rfind("调整成员"), "结束方案应排在调整之后"


class TestStudentPage:
    def test_my_team_card_on_top_self_join_and_switch(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="self")
        user, membership = _make_student(django_user_model, room, "stu_p1", "P001", "页面甲")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(user)
        body = client.get(url).content.decode()
        assert body.find("我的小组") < body.find("小组名单"), "我的小组卡应在最上面"
        assert "请选择你的小组" in body

        client.post(url, {"action": "join", "plan_id": TeamPlan.objects.get(
            classroom=room, scope="class", active=True).pk, "group_name": "第一组"})
        assert TeamMember.objects.get(plan__classroom=room, membership=membership).team.name == "第一组"
        body = client.get(url).content.decode()
        assert "第一组" in body and "更换小组" in body, "已分组后应能更换小组"

        client.post(url, {"action": "join", "plan_id": TeamPlan.objects.get(
            classroom=room, scope="class", active=True).pk, "group_name": "第二组"})
        assert TeamMember.objects.get(plan__classroom=room, membership=membership).team.name == "第二组"

    def test_fixed_mode_waits_teacher(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="fixed")
        user, _ = _make_student(django_user_model, room, "stu_p2", "P002", "页面乙")
        client.force_login(user)
        body = client.get(reverse("class-groups", args=[room.pk])).content.decode()
        assert "等待老师分配" in body
        assert "请选择你的小组" not in body

    def test_student_cannot_see_management(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        _create_plan(room, two_classes.user_a, mode="self")
        user, _ = _make_student(django_user_model, room, "stu_p3", "P003", "页面丙")
        client.force_login(user)
        body = client.get(reverse("class-groups", args=[room.pk])).content.decode()
        assert "结束这个方案" not in body
        assert "保存成员分配" not in body
        assert "已结束的方案" not in body

    def test_student_management_posts_rejected(self, two_classes, client, django_user_model):
        room = two_classes.class_a
        plan = _create_plan(room, two_classes.user_a, mode="self")
        user, m = _make_student(django_user_model, room, "stu_p4", "P004", "页面丁")
        url = reverse("class-groups", args=[room.pk])
        client.force_login(user)
        resp = client.post(url, {"action": "assign", "plan_id": plan.pk,
                                 f"student_{m.student_id}": "第一组"})
        assert resp.status_code == 404, "学生 assign 应被拒绝"
        resp = client.post(url, {"action": "close", "plan_id": plan.pk})
        assert resp.status_code == 404, "学生 close 应被拒绝"
        assert TeamMember.objects.filter(plan=plan).count() == 0


class TestTempTeamSwitch:
    def test_grouped_student_can_open_and_switch_before_deadline(
            self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "tmp_s1", "M001", "换组甲")
        plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
        assignment = notice.assignment_set.get(student__web_user=user)
        join_temp_team(user, plan, "第1组")
        url = reverse("task-team", args=[assignment.pk])

        client.force_login(user)
        resp = client.get(url)
        assert resp.status_code == 200, "已分组学生截止前应能打开本次组队页"
        body = resp.content.decode()
        assert "我在这组" in body and "换到这组" in body

        resp = client.post(url, {"team_name": "第2组"})
        assert resp.status_code == 200, "换组成功应留在本页"
        body = resp.content.decode()
        assert "已加入第2组" in body, "留页提示应写明换组结果"
        assert TeamMember.objects.get(plan=plan, membership__student__web_user=user).team.name == "第2组"

    def test_full_team_join_shows_reason(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        u1, _ = _make_student(django_user_model, room, "tmp_s2", "M002", "满员丙")
        u2, _ = _make_student(django_user_model, room, "tmp_s3", "M003", "满员丁")
        plan, notice = _team_notice(room, two_classes.user_a, team_size=1,
                                    deadline=_NOW + timedelta(hours=2))
        join_temp_team(u1, plan, "第1组")
        client.force_login(u2)
        url = reverse("task-team", args=[notice.assignment_set.get(student__web_user=u2).pk])
        resp = client.post(url, {"team_name": "第1组"})
        assert "这个小组已经满了，请选别的组。" in resp.content.decode()

    def test_closed_page_readonly_with_members(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "tmp_s4", "M004", "截止戊")
        u2, _ = _make_student(django_user_model, room, "tmp_s5", "M005", "同组己")
        plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
        join_temp_team(user, plan, "第1组")
        join_temp_team(u2, plan, "第1组")
        plan.join_deadline = _NOW - timedelta(hours=1)
        plan.save(update_fields=["join_deadline"])
        client.force_login(user)
        url = reverse("task-team", args=[notice.assignment_set.get(student__web_user=user).pk])
        body = client.get(url).content.decode()
        assert "组队已截止" in body
        assert "我的小组" in body and "第1组" in body
        assert "同组己" in body, "截止后应能看到组员"

        client.force_login(u2)
        body2 = client.get(reverse("task-team", args=[
            notice.assignment_set.get(student__web_user=u2).pk])).content.decode()
        assert "组队已截止" in body2

    def test_ungrouped_closed_page_hint(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "tmp_s6", "M006", "未组庚")
        _, notice = _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
        client.force_login(user)
        url = reverse("task-team", args=[notice.assignment_set.get(student__web_user=user).pk])
        body = client.get(url).content.decode()
        assert "你还没有分组，等老师随机补齐，或者联系老师。" in body

    def test_task_card_closed_shows_view_link(self, two_classes, client, django_user_model, frozen_now):
        room = two_classes.class_a
        user, _ = _make_student(django_user_model, room, "tmp_s7", "M007", "查看辛")
        _, notice = _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert "查看小组" in body, "截止后待办卡应显示查看小组"
        assert "去选小组" not in body


def _playwright_chrome_available() -> bool:
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            browser.close()
    except Exception:
        return False
    return True


_chrome = pytest.mark.skipif(
    not _playwright_chrome_available(), reason="当前环境无法启动 chrome"
)


def _login(page, url, username, password="pw"):
    page.goto(url + "/", wait_until="domcontentloaded")
    page.wait_for_selector('input[name="username"]', timeout=15000)
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click("form button")
    page.wait_for_load_state("domcontentloaded")


def _assert_no_overflow(page, width, label):
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow == 0, f"{label} 不应有横向滚动，超出 {overflow}px"


@_chrome
def test_teacher_overview_groups_back(live_server, two_classes):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        _login(page, live_server.url, "owner_a")
        page.goto(live_server.url + "/classes/", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        page.click(f'a[href*="/classes/{two_classes.class_a.pk}/groups/?from=classes"]')
        page.wait_for_load_state("domcontentloaded")
        assert page.url.endswith(f"/classes/{two_classes.class_a.pk}/groups/?from=classes")
        _assert_no_overflow(page, 1280, "老师电脑班级小组页")
        page.wait_for_timeout(600)
        page.click(".thread-head .back")
        page.wait_for_load_state("domcontentloaded")
        assert page.url.endswith("/classes/"), "返回应回到班级总览"
        ctx.close()
        browser.close()


@_chrome
def test_teacher_chat_groups_back(live_server, two_classes):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        _login(page, live_server.url, "owner_a")
        page.goto(live_server.url + f"/chats/{two_classes.class_a.pk}/",
                  wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        page.click(f'a[href*="/classes/{two_classes.class_a.pk}/groups/?from=chat"]')
        page.wait_for_load_state("domcontentloaded")
        assert page.url.endswith(f"/classes/{two_classes.class_a.pk}/groups/?from=chat")
        page.wait_for_timeout(600)
        page.click(".thread-head .back")
        page.wait_for_load_state("domcontentloaded")
        assert page.url.endswith(f"/chats/{two_classes.class_a.pk}/"), "返回应回到群聊"
        ctx.close()
        browser.close()


@_chrome
def test_student_tasks_join_switch_back(live_server, two_classes, django_user_model):
    from django.utils import timezone as djtz

    room = two_classes.class_a
    user, _ = _make_student(django_user_model, room, "pw_s1", "W001", "路径甲")
    plan = create_temp_plan(room, "交实训报告", 2, "self", djtz.now() + timedelta(hours=2))
    notice = publish_notice(
        classroom=room, author=two_classes.user_a,
        item=PublishItem("交实训报告", "class", "", _DUE, 60, "交实训报告"),
        notice_team_plan=plan)
    assignment = notice.assignment_set.get(student__web_user=user)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        _login(page, live_server.url, user.username)
        page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
        page.wait_for_selector("#task-list .card")
        _assert_no_overflow(page, 390, "学生手机待办页")
        page.click(f'a[href*="/tasks/{assignment.pk}/team/"]')
        page.wait_for_load_state("domcontentloaded")
        assert "本次组队" in page.content()
        _assert_no_overflow(page, 390, "学生手机选组页")

        page.click('.grid .card form button')
        page.wait_for_selector(".assistant-status", timeout=15000)
        assert "已加入第1组" in page.query_selector(".assistant-status").inner_text()

        switch = page.query_selector('.grid .card form button')
        assert switch is not None and "换到这组" in switch.inner_text(), "应能换组"
        switch.click()
        page.wait_for_timeout(1200)
        page.wait_for_selector(".assistant-status", timeout=15000)
        assert "已加入第2组" in page.query_selector(".assistant-status").inner_text()

        page.click(".thread-head .back")
        page.wait_for_load_state("domcontentloaded")
        assert page.url.endswith("/tasks/"), "返回应回到待办"
        ctx.close()
        browser.close()


@_chrome
def test_groups_pages_layout_both_viewports(live_server, two_classes, django_user_model):
    room = two_classes.class_a
    _create_plan(room, two_classes.user_a, mode="self")
    user, _ = _make_student(django_user_model, room, "pw_s2", "W002", "布局乙")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        for viewport in ({"width": 390, "height": 844}, {"width": 1280, "height": 800}):
            ctx = browser.new_context(viewport=viewport)
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + f"/classes/{room.pk}/groups/?from=classes",
                      wait_until="domcontentloaded")
            _assert_no_overflow(page, viewport["width"], f"老师班级小组页 {viewport['width']}")
            for btn in page.query_selector_all("button"):
                box = btn.bounding_box()
                if box and box["width"] and box["height"]:
                    assert box["width"] > box["height"] * 0.6, f"按钮不应竖排：{btn.inner_text()}"
            ctx.close()
        browser.close()
