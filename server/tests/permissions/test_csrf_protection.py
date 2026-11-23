"""网站 CSRF 防护：伪造令牌提交群聊消息被拒绝，不产生任何消息。"""

import pytest

from apps.console.models import ChatMessage

pytestmark = pytest.mark.django_db


def test_forged_csrf_token_rejected(two_classes):
    from django.test import Client

    strict = Client(enforce_csrf_checks=True)
    strict.login(username="owner_a", password="pw")
    response = strict.post(
        f"/chats/{two_classes.class_a.id}/",
        data={"text": "大家好", "request_id": "11111111-1111-1111-1111-111111111111",
              "csrfmiddlewaretoken": "forged-token"},
    )
    assert response.status_code == 401, "伪造 CSRF 令牌提交应被拒绝"
    assert not ChatMessage.objects.exists(), "被拒绝的请求不得产生消息"
