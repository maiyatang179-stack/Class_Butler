"""启动、登录检查、心跳、事件泵、领单循环、优雅退出。"""

import logging
import os
import signal
import time
from datetime import UTC, datetime

from class_gateway.adapters.base import Adapter
from class_gateway.config import GatewayConfig
from class_gateway.journal import Journal
from class_gateway.transport import ApiStatusError, Transport, TransportError


def rfc3339_now() -> str:
    return datetime.now(UTC).isoformat()


def build_adapter(config: GatewayConfig) -> Adapter:
    if config.adapter_mode == "wechatferry":
        from class_gateway.adapters.wechatferry import WechatFerryAdapter

        return WechatFerryAdapter.connect(config.bot_key)
    from class_gateway.adapters.fake import FakeAdapter

    fixtures = os.path.join(config.extra.get("fixtures_dir", ""), "events.jsonl")
    fingerprint = os.environ.get("FAKE_FINGERPRINT", "fake-fingerprint-001")
    return FakeAdapter(
        bot_key=config.bot_key, events_file=fixtures if fixtures else None, fingerprint=fingerprint
    )


class GatewayRunner:
    def __init__(self, config: GatewayConfig, adapter: Adapter, transport: Transport, journal: Journal):
        self.config = config
        self.adapter = adapter
        self.transport = transport
        self.journal = journal
        self.instance_id = f"{os.uname().nodename if hasattr(os, 'uname') else os.environ.get('COMPUTERNAME', 'host')}#{os.getpid()}"
        self.epoch = journal.next_epoch()
        self.lease_token = ""
        self.paused = False
        self._stop = False
        self.roster_synced = {}

    def stop(self, *_args) -> None:
        self._stop = True

    # -- 心跳 ---------------------------------------------------------------
    def tick_heartbeat(self, _retry: bool = True) -> bool:
        status = self.adapter.get_login_status()
        if not status.logged_in:
            return False
        try:
            body = self.transport.heartbeat(
                self.config.bot_key, status.fingerprint, self.instance_id, self.epoch,
                adapter_mode=self.config.adapter_mode,
            )
        except TransportError:
            return False
        except ApiStatusError as e:
            if e.code == "LEASE_STALE" and _retry:
                self.epoch = self.journal.next_epoch()
                return self.tick_heartbeat(_retry=False)
            if e.code == "ACCOUNT_SWITCHED":
                print("[警告] 登录账号与授权账号不一致，服务器已暂停领单，请核对账号指纹后重启网关")
                return False
            return False
        self.lease_token = body.get("lease_token", self.lease_token)
        self.paused = bool(body.get("paused", False))
        if not self.paused and self.config.adapter_mode == "wechatferry":
            self.sync_rosters(body.get("rooms", []))
        return True

    def sync_rosters(self, rooms):
        now = time.monotonic()
        self.roster_synced = {k: t for k, t in self.roster_synced.items() if k in rooms}
        for room in rooms:
            if room in self.roster_synced and now - self.roster_synced[room] < 300:
                continue
            try:
                members = self.adapter.list_room_members(room)
                self.transport.report_roster_snapshot(self.config.bot_key, room, members)
            except (ApiStatusError, TransportError, ValueError) as exc:
                logging.getLogger(__name__).warning("群名册同步失败：%s", type(exc).__name__)
                continue
            self.roster_synced[room] = now

    # -- 事件泵 ---------------------------------------------------------------
    def tick_events(self) -> int:
        count = 0
        for event in self.adapter.poll_events():
            payload = event.to_payload()
            try:
                status_code, body = self.transport.report_event(payload)
            except TransportError:
                self.journal.enqueue_outbox("event", payload)
                continue
            except ApiStatusError:
                continue
            self.journal.record_inbound(event.event_id, status_code, body)
            count += 1
        for row_id, kind, payload in self.journal.dequeue_outbox():
            if kind != "event":
                continue
            try:
                status_code, body = self.transport.report_event(payload)
            except (TransportError, ApiStatusError):
                break
            self.journal.record_inbound(payload["event_id"], status_code, body)
            self.journal.drop_outbox(row_id)
        return count

    # -- 领单与发送 -----------------------------------------------------------
    def tick_commands(self) -> int:
        if not self.lease_token or self.paused:
            return 0
        try:
            commands = self.transport.claim_commands(
                self.config.bot_key, self.lease_token, self.config.claim_batch_size
            )
        except (TransportError, ApiStatusError):
            return 0
        network_ok = True
        for command in commands:
            if not self.execute_command(command):
                network_ok = False
        if network_ok:
            for pending in self.journal.pending_results():
                try:
                    self.transport.report_result(pending["command_id"], self.lease_token, pending["result"])
                except (TransportError, ApiStatusError):
                    break
                self.journal.mark_reported(pending["command_id"])
        return len(commands)

    def execute_command(self, command: dict) -> bool:
        command_id = command["command_id"]
        if self.journal.get_state(command_id) in ("accepted", "failed", "unknown"):
            return True
        self.journal.mark_executing(command_id)
        target = command.get("target") or {}
        try:
            outcome = self.adapter.send_text(target.get("type", "direct"), target.get("key", ""), command.get("text", ""))
            result = {
                "status": outcome.status,
                "executed_at": rfc3339_now(),
                "provider_message_id": outcome.provider_message_id,
                "error_code": outcome.error_code,
            }
        except Exception:
            result = {
                "status": "unknown",
                "executed_at": rfc3339_now(),
                "provider_message_id": None,
                "error_code": "CRASH_AFTER_SEND",
            }
        self.journal.mark_result(command_id, result)
        try:
            self.transport.report_result(command_id, self.lease_token, result)
            self.journal.mark_reported(command_id)
            return True
        except (TransportError, ApiStatusError):
            return False

    # -- 恢复 -----------------------------------------------------------------
    def recover_unfinished(self) -> None:
        """启动扫描未完结记录：executing 无结果 → 按 unknown 上报，不盲目补发。"""
        for command_id in self.journal.unfinished_commands():
            result = {
                "status": "unknown",
                "executed_at": rfc3339_now(),
                "provider_message_id": None,
                "error_code": "RESTART_UNFINISHED",
            }
            self.journal.mark_result(command_id, result)
            try:
                self.transport.report_result(command_id, self.lease_token, result)
                self.journal.mark_reported(command_id)
            except (TransportError, ApiStatusError):
                pass

    # -- 主循环 -----------------------------------------------------------------
    def run(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)
        while not self._stop:
            if self.tick_heartbeat():
                self.recover_unfinished()
                self.tick_events()
                self.tick_commands()
            time.sleep(self.config.poll_interval)


def main() -> int:
    config = GatewayConfig.from_env()
    adapter = build_adapter(config)
    transport = Transport(config.base_url, config.token)
    journal = Journal(config.journal_path)
    mode_tag = "[模拟]" if config.adapter_mode == "fake" else "[真实]"
    print(f"{mode_tag} 班务助手接入进程启动：bot={config.bot_key} mode={config.adapter_mode}")
    runner = GatewayRunner(config, adapter, transport, journal)
    try:
        runner.run()
    finally:
        journal.close()
        transport.close()
    return 0
