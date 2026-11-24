"""网站助手跟进与 AI 设置：发布后的群聊摘要、AI 设置页权限。"""

import pytest
from django.utils import timezone

from apps.chat.models import ChatMessage
from apps.interpretation.models import ModelConfiguration

pytestmark = pytest.mark.django_db


def test_assistant_publish_and_followup(two_classes):
    from apps.workflows.assistant_flow import (
        choose_template,
        confirm,
        discard,  # noqa: F401
        handle_text,
        start_or_resume,
    )

    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework")
    draft = handle_text(draft, "全班周五18点前交报告，提前两小时提醒。", timezone.now())
    if draft.status != "confirming":
        draft = handle_text(draft, "11月28日 18:00", timezone.now())
    result = confirm(draft, two_classes.user_a)
    assert result.notice is not None

    m = ChatMessage.objects.get(notice=result.notice)
    m.notice.assignment_set.update(ack_at=timezone.now(), done_at=timezone.now())
    from apps.console.assistant import update_followups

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
