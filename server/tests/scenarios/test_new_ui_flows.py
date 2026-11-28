"""第 11 批新界面：Playwright 真实浏览器流程测试（chrome）。

要求覆盖的关键流程（全部在新界面资源加载后进行）：
老师模板发通知并确认发布、一句话发通知、切换深度思考、多班切换班级、
重新开始、学委代发、学生待办三按钮与选择小组、待办页待处理/已完成切换、
学生群聊发消息、老师催办与补发、管理员保存 AI 设置并获取模型列表（假服务）、
退出登录；手机/电脑双视口布局断言。
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
_MODEL_PORT = 8739


def _playwright_chrome_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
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


def _assert_new_ui_active(page):
    assert page.eval_on_selector(
        "body", "el => getComputedStyle(el).getPropertyValue('--ui-ease') !== ''"
    ) or page.evaluate("() => !!window.UIStable"), "新界面脚本未生效"


def _make_group_notice(two_classes, author):
    from apps.roster.models import TeamPlan
    from apps.roster.teams import create_temp_plan
    from apps.workflows.publish_notice import PublishItem, publish_notice

    plan = create_temp_plan(
        two_classes.class_a, "实验结对", team_size=2,
        mode=TeamPlan.MODE_SELF, join_deadline=None,
    )
    return publish_notice(
        classroom=two_classes.class_a, author=author,
        item=PublishItem(
            title="实验结对分组", audience_type="class", audience_label="",
            due_at=datetime(2026, 12, 2, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
            remind_before_minutes=120, evidence="实验结对分组",
        ),
        notice_team_plan=plan,
    )


def _bind_student(django_user_model, classroom, username="stu_ui11"):
    user, _ = django_user_model.objects.get_or_create(username=username)
    if not user.password:
        user.set_password("pw")
        user.save(update_fields=["password"])
    from apps.roster.models import Membership

    membership = Membership.objects.filter(
        classroom=classroom, student__web_user__isnull=True
    ).first()
    membership.student.web_user = user
    membership.student.save()
    return user


def _add_new_member_after_publish(two_classes):
    """发布后再入班的学生：不在应收快照里，用于触发补发。"""
    from apps.roster.models import Membership, Student

    student = Student.objects.create(student_no="S9001", name="补发学生")
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return student


class _TeacherFlows:
    def test_template_notice_flow(self, live_server, two_classes):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector(".template-btn")
            _assert_new_ui_active(page)
            page.query_selector_all(".template-btn")[0].click()
            page.wait_for_timeout(1000)
            for answer in ("交实验报告", "明天18点"):
                if page.query_selector(".confirm-card"):
                    break
                page.fill("#chat-text", answer)
                page.click("#compose .send")
                page.wait_for_timeout(1200)
            assert page.query_selector(".confirm-card") is not None, "应出现确认卡片"
            page.click(".confirm-card form button")
            page.wait_for_timeout(1200)
            assert page.get_attribute(".conversation", "data-state") == "published"
            assert page.query_selector(".published-link a") is not None
            ctx.close()
            browser.close()

    def test_text_notice_flow(self, live_server, two_classes):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector("#chat-text")
            page.fill("#chat-text", "交实验报告，明天18点截止")
            page.click("#compose .send")
            page.wait_for_timeout(1500)
            assert page.query_selector(".confirm-card") is not None, "一句话应生成确认卡"
            page.click(".confirm-card form button")
            page.wait_for_timeout(1200)
            assert page.get_attribute(".conversation", "data-state") == "published"
            ctx.close()
            browser.close()

    def test_thinking_toggle(self, live_server, two_classes):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector("#thinking-btn")
            before = page.get_attribute("#thinking-btn", "aria-pressed")
            page.click("#thinking-btn")
            page.wait_for_timeout(1200)
            after = page.get_attribute("#thinking-btn", "aria-pressed")
            assert before != after, "开关状态应翻转"
            ctx.close()
            browser.close()

    def test_class_switch(self, live_server, two_classes):
        from apps.roster.models import ClassRole

        ClassRole.objects.get_or_create(
            classroom=two_classes.class_b, web_user=two_classes.user_a,
            role=ClassRole.ROLE_TEACHER,
        )
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector("#class-id-select")
            page.select_option("#class-id-select", str(two_classes.class_b.pk))
            page.wait_for_timeout(1500)
            ctx.close()
            browser.close()
        from apps.chat.models import AssistantDraft

        draft = AssistantDraft.objects.filter(
            user=two_classes.user_a,
            status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING],
        ).order_by("-pk").first()
        assert draft is not None and draft.classroom == two_classes.class_b

    def test_restart(self, live_server, two_classes):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector("#chat-text")
            page.fill("#chat-text", "交实验报告，明天18点截止")
            page.click("#compose .send")
            page.wait_for_timeout(1500)
            assert page.query_selector("#restart-btn") is not None
            page.click("#restart-btn")
            page.wait_for_timeout(1500)
            assert page.query_selector("#restart-btn") is None, "重新开始后草稿应清空"
            assert page.get_attribute(".conversation", "data-state") != "confirming"
            ctx.close()
            browser.close()


class _MonitorFlow:
    def test_monitor_publish_on_behalf(self, live_server, two_classes):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "teacher_a")
            page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
            page.wait_for_selector("#chat-text")
            page.fill("#chat-text", "交实验报告，明天18点截止")
            page.click("#compose .send")
            page.wait_for_timeout(1500)
            assert page.query_selector(".confirm-card") is not None
            page.click(".confirm-card form button")
            page.wait_for_timeout(1200)
            assert page.get_attribute(".conversation", "data-state") == "published"
            ctx.close()
            browser.close()
        from apps.notices.models import Notice

        notice = Notice.objects.filter(
            published_by=two_classes.teacher_a).order_by("-pk").first()
        assert notice is not None and notice.on_behalf_of == two_classes.user_a


class _StudentFlows:
    def test_task_buttons_and_group(self, live_server, two_classes, django_user_model):
        _make_group_notice(two_classes, two_classes.user_a)
        user = _bind_student(django_user_model, two_classes.class_a)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, user.username)
            page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
            page.wait_for_selector("#task-list .card")
            page.click('button[name="action"][value="ack"]')
            page.wait_for_timeout(1200)
            assert "已确认" in page.query_selector("#task-list").inner_text()
            page.click('button[name="action"][value="done"]')
            page.wait_for_timeout(1200)
            assert page.query_selector('button[name="action"][value="done"]') is None
            ctx.close()
            browser.close()

    def test_task_view_switch(self, live_server, two_classes, django_user_model):
        from apps.workflows.publish_notice import PublishItem, publish_notice

        publish_notice(
            classroom=two_classes.class_a, author=two_classes.user_a,
            item=PublishItem(
                title="交实验报告", audience_type="class", audience_label="",
                due_at=datetime(2026, 12, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                remind_before_minutes=120, evidence="交实验报告",
            ),
        )
        user = _bind_student(django_user_model, two_classes.class_a)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, user.username)
            page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
            page.wait_for_selector("#task-list .card")
            page.click('button[name="action"][value="done"]')
            page.wait_for_timeout(1200)
            page.click('.task-pane .tabs a[href*="view=done"]')
            page.wait_for_timeout(1200)
            assert page.query_selector("#task-list .card") is not None, "已完成页应有卡片"
            assert "完成" in page.query_selector("#task-list").inner_text()
            ctx.close()
            browser.close()

    def test_group_chat_send(self, live_server, two_classes, django_user_model):
        user = _bind_student(django_user_model, two_classes.class_a)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, user.username)
            page.goto(
                live_server.url + f"/chats/{two_classes.class_a.pk}/",
                wait_until="domcontentloaded",
            )
            page.wait_for_selector("#chat-text")
            message = "新界面群聊测试消息"
            page.fill("#chat-text", message)
            page.click("#compose .send")
            page.wait_for_timeout(1500)
            assert message in page.query_selector("#feed").inner_text()
            ctx.close()
            browser.close()

    def test_choose_team(self, live_server, two_classes, django_user_model):
        _make_group_notice(two_classes, two_classes.user_a)
        user = _bind_student(django_user_model, two_classes.class_a)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, user.username)
            page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
            page.wait_for_selector("#task-list .card")
            link = page.query_selector('a[href*="/team/"]')
            assert link is not None, "组队通知应有选组入口"
            link.click()
            page.wait_for_timeout(1000)
            join_btn = page.query_selector('.card form button')
            assert join_btn is not None, "应有加入小组按钮"
            join_btn.click()
            page.wait_for_timeout(1200)
            ctx.close()
            browser.close()
        from apps.roster.models import Membership, TeamMember

        membership = Membership.objects.get(
            classroom=two_classes.class_a, student__web_user=user)
        assert TeamMember.objects.filter(membership=membership).exists(), "应加入小组"


class _TeacherNoticeFlows:
    def test_remind_and_resend(self, live_server, two_classes, django_user_model):
        from apps.workflows.publish_notice import PublishItem, publish_notice

        notice = publish_notice(
            classroom=two_classes.class_a, author=two_classes.user_a,
            item=PublishItem(
                title="交实验报告", audience_type="class", audience_label="",
                due_at=datetime(2026, 12, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                remind_before_minutes=120, evidence="交实验报告",
            ),
        )
        _bind_student(django_user_model, two_classes.class_a)
        detail_url = live_server.url + f"/classes/{two_classes.class_a.pk}/notices/{notice.short_code}/"
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(detail_url, wait_until="domcontentloaded")
            page.wait_for_selector(".card")
            remind = page.query_selector('form button:has-text("催办")')
            assert remind is not None, "老师应能催办"
            remind.click()
            page.wait_for_timeout(1500)
            ctx.close()
            browser.close()
        from apps.notices.models import Assignment

        assert Assignment.objects.filter(
            notice=notice, nudged_at__isnull=False).exists(), "催办应记录 nudged_at"

    def test_resend_new_members(self, live_server, two_classes, django_user_model):
        from apps.workflows.publish_notice import PublishItem, publish_notice

        notice = publish_notice(
            classroom=two_classes.class_a, author=two_classes.user_a,
            item=PublishItem(
                title="交实验报告", audience_type="class", audience_label="",
                due_at=datetime(2026, 12, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                remind_before_minutes=120, evidence="交实验报告",
            ),
        )
        _add_new_member_after_publish(two_classes)
        detail_url = live_server.url + f"/classes/{two_classes.class_a.pk}/notices/{notice.short_code}/"
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, "owner_a")
            page.goto(detail_url, wait_until="domcontentloaded")
            page.wait_for_selector(".card")
            assert page.query_selector('form button:has-text("补发")') is not None, "应显示补发按钮"
            page.click('form button:has-text("补发")')
            page.wait_for_timeout(1500)
            ctx.close()
            browser.close()
        from apps.notices.models import Assignment

        assert Assignment.objects.filter(notice=notice).count() > 1, "补发后新成员应有任务"


class _AdminFlow:
    def test_admin_logout(self, live_server, django_user_model, monkeypatch):
        admin = django_user_model.objects.create_superuser("ui11_admin", password="pw")

        def _fake_models(base_url, api_key, timeout):
            assert "example.test" in base_url, "应以表单里的地址请求"
            return ["demo-model", "backup-model"]

        monkeypatch.setattr("apps.console.ai_settings.fetch_models", _fake_models)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, admin.username)
            page.goto(live_server.url + "/settings/ai/", wait_until="domcontentloaded")
            page.wait_for_selector("#ai-form")
            page.fill('input[name="base_url"]', "https://example.test/v1")
            page.fill('input[name="api_key"]', "demo-key")
            page.fill('input[name="model"]', "demo-model")
            page.fill('input[name="timeout"]', "15")
            page.click('button[value="save"]')
            page.wait_for_timeout(1500)
            body = page.content()
            assert "配置已保存" in body or "已保存" in body
            page.click("#fetch-models")
            page.wait_for_timeout(1500)
            assert not page.get_attribute("#model-picker", "hidden"), "应显示模型选择器"
            assert "2 个模型" in page.query_selector("#model-count").inner_text()
            assert page.query_selector("#model-choices option[value='backup-model']") is not None
            page.click(".rail-logout button")
            page.wait_for_load_state("domcontentloaded")
            assert page.query_selector('input[name="username"]') is not None, "退出后应回到登录页"
            ctx.close()
            browser.close()


class _LayoutFlows:
    @pytest.mark.parametrize("viewport,size", [
        ({"width": 390, "height": 844}, 390),
        ({"width": 1280, "height": 800}, 1280),
    ], ids=["mobile", "desktop"])
    def test_pages_no_horizontal_scroll(self, live_server, two_classes,
                                        django_user_model, viewport, size):
        user = _bind_student(django_user_model, two_classes.class_a)
        paths = ["/tasks/", "/chats/", "/my-classes/"]
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport=viewport)
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())
            _login(page, live_server.url, user.username)
            for path in paths:
                page.goto(live_server.url + path, wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                overflow = page.evaluate(
                    "() => document.documentElement.scrollWidth - window.innerWidth")
                assert overflow == 0, f"{path} 不应有横向滚动，超出 {overflow}px"
                for btn in page.query_selector_all("#task-list .actions button, .template-btn, .send"):
                    box = btn.bounding_box()
                    if box is None:
                        continue
                    assert box["width"] > box["height"] * 0.8, f"{path} 按钮不应竖排"
                    assert box["x"] + box["width"] <= size, f"{path} 按钮超出视口"
            ctx.close()
            browser.close()


class TestTeacherFlows(_TeacherFlows):
    pass


class TestMonitorFlow(_MonitorFlow):
    pass


class TestStudentFlows(_StudentFlows):
    pass


class TestTeacherNoticeFlows(_TeacherNoticeFlows):
    pass


class TestAdminFlow(_AdminFlow):
    pass


class TestLayoutFlows(_LayoutFlows):
    pass
