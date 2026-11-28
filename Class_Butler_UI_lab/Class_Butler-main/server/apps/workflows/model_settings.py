from datetime import timedelta
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.utils import timezone

from apps.interpretation.configuration import RECONFIGURE_MESSAGE, active_configuration, cipher
from apps.interpretation.models import ModelConfiguration
from apps.interpretation.providers.http_model import HttpModelProvider
from apps.interpretation.providers.model_list import ModelListError, list_models
from apps.interpretation.schemas import ExtractRequest

LOCAL_HOSTS = ("localhost", "127.0.0.1")


def normalize_base_url(value: str) -> str:
    """校验并规范 API 基础地址（去掉末尾斜杠）；不合规时抛 ValueError（中文说明）。"""
    value = (value or "").strip().rstrip("/")
    try:
        URLValidator(schemes=["http", "https"])(value)
        url = urlsplit(value)
        _ = url.port  # 端口不是数字或超出范围时抛 ValueError
    except (ValidationError, ValueError):
        raise ValueError("请填写完整的 API 基础地址，例如 https://api.example.com/v1") from None
    if url.username or url.password or url.query or url.fragment:
        raise ValueError("请填写不含账号、参数和片段的基础地址")
    if url.scheme != "https" and url.hostname not in LOCAL_HOSTS:
        raise ValueError("远程模型接口需要 HTTPS")
    return value


def fetch_models(base_url: str, api_key: str, timeout: float) -> list[str]:
    """拉取模型列表供管理员选择，只读不保存。

    api_key 留空时：地址与已保存的相同就用已保存的密钥，否则要求先填写。
    失败时抛 ValueError，消息可直接展示，绝不含密钥。
    """
    url = normalize_base_url(base_url)
    key = (api_key or "").strip()
    if not key:
        config = active_configuration()
        same_url = bool(config.base_url) and url == config.base_url.rstrip("/")
        if same_url and config.needs_rekey:
            raise ValueError(RECONFIGURE_MESSAGE)
        if not config.api_key:
            raise ValueError("请先填写 API Key")
        if not same_url:
            raise ValueError("更换服务地址时请先填写 API Key")
        key = config.api_key
    try:
        return list_models(url, key, timeout)
    except ModelListError as exc:
        raise ValueError(str(exc)) from None


def current():
    config = active_configuration()
    return config, bool(config.api_key)


def configure(data, test=False):
    config = active_configuration()
    if config.needs_rekey and not data["api_key"]:
        raise ValueError(RECONFIGURE_MESSAGE)
    if data["base_url"].rstrip("/") != config.base_url.rstrip("/") and not data["api_key"]:
        raise ValueError("更换服务地址时请重新输入对应 API Key")
    key = data["api_key"] or config.api_key
    if not key:
        raise ValueError("请输入 API Key")
    fernet = cipher()
    if fernet is None:
        raise ValueError("服务器缺少有效的 MODEL_KEY_ENCRYPTION_KEY 加密密钥，无法保存 API Key")
    if test:
        now = timezone.now()
        due = timezone.localtime(now + timedelta(days=3))
        result = HttpModelProvider(data["base_url"], data["model"], key, data["timeout"],
                                   structured=data["structured"]).extract(ExtractRequest(
            text=f"请全班同学在{due:%Y年%m月%d日}18点前提交测试报告，提前一小时提醒。",
            sent_at=now, timezone="Asia/Shanghai"))
        if not result._verified_model or result.intent != "publish":
            raise ValueError("模型未能返回有效通知，请核对地址、模型、密钥与结构化输出选项")
        return
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": data["base_url"].rstrip("/"), "model": data["model"], "timeout": data["timeout"],
        "structured": data["structured"], "encrypted_key": fernet.encrypt(key.encode()).decode()})
