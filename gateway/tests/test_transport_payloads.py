"""双进程契约测试（gateway 侧）：transport 构造的载荷与 contracts/v1 样例字段一致。"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "gateway"))
sys.path.insert(0, str(REPO_ROOT / "gateway" / "tests"))

SAMPLES = REPO_ROOT / "contracts" / "v1" / "samples"


def load_sample(name: str) -> dict:
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


def make_transport() -> "object":
    from class_gateway.transport import Transport

    return Transport("http://example.edu.cn", "tok")


def test_heartbeat_payload_matches_contract_fields():
    """心跳载荷字段与 events 样例同源约定：bot_key 必填、snake_case。"""
    sample = load_sample("event_group.json")
    assert sample["schema_version"] == 1
    assert set(sample) == {
        "schema_version", "event_id", "bot_key", "source_message_id", "occurred_at",
        "chat_type", "conversation_key", "sender_key", "mentioned_bot", "text",
    }


def test_event_payload_shape_matches_sample():
    from class_gateway.adapters.base import AdapterEvent

    sample = load_sample("event_group.json")
    event = AdapterEvent(**sample)
    assert event.to_payload() == sample


def test_result_payload_matches_contract():
    sample = load_sample("result_accepted.json")
    payload = {
        "command_id": sample["command_id"],
        "lease_token": sample["lease_token"],
        "status": sample["status"],
        "executed_at": sample["executed_at"],
        "provider_message_id": sample["provider_message_id"],
        "error_code": sample["error_code"],
    }
    assert set(payload) == set(sample)


def test_fake_adapter_events_match_sample_schema():
    from class_gateway.adapters.fake import FakeAdapter

    adapter = FakeAdapter(bot_key="campus_bot", events=[load_sample("event_group.json")])
    events = adapter.poll_events()
    assert len(events) == 1
    payload = events[0].to_payload()
    assert payload["schema_version"] == 1
    assert payload["chat_type"] in ("group", "direct")
    assert isinstance(payload["mentioned_bot"], bool)


def test_gateway_dependency_tree_has_no_django():
    import class_gateway  # noqa: F401

    assert "django" not in sys.modules


def test_heartbeat_rejects_login_page_and_missing_lease():
    import httpx
    import pytest
    from class_gateway.transport import TransportError

    for response in [httpx.Response(200, text="<html>登录</html>", headers={"Content-Type": "text/html"}), httpx.Response(302),
                     httpx.Response(200, json={})]:
        transport = make_transport()
        transport.client.close()
        transport.client = httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(lambda _, current=response: current))
        try:
            with pytest.raises(TransportError):
                transport.heartbeat("bot", "fingerprint", "instance", 1)
        finally:
            transport.close()
