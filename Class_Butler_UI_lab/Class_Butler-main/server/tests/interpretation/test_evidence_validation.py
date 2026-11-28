"""模型输出领域校验：证据子串不符必须拒绝，不得发布编造内容。"""

from datetime import UTC, datetime

import pytest

from apps.interpretation.schemas import ExtractRequest, ExtractResult, PublishItem, validate_result

pytestmark = pytest.mark.django_db


def _request(text="全体同学请在本周五前交家长回执。"):
    return ExtractRequest(text=text, sent_at=datetime(2026, 11, 23, 9, tzinfo=UTC),
                          timezone="Asia/Shanghai", known_groups=["第一组"])


def test_model_output_with_invalid_evidence_rejected():
    result = ExtractResult(
        intent="publish",
        items=[PublishItem(
            title="编造的事项", audience_type="class", audience_label="",
            due_at=datetime(2026, 11, 28, 10, tzinfo=UTC),
            remind_before_minutes=None, submission_method=None,
            evidence="原文中不存在的证据",
        )],
    )
    with pytest.raises(ValueError, match="证据"):
        validate_result(_request(), result)


def test_model_output_with_valid_evidence_accepted():
    result = ExtractResult(
        intent="publish",
        items=[PublishItem(
            title="提交家长回执", audience_type="class", audience_label="",
            due_at=datetime(2026, 11, 28, 10, tzinfo=UTC),
            remind_before_minutes=None, submission_method=None,
            evidence="全体同学请在本周五前交家长回执",
        )],
    )
    assert validate_result(_request(), result) is result
