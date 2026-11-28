"""第 3 批布局回归：手机端三个底部导航页面（待办/消息/班级）。

用 pytest-django 的 live_server fixture 起 HTTP 服务，playwright 在
390x844 视口下用学生账号依次打开 /tasks/、/chats/、/my-classes/，
断言底部导航栏占满视口宽度、页面无横向滚动、每个导航链接右边界
不超出视口；测试数据含一条 60 字以上的长群消息，用于复现消息
列表被撑宽的问题。无浏览器环境时跳过。
"""

import pytest

pytestmark = pytest.mark.django_db

_STUDENT = "campus_student"
_STUDENT_PW = "pw"

_LONG_TEXT = (
    "这是一条用于验证手机端布局的超长群聊消息，它包含足够多的字符，"
    "在没有正确限制列宽与文本省略的情况下会把消息列表这一栏撑到比"
    "视口更宽，从而把底部导航的班级标签挤出屏幕。"
)  # 60+ 字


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
    import uuid
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from apps.chat.models import ChatMessage
    from apps.roster.models import Membership, Student
    from apps.workflows.publish_notice import PublishItem, publish_notice

    user, created = django_user_model.objects.get_or_create(username=_STUDENT)
    if created or not user.password:
        user.set_password(_STUDENT_PW)
        user.save(update_fields=["password"])
    if not Student.objects.filter(web_user=user).exists():
        student = Student.objects.create(student_no="S100", name="布局学生", web_user=user)
        Membership.objects.create(classroom=two_classes.class_a, student=student)
    ChatMessage.objects.create(
        classroom=two_classes.class_a, author=two_classes.user_a,
        text=_LONG_TEXT, request_id=uuid.uuid4())
    publish_notice(
        classroom=two_classes.class_a, author=two_classes.user_a,
        item=PublishItem(title="布局测试事项", audience_type="class", audience_label="",
                         due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                         remind_before_minutes=60, evidence="布局测试事项"))
    return user


def _login(page, url):
    page.goto(url + "/", wait_until="domcontentloaded")
    page.wait_for_selector('input[name="username"]', timeout=15000)
    page.fill('input[name="username"]', _STUDENT)
    page.fill('input[name="password"]', _STUDENT_PW)
    page.click("form button")
    page.wait_for_load_state("domcontentloaded")


def _assert_bottom_nav(page):
    rail = page.query_selector(".rail")
    assert rail is not None, "应存在底部导航栏"
    box = rail.bounding_box()
    assert box is not None, "底部导航栏应可见"
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390, (
        f"底部导航栏应完整显示在视口内，实际 {box}"
    )
    assert box["y"] > 0 and box["y"] + box["height"] <= 844, (
        f"底部导航栏应停在屏幕底部，实际 {box}"
    )
    for link in rail.query_selector_all("a"):
        right = link.bounding_box()["x"] + link.bounding_box()["width"]
        assert right <= 390, f"导航链接右边界超出视口：{right}"
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow == 0, f"页面不应有横向滚动，超出 {overflow}px"


@_browser
@pytest.mark.parametrize("path", ["/tasks/", "/chats/", "/my-classes/"],
                         ids=["tasks", "chats", "my-classes"])
def test_mobile_bottom_nav_pages(live_server, student_for_layout, path):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + path, wait_until="domcontentloaded")
        page.wait_for_timeout(500)
        _assert_bottom_nav(page)
        ctx.close()
        browser.close()


@_browser
def test_mobile_layout_single_column(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        card = page.query_selector(".task-pane .card")
        assert card is not None, "应存在待办卡片"
        card_width = card.bounding_box()["width"]
        assert card_width >= 330, f"手机端卡片宽度应不小于 330px，实际 {card_width}"
        ctx.close()
        browser.close()


@_browser
def test_desktop_layout_two_columns(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + "/tasks/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        assert page.query_selector(".sidebar") is None, "电脑端待办页不应有群聊列表栏"
        rail = page.query_selector(".rail")
        assert rail is not None
        rail_width = rail.bounding_box()["width"]
        assert rail_width < 100, f"电脑端导航栏应为窄栏（<100px），实际 {rail_width}"
        ctx.close()
        browser.close()

@_browser
def test_mobile_chats_assistant_row_fully_visible(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + "/chats/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        row = page.query_selector(".assistant-row")
        assert row is not None, "消息页应置顶显示班务助手"
        box = row.bounding_box()
        assert box["x"] >= 0, f"班务助手行不应超出左边界，实际 {box['x']}"
        assert box["x"] + box["width"] <= 390, (
            f"班务助手行右边界应不超出视口，实际 {box['x'] + box['width']}"
        )
        assert box["y"] >= 0 and box["y"] + box["height"] <= 844, (
            f"班务助手行应完整显示在屏幕内，实际 {box}"
        )
        ctx.close()
        browser.close()


@_browser
def test_mobile_assistant_inbox_hides_bottom_nav(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + "/messages/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        rail = page.query_selector(".rail")
        assert rail is None or rail.bounding_box() is None, "私聊页应隐藏底部标签栏"
        back = page.query_selector(".thread-head .back")
        assert back is not None, "私聊页左上角应有返回按钮"
        assert back.is_visible(), "返回按钮应可见"
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow == 0, f"私聊页不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()

@_browser
def test_desktop_assistant_inbox_two_panes(live_server, student_for_layout):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(live_server.url + "/messages/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        sidebar = page.query_selector(".sidebar")
        assert sidebar is not None and sidebar.is_visible(), "电脑端私聊页左侧应有消息列表"
        rail = page.query_selector(".rail")
        assert rail is not None
        rail_width = rail.bounding_box()["width"]
        assert rail_width < 100, f"电脑端导航栏应为窄栏（<100px），实际 {rail_width}"
        ctx.close()
        browser.close()

@_browser
def test_mobile_assistant_window_layout(live_server, two_classes):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector('input[name="username"]', timeout=15000)
        page.fill('input[name="username"]', "owner_a")
        page.fill('input[name="password"]', "pw")
        page.click("form button")
        page.wait_for_load_state("domcontentloaded")
        page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        rail = page.query_selector(".rail")
        rail_box = rail.bounding_box() if rail else None
        assert rail_box is not None, "新界面手机端助手页保留悬浮底部导航"
        assert rail_box["x"] >= 0 and rail_box["x"] + rail_box["width"] <= 390, (
            f"底部导航应完整显示在视口内，实际 {rail_box}"
        )
        back = page.query_selector(".thread-head .back")
        assert back is not None and back.is_visible(), "左上角返回按钮应可见"
        composer = page.query_selector("#chat-text")
        assert composer is not None and composer.is_visible(), "输入框应在屏幕内"
        box = composer.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, f"输入框不应超出视口，实际 {box}"
        buttons = page.query_selector_all(".template-btn")
        assert len(buttons) == 6, "应有六个模板按钮"
        for btn in buttons:
            b = btn.bounding_box()
            assert b is not None and b["height"] > 0, "模板按钮应可见"
            assert b["y"] + b["height"] <= 844, f"模板按钮应完整显示在屏幕内，实际 {b}"
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow == 0, f"助手页不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()


def _login_as(page, url, username, password):
    page.goto(url + "/", wait_until="domcontentloaded")
    page.wait_for_selector('input[name="username"]', timeout=15000)
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click("form button")
    page.wait_for_load_state("domcontentloaded")


@_browser
def test_desktop_assistant_window_full_width(live_server, two_classes):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        _login_as(page, live_server.url, "owner_a", "pw")
        page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        rail = page.query_selector(".rail")
        assert rail is not None, "应存在导航栏"
        conversation = page.query_selector(".conversation")
        assert conversation is not None, "应存在对话区"
        box = conversation.bounding_box()
        assert box["width"] >= 600, f"电脑端对话区宽度应不小于 600px，实际 {box['width']}"
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow == 0, f"电脑端助手页不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()


@_browser
def test_desktop_assistant_select_class_before_start(live_server, two_classes):
    from playwright.sync_api import sync_playwright

    from apps.roster.models import ClassRole

    ClassRole.objects.create(
        classroom=two_classes.class_b, web_user=two_classes.user_a, role=ClassRole.ROLE_TEACHER
    )
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        _login_as(page, live_server.url, "owner_a", "pw")
        page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        select = page.query_selector("#class-id-select")
        assert select is not None, "多班老师应看到班级下拉框"
        assert select.input_value() == "", "下拉框默认应选中“请选择班级”"
        assert "请选择班级" in select.inner_text()
        assert page.query_selector(".template-btn") is None, "没选班时不显示模板按钮"
        placeholder = page.get_attribute("#chat-text", "placeholder")
        assert placeholder == "先选择班级", f"输入框占位文字应为“先选择班级”，实际 {placeholder}"

        select.select_option(str(two_classes.class_a.pk))
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(500)
        ctx.close()
        browser.close()

    from apps.chat.models import AssistantDraft

    draft = AssistantDraft.objects.filter(
        user=two_classes.user_a,
        status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING],
    ).order_by("-pk").first()
    assert draft is not None and draft.classroom == two_classes.class_a, "选第一个班后草稿应写入班级"

@_browser
def test_mobile_groups_page_no_horizontal_scroll(live_server, student_for_layout, two_classes):
    """6A REQ-B-07：390x844 下长期小组页面没有横向滚动。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        _login(page, live_server.url)
        page.goto(
            live_server.url + f"/classes/{two_classes.class_a.pk}/groups/",
            wait_until="domcontentloaded",
        )
        page.wait_for_timeout(500)
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow == 0, f"分组页不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()
