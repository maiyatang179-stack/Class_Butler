import uuid

import pytest
from django.utils import timezone

from apps.console.assistant import process_requests, update_followups
from apps.console.models import ChatMessage
from apps.interpretation.models import ModelConfiguration

pytestmark = pytest.mark.django_db


def test_auto_publication_and_followup(two_classes):
    m = ChatMessage.objects.create(classroom=two_classes.class_a, author=two_classes.user_a,
        text="@班务助手 全班周五18点前交报告，提前两小时提醒。", is_request=True,
        draft={"auto": True}, request_id=uuid.uuid4())
    process_requests()
    m.refresh_from_db()
    assert m.notice_id
    first = m.notice_id
    process_requests()
    m.refresh_from_db()
    assert m.notice_id == first
    m.notice.assignment_set.update(ack_at=timezone.now(), done_at=timezone.now())
    update_followups()
    m.refresh_from_db()
    assert "全部完成" in m.assistant_reply


def test_admin_model_settings(client, django_user_model):
    u = django_user_model.objects.create_superuser("ai-admin", password="pw")
    client.force_login(u)
    fields = {"base_url": "https://example.com/v1", "model": "test", "api_key": "private-key",
              "timeout": 30, "action": "save"}
    response = client.post("/settings/ai/", fields)
    assert response.status_code == 200
    assert "private-key" not in response.content.decode()
    assert ModelConfiguration.objects.get(pk=1).encrypted_key != "private-key"
    client.force_login(django_user_model.objects.create_user("student-settings"))
    assert client.get("/settings/ai/").status_code == 404


def test_agent_handles_mixed_numerals_without_clarification(two_classes):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from apps.workflows.web_notices import preview

    data = preview("请全班同学于2026年11月27日18点前提交校园观察记录，提前两6小时提醒。",
                   two_classes.class_a, datetime(2026, 11, 22, 19, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert data["title"] == "提交校园观察记录"
    assert data["remind_before_minutes"] == 360
    assert data["due_at"] == "2026-11-27T18:00"
    assert "question" not in data
    assert data["decisions"]
