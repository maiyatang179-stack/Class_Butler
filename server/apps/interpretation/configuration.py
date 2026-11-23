"""模型 API Key 的加密存取。

加密使用独立的 MODEL_KEY_ENCRYPTION_KEY（Fernet 密钥，本机 .env 提供），
与 Django SECRET_KEY 完全解耦。密钥缺失或解密失败一律按“未配置 API Key”
受控降级，调用方引导管理员重新填写，绝不抛异常中断 AI 请求，也绝不回显密钥。
"""


from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from apps.interpretation.models import ModelConfiguration

RECONFIGURE_MESSAGE = "数据库中的 API Key 无法解密，请管理员在 AI 设置页重新填写 API Key。"


def cipher():
    secret = (settings.MODEL_KEY_ENCRYPTION_KEY or "").strip()
    if not secret:
        return None
    try:
        return Fernet(secret.encode())
    except (ValueError, TypeError):
        return None


def _decrypt_key(encrypted: str) -> str | None:
    fernet = cipher()
    if fernet is None:
        return None
    try:
        return fernet.decrypt(encrypted.encode()).decode()
    except (InvalidToken, ValueError, TypeError):
        return None


def active_configuration():
    row = ModelConfiguration.objects.filter(pk=1).first()
    if row:
        key = _decrypt_key(row.encrypted_key) if row.encrypted_key else ""
        return row.base_url, row.model, key or "", row.timeout, row.structured
    return (settings.MODEL_BASE_URL, settings.MODEL_NAME, settings.MODEL_API_KEY,
            settings.MODEL_TIMEOUT_SECONDS, settings.MODEL_JSON_SCHEMA)
