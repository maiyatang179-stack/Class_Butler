"""模型异常降级与手工补全：超时返回澄清问题，确认页手工发布成功。"""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.console.models import ChatMessage
from apps.notices.models import Notice

pytestmark = pytest.mark.django_db

TEXT = "全体同学请在本周五前交家长回执。"


class _TimeoutProvider:
    def extract(self, request):
        raise TimeoutError("model request timed out")


@pytest.fixture
def draft_message(two_classes, monkeypatch, settings):
    settings.MODEL_BASE_URL = "https://example.com/v1"
    settings.MODEL_NAME = "test-model"
    settings.MODEL_API_KEY = "test-key"
    monkeypatch.setattr("apps.workflows.web_notices.get_provider",
                        lambda: _TimeoutProvider())
    from apps.workflows.web_notices import preview

    data = preview(TEXT, two_classes.class_a, datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert "question" in data, "模型超时应返回澄清问题而非抛异常"
    assert "超时" in data["question"] or "未能完成" in data["question"], "降级原因应说明模型调用失败"

    message = ChatMessage.objects.create(
        classroom=two_classes.class_a, author=two_classes.teacher_a,
        text="@班务助手 " + TEXT, is_request=True, draft=data,
        request_id=uuid.uuid4())
    return message


def test_model_timeout_degrades_to_question(draft_message):
    assert "question" in draft_message.draft
    assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists(), "模型异常时无通知落库"


def test_manual_publish_from_confirm_page(two_classes, draft_message, client):
    client.force_login(two_classes.teacher_a)
    fields = {"title": "提交家长回执", "audience_type": "class", "audience_label": "",
              "due_at": "2026-11-28 18:00", "remind_before_minutes": ""}
    response = client.post(f"/chats/{two_classes.class_a.id}/publish/{draft_message.pk}/", fields)
    assert response.status_code == 302, "确认页手工补全发布成功"
    draft_message.refresh_from_db()
    assert draft_message.notice_id, "消息关联已发布通知"
    assert draft_message.notice.status == Notice.STATUS_ACTIVE
    assert draft_message.notice.assignment_set.count() == 7, "全班应收人数"


def test_model_exception_logs_error(two_classes, monkeypatch, settings, caplog):
    import logging

    settings.MODEL_BASE_URL = "https://example.com/v1"
    settings.MODEL_NAME = "test-model"
    settings.MODEL_API_KEY = "test-key"

    class _CrashProvider:
        def extract(self, request):
            raise RuntimeError("provider crashed")

    monkeypatch.setattr("apps.workflows.web_notices.get_provider", lambda: _CrashProvider())

    from apps.workflows.web_notices import preview

    with caplog.at_level(logging.ERROR, logger="apps.workflows.web_notices"):
        data = preview(TEXT, two_classes.class_a, datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert "question" in data, "异常时仍返回降级结果"
    assert any("模型解析失败" in rec.message for rec in caplog.records), "必须记录模型解析失败日志"
    assert any(f"class={two_classes.class_a.pk}" in rec.getMessage() for rec in caplog.records)


def test_fake_model_auto_publishes(two_classes, monkeypatch, settings):
    from apps.console.assistant import process_requests
    from apps.interpretation.schemas import ExtractResult, PublishItem

    settings.MODEL_BASE_URL = "https://example.com/v1"
    settings.MODEL_NAME = "test-model"
    settings.MODEL_API_KEY = "test-key"

    class _FakeProvider:
        def __init__(self):
            self.calls = 0

        def extract(self, request):
            self.calls += 1
            return ExtractResult(
                intent="publish",
                items=[PublishItem(
                    title="提交家长回执", audience_type="class", audience_label="",
                    due_at=datetime(2027, 11, 28, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
                    remind_before_minutes=None, submission_method=None,
                    evidence=TEXT.rstrip("。"),
                )],
            )

    fake = _FakeProvider()
    monkeypatch.setattr("apps.workflows.web_notices.get_provider", lambda: fake)

    message = ChatMessage.objects.create(
        classroom=two_classes.class_a, author=two_classes.teacher_a,
        text="@班务助手 " + TEXT, is_request=True, draft={"auto": True},
        request_id=uuid.uuid4())
    process_requests()
    message.refresh_from_db()
    assert fake.calls, "确定性解析失败后调用模型"
    assert message.notice_id, "假模型 publish 意图应自动发布"
    assert message.notice.status == Notice.STATUS_ACTIVE
    assert "已发布" in message.assistant_reply
