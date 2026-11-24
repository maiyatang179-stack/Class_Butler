"""2-1 AI 未配置或密钥失效时的受控提示：不静默降级，明确引导管理员。"""

import pytest
from cryptography.fernet import Fernet

from apps.interpretation.configuration import AI_UNCONFIGURED_MESSAGE, active_configuration, cipher
from apps.interpretation.models import ModelConfiguration

pytestmark = pytest.mark.django_db

VALID_KEY = Fernet.generate_key().decode()


def test_configuration_reports_when_model_not_configured(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    from django.test import override_settings

    with override_settings(MODEL_BASE_URL="", MODEL_NAME="", MODEL_API_KEY=""):
        config = active_configuration()
    assert not config.ready
    assert "AI 接口未配置" in AI_UNCONFIGURED_MESSAGE, "受控提示须说明 AI 未配置"
    assert "AI 设置页" in AI_UNCONFIGURED_MESSAGE, "受控提示须引导管理员到设置页"


def test_configuration_reports_when_encryption_key_invalid(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = "not-a-valid-fernet-key"
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": "https://example.com/v1", "model": "test-model",
        "timeout": 30, "structured": False,
        "encrypted_key": Fernet(Fernet.generate_key()).encrypt(b"stored").decode()})
    assert cipher() is None


def test_configuration_reports_when_ciphertext_undecryptable(two_classes, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    other = Fernet(Fernet.generate_key())
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": "https://example.com/v1", "model": "test-model",
        "timeout": 30, "structured": False,
        "encrypted_key": other.encrypt(b"old-key").decode()})
    config = active_configuration()
    assert config.api_key == ""
    assert config.needs_rekey is True


def test_ai_settings_entry_only_for_admin(client, django_user_model, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    admin = django_user_model.objects.create_superuser("cfg-admin", password="cfg-pass-123456")
    client.force_login(admin)
    assert client.get("/settings/ai/").status_code == 200
    student = django_user_model.objects.create_user("cfg-student", password="cfg-student-12345")
    client.force_login(student)
    assert client.get("/settings/ai/").status_code == 404
