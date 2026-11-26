"""第 10 批深度思考开关：偏好读写、预取拦截、切换接口与页面渲染。

一律 mock 模型（禁真实网络）；AI“已配置”用 override_settings
（conftest 的 isolate_model_provider 已把 MODEL_BASE_URL 置空）。
"""

import uuid
from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft, AssistantPreference, AssistantRequest, AssistantTurn
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import handle_text, prefetch_ai, start_or_resume
from apps.workflows.assistant_prefs import (
    ai_available,
    deep_thinking_enabled,
    set_deep_thinking,
)

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)

AI_READY_SETTINGS = dict(
    MODEL_BASE_URL="https://example.test/v1",
    MODEL_NAME="demo-model",
    MODEL_API_KEY="demo-key",
)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_dt", password="pw")
    student = Student.objects.create(student_no="S900", name="开关学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


class _CountingProvider:
    """计数假模型：只记录 extract 被调用次数，返回一项固定结果。"""

    def __init__(self):
        self.calls = 0

    def extract(self, request):
        from apps.interpretation.schemas import ExtractResult

        self.calls += 1
        return ExtractResult(intent="publish", items=[], questions=[])


def _fake_item(title, due, evidence):
    from apps.interpretation.schemas import PublishItem as SchemaItem

    return SchemaItem(
        title=title, audience_type="class", audience_label="",
        due_at=datetime.fromisoformat(due), evidence=evidence,
    )


def _install(monkeypatch, provider):
    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", lambda: provider
    )


def _thinking_post(client, value, request_id=None):
    return client.post(
        reverse("assistant-chat"),
        {"action": "thinking", "value": value,
         "request_id": str(request_id or uuid.uuid4())},
    )


class TestPreference:
    def test_default_enabled_without_record(self, two_classes):
        assert deep_thinking_enabled(two_classes.user_a) is True
        assert AssistantPreference.objects.count() == 0, "读取不得创建记录"

    def test_enabled_reads_record_values(self, two_classes):
        AssistantPreference.objects.create(user=two_classes.user_a, deep_thinking=False)
        assert deep_thinking_enabled(two_classes.user_a) is False
        AssistantPreference.objects.filter(user=two_classes.user_a).update(deep_thinking=True)
        assert deep_thinking_enabled(two_classes.user_a) is True

    def test_set_deep_thinking_single_row_lifecycle(self, two_classes):
        set_deep_thinking(two_classes.user_a, False)
        assert AssistantPreference.objects.count() == 1
        set_deep_thinking(two_classes.user_a, True)
        assert AssistantPreference.objects.count() == 1, "再次切换原地更新"
        assert AssistantPreference.objects.get(user=two_classes.user_a).deep_thinking is True

    def test_browsing_and_text_do_not_create_row(self, two_classes, client, frozen_now, monkeypatch):
        client.force_login(two_classes.user_a)
        client.get(reverse("assistant-chat"))
        client.post(reverse("assistant-chat"), {
            "action": "text", "text": "明天交作业",
            "request_id": str(uuid.uuid4()),
        })
        assert AssistantPreference.objects.count() == 0

    def test_ai_available_reflects_configuration(self, two_classes, settings):
        assert ai_available() is False
        settings.MODEL_BASE_URL = AI_READY_SETTINGS["MODEL_BASE_URL"]
        settings.MODEL_NAME = AI_READY_SETTINGS["MODEL_NAME"]
        settings.MODEL_API_KEY = AI_READY_SETTINGS["MODEL_API_KEY"]
        assert ai_available() is True


class TestPrefetch:
    def test_prefetch_ai_no_call_when_disabled(self, two_classes, frozen_now, monkeypatch):
        set_deep_thinking(two_classes.user_a, False)
        provider = _CountingProvider()
        _install(monkeypatch, provider)
        assert prefetch_ai(two_classes.user_a, "交实验报告", _NOW) == []
        assert provider.calls == 0, "关闭后不得实例化或调用模型"

    def test_prefetch_ai_called_again_after_reenable(self, two_classes, frozen_now, monkeypatch):
        set_deep_thinking(two_classes.user_a, False)
        provider = _CountingProvider()
        _install(monkeypatch, provider)
        assert prefetch_ai(two_classes.user_a, "交实验报告", _NOW) == []
        set_deep_thinking(two_classes.user_a, True)
        result = prefetch_ai(two_classes.user_a, "交实验报告", _NOW)
        assert provider.calls >= 1, "重新打开后恢复调用"
        assert result == [], "计数假模型返回空 items 时按无结果处理"

    def test_disabled_uses_rules_single_item_only(self, two_classes, frozen_now, monkeypatch):
        set_deep_thinking(two_classes.user_a, False)
        provider = _CountingProvider()
        _install(monkeypatch, provider)
        text = "交报告和交登记表，周五18点截止"
        draft = handle_text(start_or_resume(two_classes.user_a), text,
                            _NOW, ai_items=prefetch_ai(two_classes.user_a, text, _NOW))
        assert provider.calls == 0
        assert not draft.queue, "关闭时一句话只按规则处理一件事"
        assert "queue_total" not in draft.slots and not draft.slots.get("ai_used")

    def test_enabled_mock_two_items_builds_queue(self, two_classes, frozen_now, monkeypatch):
        from apps.interpretation.schemas import ExtractResult

        class _TwoItems:
            def extract(self, request):
                return ExtractResult(intent="publish", items=[
                    _fake_item("交报告", "2026-11-27T18:00:00+08:00", "交报告"),
                    _fake_item("交登记表", "2026-11-27T18:00:00+08:00", "交登记表"),
                ], questions=[])

        _install(monkeypatch, _TwoItems())
        text = "交报告和交登记表，周五18点截止"
        draft = handle_text(start_or_resume(two_classes.user_a), text,
                            _NOW, ai_items=prefetch_ai(two_classes.user_a, text, _NOW))
        assert draft.slots["queue_total"] == 2
        assert len(draft.queue) == 1, "第 1 项进 slots，其余 1 项进 queue"
        assert draft.slots["title"] == "交报告"


class TestThinkingAction:
    def test_thinking_action_toggles_and_redirects(self, two_classes, client):
        client.force_login(two_classes.user_a)
        resp = _thinking_post(client, "off")
        assert resp.status_code == 302
        assert resp["Location"] == reverse("assistant-chat")
        assert deep_thinking_enabled(two_classes.user_a) is False
        _thinking_post(client, "on")
        assert deep_thinking_enabled(two_classes.user_a) is True

    def test_thinking_action_invalid_value_returns_400(self, two_classes, client):
        client.force_login(two_classes.user_a)
        resp = _thinking_post(client, "true")
        assert resp.status_code == 400
        assert AssistantRequest.objects.count() == 0, "400 不占用 request_id"

    def test_thinking_action_student_gets_404(self, two_classes, client, student_user):
        client.force_login(student_user)
        assert _thinking_post(client, "off").status_code == 404

    def test_thinking_action_idempotent_same_request_id(self, two_classes, client):
        client.force_login(two_classes.user_a)
        rid = uuid.uuid4()
        first = _thinking_post(client, "on", rid)
        assert first.status_code == 302
        assert deep_thinking_enabled(two_classes.user_a) is True
        second = _thinking_post(client, "off", rid)
        assert second.status_code == 302
        assert deep_thinking_enabled(two_classes.user_a) is True, "同一 request_id 只生效首次"

    def test_thinking_action_keeps_draft_and_turns_unchanged(self, two_classes, client, frozen_now):
        client.force_login(two_classes.user_a)
        draft = handle_text(start_or_resume(two_classes.user_a), "明天交作业", _NOW)
        before = (draft.slots, draft.status, draft.queue, draft.asking)
        turns_before = AssistantTurn.objects.count()
        _thinking_post(client, "off")
        draft.refresh_from_db()
        assert (draft.slots, draft.status, draft.queue, draft.asking) == before
        assert AssistantTurn.objects.count() == turns_before

    def test_thinking_action_without_draft_creates_nothing(self, two_classes, client):
        client.force_login(two_classes.user_b)
        assert AssistantDraft.objects.filter(user=two_classes.user_b).count() == 0
        _thinking_post(client, "off")
        assert AssistantDraft.objects.filter(user=two_classes.user_b).count() == 0
        assert AssistantTurn.objects.count() == 0


class TestPageRender:
    def test_page_shows_toggle_with_aria_pressed(self, two_classes, client):
        client.force_login(two_classes.user_a)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert "深度思考：开" in body
        assert 'aria-pressed="true"' in body
        assert 'name="value" value="off"', "开态表单的目标值应为 off"
        _thinking_post(client, "off")
        body = client.get(reverse("assistant-chat")).content.decode()
        assert "深度思考：关" in body
        assert 'aria-pressed="false"' in body
        assert 'name="value" value="on"'

    def test_page_hint_and_admin_link_when_ai_unconfigured(self, two_classes, client, django_user_model):
        admin = django_user_model.objects.create_superuser("dt_admin", password="pw")
        client.force_login(admin)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert "未配置 AI，暂按规则识别" in body
        assert f'href="{reverse("ai-settings")}"' in body, "管理员应看到 AI 设置链接"

    def test_page_hint_without_link_for_teacher(self, two_classes, client):
        client.force_login(two_classes.user_a)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert "未配置 AI，暂按规则识别" in body
        assert f'href="{reverse("ai-settings")}"' not in body, "老师不应看到设置链接"

    def test_template_permission_uses_is_admin_context(self, two_classes):
        from pathlib import Path

        from django.apps import apps as dj_apps

        template_path = (
            Path(dj_apps.get_app_config("console").path)
            / "templates" / "console" / "assistant_chat.html"
        )
        source = template_path.read_text(encoding="utf-8")
        assert "is_superuser" not in source, "模板不得用 user.is_superuser，权限判断只能走 permissions.is_admin"
        assert "is_admin_user" in source, "模板应使用视图传入的 is_admin_user 变量"

    def test_page_no_hint_when_ai_ready(self, two_classes, client, settings):
        settings.MODEL_BASE_URL = AI_READY_SETTINGS["MODEL_BASE_URL"]
        settings.MODEL_NAME = AI_READY_SETTINGS["MODEL_NAME"]
        settings.MODEL_API_KEY = AI_READY_SETTINGS["MODEL_API_KEY"]
        client.force_login(two_classes.user_a)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert "未配置 AI" not in body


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


@_browser
def test_mobile_assistant_toggle_layout(live_server, two_classes, frozen_now, monkeypatch):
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

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        assert overflow == 0, f"手机端不应有横向滚动，超出 {overflow}px"
        btn = page.query_selector("#thinking-btn")
        assert btn is not None
        box = btn.bounding_box()
        assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 390, (
            f"开关按钮应完整显示在视口内，实际 {box}"
        )
        assert box["width"] > box["height"], "按钮不应被挤成竖排"
        assert btn.get_attribute("aria-pressed") is not None
        assert page.eval_on_selector("#thinking-btn .short", "el => getComputedStyle(el).display") != "none"
        assert page.eval_on_selector("#thinking-btn .long", "el => getComputedStyle(el).display") == "none"
        assert "思考：开" in btn.inner_text(), "手机端开关文字必须写明开还是关"
        title = page.query_selector(".thread-head h2")
        assert title is not None
        title_text = title.inner_text()
        assert title_text.strip() == "班务助手", f"标题不得被截断，实际 {title_text!r}"
        title_clip = page.eval_on_selector(
            ".thread-head h2", "el => el.scrollWidth > el.clientWidth"
        )
        assert title_clip is not True, "标题文字被截断"
        ctx.close()
        browser.close()


@_browser
def test_desktop_assistant_toggle_layout(live_server, two_classes, frozen_now, monkeypatch):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector('input[name="username"]', timeout=15000)
        page.fill('input[name="username"]', "owner_a")
        page.fill('input[name="password"]', "pw")
        page.click("form button")
        page.wait_for_load_state("domcontentloaded")
        page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        assert overflow == 0
        btn = page.query_selector("#thinking-btn")
        box = btn.bounding_box()
        assert box is not None and box["x"] + box["width"] <= 1280
        assert page.eval_on_selector("#thinking-btn .long", "el => getComputedStyle(el).display") != "none"
        assert "深度思考：开" in btn.inner_text()
        ctx.close()
        browser.close()
