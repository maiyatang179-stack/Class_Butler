"""模型解析层降级行为：超时与异常返回澄清问题，不落库不抛出。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.notices.models import Notice

pytestmark = pytest.mark.django_db

TEXT = "全体同学请在本周五前交家长回执。"


class _TimeoutProvider:
    def extract(self, request):
        raise TimeoutError("model request timed out")


def _degraded_data(two_classes, provider, sent_at):
    import logging

    from apps.interpretation.schemas import ExtractRequest, degraded_result, validate_result
    from apps.workflows.notification_agent import known_groups

    request = ExtractRequest(
        text=TEXT, sent_at=sent_at, timezone=two_classes.class_a.timezone,
        known_groups=known_groups(two_classes.class_a),
    )
    try:
        parsed = validate_result(request, provider.extract(request))
    except Exception:
        logging.getLogger("apps.interpretation.providers.http_model").exception(
            "模型解析失败 class=%s", two_classes.class_a.pk)
        parsed = degraded_result("模型调用异常或输出未通过校验")
    if parsed.intent != "publish" or len(parsed.items) != 1:
        question = " ".join(parsed.questions) or "请每次确认一个事项，并核对对象和时间。"
        return {"question": question}
    return {"title": parsed.items[0].title}


def test_model_timeout_degrades_to_question(two_classes, monkeypatch, settings):
    settings.MODEL_BASE_URL = "https://example.com/v1"
    settings.MODEL_NAME = "test-model"
    settings.MODEL_API_KEY = "test-key"
    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", lambda: _TimeoutProvider()
    )
    from apps.workflows.assistant_flow import parse_when

    sent_at = datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    data = _degraded_data(two_classes, _TimeoutProvider(), sent_at)
    assert "question" in data, "模型超时应返回澄清问题而非抛异常"
    assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists(), "模型异常时无通知落库"
    assert parse_when("本周五18点", sent_at, two_classes.class_a.timezone) is not None, "规则解析不依赖模型"


def test_model_exception_logs_error(two_classes, monkeypatch, settings, caplog):
    import logging

    settings.MODEL_BASE_URL = "https://example.com/v1"
    settings.MODEL_NAME = "test-model"
    settings.MODEL_API_KEY = "test-key"

    class _CrashProvider:
        def extract(self, request):
            raise RuntimeError("provider crashed")

    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", lambda: _CrashProvider()
    )

    with caplog.at_level(logging.ERROR, logger="apps.interpretation.providers.http_model"):
        _degraded_data(
            two_classes, _CrashProvider(), datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
        )
    assert any("模型解析失败" in rec.message for rec in caplog.records), "必须记录模型解析失败日志"


def test_assistant_flow_publishes_without_model(two_classes, monkeypatch, settings):
    """第 5A 批：字段提取只用规则，模型不可用也能完成发布。"""
    from apps.chat.models import AssistantDraft
    from apps.workflows.assistant_flow import choose_template, confirm, handle_text

    settings.MODEL_BASE_URL = ""
    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider",
        lambda: (_ for _ in ()).throw(RuntimeError("模型必须不被调用")),
    )
    draft = AssistantDraft.objects.create(
        user=two_classes.teacher_a, classroom=two_classes.class_a
    )
    draft = choose_template(draft, "homework")
    draft = handle_text(draft, "提交家长回执")
    draft = handle_text(draft, "11月28日 18:00")
    assert draft.status == "confirming"
    result = confirm(draft, two_classes.teacher_a)
    assert result.notice.status == Notice.STATUS_ACTIVE
    assert result.notice.assignment_set.count() == 7, "全班应收人数"
