"""第 3 批第二次返工：手机端与电脑端布局回归。

用 pytest-django 的 live_server fixture 起 HTTP 服务，playwright 在
390x844 视口下用学生账号打开待办页，断言单列布局（卡片铺满宽度、
底部标签栏占满视口、无横向滚动）；电脑端 1280x800 断言待办页无
群聊列表栏、导航栏为窄栏。无浏览器环境时跳过。
"""

import pytest

pytestmark = pytest.mark.django_db

_STUDENT = "campus_student"
_STUDENT_PW = "pw"


def _playwright_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            browser.close()
    except Exception:
        return False
    return True


_browser = pytest.mark.skipif(not _playwright_available(), reason="当前环境无法启动浏览器")


@pytest.fixture
def student_for_layout(two_classes, django_user_model):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from apps.roster.models import Membership, Student
    from apps.workflows.publish_notice import PublishItem, publish_notice

    user, created = django_user_model.objects.get_or_create(username=_STUDENT)
    if created or not user.password:
        user.set_password(_STUDENT_PW)
        user.save(update_fields=["password"])
    if not Student.objects.filter(web_user=user).exists():
        student = Student.objects.create(student_no="S100", name="布局学生", web_user=user)
        Membership.objects.create(classroom=two_classes.class_a, student=student)
    publish_notice(
        classroom=two_classes.class_a, author=two_classes.user_a,
        item=PublishItem(title="布局测试事项", audience_type="class", audience_label="",
                         due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                         remind_before_minutes=60, evidence="布局测试事项"))
    return user


@_browser
def test_mobile_layout_single_column(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector('input[name="username"]', timeout=15000)
        page.fill('input[name="username"]', _STUDENT)
        page.fill('input[name="password"]', _STUDENT_PW)
        page.click("form button")
        page.wait_for_load_state("domcontentloaded")
        page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        card = page.query_selector(".task-pane .card")
        assert card is not None, "应存在待办卡片"
        card_width = card.bounding_box()["width"]
        assert card_width >= 330, f"手机端卡片宽度应不小于 330px，实际 {card_width}"

        rail = page.query_selector(".rail")
        assert rail is not None, "应存在底部导航栏"
        rail_width = rail.bounding_box()["width"]
        assert rail_width == 390, f"底部导航栏应占满视口宽度，实际 {rail_width}"

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow == 0, f"页面不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()


@_browser
def test_desktop_layout_two_columns(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector('input[name="username"]', timeout=15000)
        page.fill('input[name="username"]', _STUDENT)
        page.fill('input[name="password"]', _STUDENT_PW)
        page.click("form button")
        page.wait_for_load_state("domcontentloaded")
        page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        assert page.query_selector(".sidebar") is None, "电脑端待办页不应有群聊列表栏"
        rail = page.query_selector(".rail")
        assert rail is not None
        rail_width = rail.bounding_box()["width"]
        assert rail_width < 100, f"电脑端导航栏应为窄栏（<100px），实际 {rail_width}"
        ctx.close()
        browser.close()
