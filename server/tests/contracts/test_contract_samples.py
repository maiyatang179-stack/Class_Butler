"""双进程契约测试（server 侧）：contracts/v1 样例经 gateway_api DTO 双向校验。"""

import json
from pathlib import Path

import pytest

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts" / "v1"
SAMPLES = CONTRACTS / "samples"


def load_sample(name: str) -> dict:
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


@pytest.mark.django_db
class TestEventSamples:
    def test_group_event_roundtrip(self):
        from apps.gateway_api.dto import InboundEventModel

        sample = load_sample("event_group.json")
        dto = InboundEventModel.model_validate(sample)
        assert dto.chat_type == "group" and dto.mentioned_bot is True
        assert dto.model_dump() == sample

    def test_direct_event_roundtrip(self):
        from apps.gateway_api.dto import InboundEventModel

        sample = load_sample("event_direct.json")
        dto = InboundEventModel.model_validate(sample)
        assert dto.model_dump() == sample

    def test_extra_field_rejected(self):
        from pydantic import ValidationError

        from apps.gateway_api.dto import InboundEventModel

        sample = load_sample("event_group.json")
        sample["extra"] = 1
        with pytest.raises(ValidationError):
            InboundEventModel.model_validate(sample)


@pytest.mark.django_db
class TestCommandSamples:
    def test_initial_command_fields(self):

        for name in ("command_initial.json", "command_reminder.json", "command_ack.json"):
            sample = load_sample(name)
            assert sample["schema_version"] == 1
            assert sample["action"] == "send_text"
            assert sample["kind"] in ("initial", "reminder", "change", "ack", "clarify")
            assert set(sample["target"]) == {"type", "key"}

    def test_result_samples_roundtrip(self):
        from apps.gateway_api.dto import CommandResultModel

        for name in ("result_accepted.json", "result_failed.json"):
            sample = load_sample(name)
            dto = CommandResultModel.model_validate(sample)
            assert dto.status in ("accepted", "failed", "unknown")


@pytest.mark.django_db
class TestAiSamples:
    def test_ai_sample_intents(self):
        for name, intent in (
            ("ai_publish.json", "publish"),
            ("ai_revise.json", "revise"),
            ("ai_unknown.json", "unknown"),
        ):
            sample = load_sample(name)
            assert sample["intent"] == intent
            assert isinstance(sample["questions"], list)
            if intent == "publish":
                assert sample["items"] and all(
                    item["evidence"] for item in sample["items"]
                )

    def test_ai_payload_has_no_contact_fields(self):
        """协议中不存在任何联系人/发送类字段，模型无权选择好友或执行发送。"""
        forbidden = {"contact_key", "sender_key", "target", "recipients", "friend"}
        for name in ("ai_publish.json", "ai_revise.json", "ai_unknown.json"):
            sample = load_sample(name)
            assert not forbidden & set(sample)
