"""S2 API Key 独立加密：ModelConfig dataclass、独立密钥加解密、失败受控、不与 SECRET_KEY 关联。"""

import base64
import hashlib

import pytest
from cryptography.fernet import Fernet, InvalidToken

from apps.interpretation.configuration import active_configuration, cipher
from apps.interpretation.models import ModelConfiguration
from apps.workflows.model_settings import configure, current

pytestmark = pytest.mark.django_db

VALID_KEY = Fernet.generate_key().decode()


def _save_row(encrypted: str) -> ModelConfiguration:
    return ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": "https://example.com/v1", "model": "test-model",
        "timeout": 30, "structured": False, "encrypted_key": encrypted})[0]


def _undecryptable_token() -> str:
    return Fernet(Fernet.generate_key()).encrypt(b"other-key").decode()


def _configure_form(api_key="new-secret-key", action="save"):
    return {"base_url": "https://example.com/v1", "model": "test-model",
            "api_key": api_key, "timeout": 30, "structured": False, "action": action}


def test_cipher_uses_independent_key_not_secret_key(settings):
    settings.SECRET_KEY = "unit-secret-key-for-settings"
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    fernet = cipher()
    assert fernet is not None
    derived_from_secret = base64.urlsafe_b64encode(
        hashlib.sha256(b"unit-secret-key-for-settings").digest()).decode()
    assert VALID_KEY != derived_from_secret
    token = fernet.encrypt(b"secret")
    assert Fernet(VALID_KEY.encode()).decrypt(token) == b"secret"
    with pytest.raises(InvalidToken):
        Fernet(derived_from_secret.encode()).decrypt(token)


def test_cipher_returns_none_when_key_missing_or_invalid(settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = ""
    assert cipher() is None
    settings.MODEL_KEY_ENCRYPTION_KEY = "not-a-valid-fernet-key"
    assert cipher() is None


def test_save_and_decrypt_roundtrip(settings):
    settings.SECRET_KEY = "unit-secret-key-for-settings"
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    configure(_configure_form(api_key="roundtrip-secret"))
    row = ModelConfiguration.objects.get(pk=1)
    assert row.encrypted_key != "roundtrip-secret"
    config = active_configuration()
    assert config.api_key == "roundtrip-secret"
    assert config.base_url == "https://example.com/v1"
    assert config.needs_rekey is False


def test_legacy_data_encrypted_with_secret_key_cannot_be_decrypted(settings):
    settings.SECRET_KEY = "unit-secret-key-for-settings"
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    legacy = Fernet(base64.urlsafe_b64encode(
        hashlib.sha256(b"unit-secret-key-for-settings").digest())).encrypt(b"old-key").decode()
    _save_row(legacy)
    config = active_configuration()
    assert config.api_key == ""
    assert config.needs_rekey is True
    _, has_key = current()
    assert has_key is False


def test_decrypt_failure_falls_back_without_crash(settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    _save_row(_undecryptable_token())
    from apps.interpretation.providers.http_model import get_provider
    provider = get_provider()
    assert provider.__class__.__name__ == "DeterministicFallbackProvider"


def test_save_requires_valid_encryption_key(settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = ""
    with pytest.raises(ValueError, match="MODEL_KEY_ENCRYPTION_KEY"):
        configure(_configure_form(api_key="plain-secret"))


def test_rekey_required_when_saved_key_undecryptable_and_input_empty(settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    _save_row(_undecryptable_token())
    with pytest.raises(ValueError, match="重新填写"):
        configure(_configure_form(api_key=""))


def test_admin_page_shows_rekey_hint(client, django_user_model, settings):
    from django.test import Client

    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    _save_row(_undecryptable_token())
    admin = django_user_model.objects.create_superuser("rekey-admin", password="rekey-pass-123456")
    session = Client()
    session.force_login(admin)
    response = session.get("/settings/ai/")
    content = response.content.decode()
    assert "请管理员重新填写" in content or "重新填写 API Key" in content


def test_saved_key_not_readable_from_env_file_only(settings):
    settings.SECRET_KEY = "unit-secret-key-for-settings"
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    configure(_configure_form(api_key="hidden-key-material"))
    row = ModelConfiguration.objects.get(pk=1)
    assert "hidden-key-material" not in row.encrypted_key


def test_active_configuration_queries_database_once(settings, django_assert_num_queries):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    configure(_configure_form(api_key="query-count-secret"))
    with django_assert_num_queries(1):
        config = active_configuration()
    assert config.api_key == "query-count-secret"
