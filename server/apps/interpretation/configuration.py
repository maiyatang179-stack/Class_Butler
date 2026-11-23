"""模型 API Key 的加密存取与配置读取。

加密使用独立的 MODEL_KEY_ENCRYPTION_KEY（Fernet 密钥，本机 .env 提供），
与 Django SECRET_KEY 完全解耦。密钥缺失或解密失败一律按“API Key 不可用”
受控降级（needs_rekey=True），调用方引导管理员重新填写，绝不抛异常中断
AI 请求，也绝不回显密钥。
"""

from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from apps.interpretation.models import ModelConfiguration

RECONFIGURE_MESSAGE = "数据库中的 API Key 无法解密，请管理员在 AI 设置页重新填写 API Key。"

AI_UNCONFIGURED_MESSAGE = (
    "AI 接口未配置，这条通知没能自动识别。请点“核对并发布”手动填写，"
    "或请管理员到 AI 设置页填写 API Key。"
)


@dataclass
class ModelConfig:
    base_url: str
    model: str
    api_key: str
    timeout: float
    structured: bool
    needs_rekey: bool = False

    @property
    def ready(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)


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


def active_configuration() -> ModelConfig:
    row = ModelConfiguration.objects.filter(pk=1).first()
    if row:
        key = _decrypt_key(row.encrypted_key) if row.encrypted_key else ""
        return ModelConfig(
            base_url=row.base_url, model=row.model, api_key=key or "",
            timeout=row.timeout, structured=row.structured,
            needs_rekey=bool(row.encrypted_key and not key),
        )
    return ModelConfig(
        base_url=settings.MODEL_BASE_URL, model=settings.MODEL_NAME,
        api_key=settings.MODEL_API_KEY, timeout=settings.MODEL_TIMEOUT_SECONDS,
        structured=settings.MODEL_JSON_SCHEMA,
    )
