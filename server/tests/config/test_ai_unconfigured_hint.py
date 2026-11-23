"""2-1 AI 未配置或密钥失效时的受控提示：不静默降级，群聊文案明确引导管理员。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet

from apps.interpretation.configuration import active_configuration, cipher
from apps.interpretation.models import ModelConfiguration

pytestmark = pytest.mark.django_db

VALID_KEY = Fernet.generate_key().decode()

PROMPT_TEXT = "请全班同学在周五18点前完成小组讨论记录，具体事项以课堂要求为准。"


def test_preview_reports_when_model_not_configured(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    from django.test import override_settings

    with override_settings(MODEL_BASE_URL="", MODEL_NAME="", MODEL_API_KEY=""):
        from apps.workflows.web_notices import preview

        data = preview(PROMPT_TEXT, two_classes.class_a,
                       datetime(2026, 11, 23, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert "AI 接口未配置" in data["question"]
    assert "这条通知没能自动识别" in data["question"]
    assert "核对并发布" in data["question"]
    assert "请管理员到 AI 设置页填写 API Key" in data["question"]


def test_preview_reports_when_encryption_key_invalid(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = "not-a-valid-fernet-key"
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": "https://example.com/v1", "model": "test-model",
        "timeout": 30, "structured": False,
        "encrypted_key": Fernet(Fernet.generate_key()).encrypt(b"stored").decode()})
    assert cipher() is None
    from apps.workflows.web_notices import preview

    data = preview(PROMPT_TEXT, two_classes.class_a,
                   datetime(2026, 11, 23, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert "AI 接口未配置" in data["question"]


def test_preview_reports_when_ciphertext_undecryptable(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    other = Fernet(Fernet.generate_key())
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": "https://example.com/v1", "model": "test-model",
        "timeout": 30, "structured": False,
        "encrypted_key": other.encrypt(b"old-key").decode()})
    config = active_configuration()
    assert config.api_key == ""
    assert config.needs_rekey is True
    from apps.workflows.web_notices import preview

    data = preview(PROMPT_TEXT, two_classes.class_a,
                   datetime(2026, 11, 23, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert "AI 接口未配置" in data["question"]
    assert "请管理员到 AI 设置页填写 API Key" in data["question"]


def test_chat_request_records_unconfigured_hint(two_classes, settings, monkeypatch):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    import uuid

    from django.test import override_settings

    from apps.console.assistant import process_requests
    from apps.console.models import ChatMessage

    monkeypatch.setattr("apps.interpretation.providers.http_model.get_provider",
                        lambda: type("P", (), {"extract": staticmethod(lambda req: None)})())
    with override_settings(MODEL_BASE_URL="", MODEL_NAME="", MODEL_API_KEY=""):
        message = ChatMessage.objects.create(
            classroom=two_classes.class_a, author=two_classes.user_a,
            text="@班务助手 " + PROMPT_TEXT, is_request=True,
            draft={"auto": True}, request_id=uuid.uuid4())
        process_requests()
    message.refresh_from_db()
    assert message.notice_id is None
    assert "AI 接口未配置" in message.draft["question"]


def test_ai_settings_entry_only_for_admin(client, django_user_model, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    admin = django_user_model.objects.create_superuser("cfg-admin", password="cfg-pass-123456")
    client.force_login(admin)
    assert client.get("/settings/ai/").status_code == 200
    student = django_user_model.objects.create_user("cfg-student", password="cfg-student-12345")
    client.force_login(student)
    assert client.get("/settings/ai/").status_code == 404
