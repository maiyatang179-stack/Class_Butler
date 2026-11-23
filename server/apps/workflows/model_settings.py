from datetime import timedelta

from django.utils import timezone

from apps.interpretation.configuration import RECONFIGURE_MESSAGE, active_configuration, cipher
from apps.interpretation.models import ModelConfiguration
from apps.interpretation.providers.http_model import HttpModelProvider
from apps.interpretation.schemas import ExtractRequest


def current():
    base, model, key, timeout, structured = active_configuration()
    row = ModelConfiguration.objects.filter(pk=1).first()
    needs_rekey = bool(row and row.encrypted_key and not key)
    return ({"base_url": base, "model": model, "timeout": timeout, "structured": structured},
            bool(key), needs_rekey)


def configure(data, test=False):
    base, model, key, timeout, structured = active_configuration()
    row = ModelConfiguration.objects.filter(pk=1).first()
    if row and row.encrypted_key and not key and not data["api_key"]:
        raise ValueError(RECONFIGURE_MESSAGE)
    if data["base_url"].rstrip("/") != base.rstrip("/") and not data["api_key"]:
        raise ValueError("更换服务地址时请重新输入对应 API Key")
    key = data["api_key"] or key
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
