"""fake 适配器：按夹具回放合成事件，发送仅记录日志不触达微信。"""

import json
import os
import uuid

from class_gateway.adapters.base import Adapter, AdapterEvent, LoginStatus, SendOutcome, rfc3339_now


class FakeAdapter(Adapter):
    def __init__(
        self,
        bot_key: str,
        events_file: str | None = None,
        events: list[dict] | None = None,
        fingerprint: str = "fake-fingerprint-001",
    ):
        super().__init__(bot_key=bot_key)
        self.queue: list[AdapterEvent] = []
        self.fail_targets: set[str] = set()
        self.crash_targets: set[str] = set()
        self.members: dict[str, list[dict]] = {}
        self.contacts: list[str] = []
        self.fingerprint = fingerprint
        if events_file:
            self.load_events_file(events_file)
        elif events:
            self.load_events(events)

    def load_events_file(self, path: str) -> None:
        if not os.path.exists(path):
            return
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.load_events(rows)

    def load_events(self, rows: list[dict]) -> None:
        for row in rows:
            payload = dict(row)
            payload.setdefault("event_id", str(uuid.uuid4()))
            payload.setdefault("bot_key", self.bot_key)
            payload.setdefault("occurred_at", rfc3339_now())
            self.queue.append(AdapterEvent(**payload))

    def push_event(self, **kwargs) -> AdapterEvent:
        kwargs.setdefault("schema_version", 1)
        kwargs.setdefault("event_id", str(uuid.uuid4()))
        kwargs.setdefault("bot_key", self.bot_key)
        kwargs.setdefault("occurred_at", rfc3339_now())
        event = AdapterEvent(**kwargs)
        self.queue.append(event)
        return event

    def poll_events(self) -> list[AdapterEvent]:
        batch, self.queue = self.queue, []
        return batch

    def list_room_members(self, room_key: str) -> list[dict]:
        return self.members.get(room_key, [])

    def list_contacts(self) -> list[str]:
        return list(self.contacts)

    def send_text(self, target_type: str, target_key: str, text: str) -> SendOutcome:
        if target_key in self.fail_targets:
            self.send_log.append({"target": target_key, "text": text, "status": "failed"})
            return SendOutcome(status="failed", error_code="SEND_REJECTED")
        self.send_log.append({"target": target_key, "text": text, "status": "accepted"})
        if self.post_send_hook is not None:
            self.post_send_hook(target_key, text)
        if target_key in self.crash_targets:
            raise RuntimeError("simulated crash after send")
        return SendOutcome(status="accepted", provider_message_id=f"fake_{uuid.uuid4().hex[:12]}")

    def get_login_status(self) -> LoginStatus:
        return LoginStatus(logged_in=True, fingerprint=self.fingerprint)
