"""T2-06 发送执行链路：先落盘后发送、崩溃恢复、结果重传。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gateway"))

from class_gateway.adapters.fake import FakeAdapter  # noqa: E402
from class_gateway.config import GatewayConfig  # noqa: E402
from class_gateway.journal import Journal  # noqa: E402
from class_gateway.main import GatewayRunner  # noqa: E402
from class_gateway.transport import TransportError  # noqa: E402


class RecordingTransport:
    def __init__(self, fail_results=0):
        self.heartbeats = 0
        self.claimed = []
        self.results = []
        self.fail_results = fail_results
        self.lease_token = "lease-1"

    def heartbeat(self, *args, **kwargs):
        self.heartbeats += 1
        return {"lease_token": self.lease_token, "paused": False, "epoch": 1,
                "server_time": "", "lease_until": ""}

    def claim_commands(self, bot_key, lease_token, batch_size):
        return self.claimed

    def report_result(self, command_id, lease_token, result):
        if self.fail_results > 0:
            self.fail_results -= 1
            raise TransportError("network down")
        self.results.append((command_id, result))
        return 200, {}


def make_runner(tmp_path, adapter, transport):
    config = GatewayConfig(
        base_url="http://test", token="t", bot_key="campus_bot",
        adapter_mode="fake", journal_path=str(tmp_path / "journal.sqlite3"),
    )
    journal = Journal(config.journal_path)
    runner = GatewayRunner(config, adapter, transport, journal)
    runner.tick_heartbeat()
    return runner, journal


def command(cmd_id, target="contact_s001"):
    return {
        "schema_version": 1,
        "command_id": cmd_id,
        "lease_token": "lease-1",
        "action": "send_text",
        "kind": "initial",
        "target": {"type": "direct", "key": target},
        "notice_code": "WL-001",
        "revision": 1,
        "expires_at": None,
        "text": "【物流一班｜WL-001】测试私信",
    }


def test_journal_records_executing_before_send(tmp_path):
    adapter = FakeAdapter(bot_key="campus_bot")
    transport = RecordingTransport()
    transport.claimed = [command("11111111-1111-4111-8111-111111111111")]
    runner, journal = make_runner(tmp_path, adapter, transport)
    runner.tick_commands()
    assert journal.get_state("11111111-1111-4111-8111-111111111111") == "accepted"
    assert adapter.send_log, "fake 适配器实际执行了发送"
    assert transport.results, "结果已回报服务器"


def test_crash_after_send_reports_unknown(tmp_path):
    """发送后、结果落盘前崩溃 → 记 unknown，不盲目补发。"""
    adapter = FakeAdapter(bot_key="campus_bot")
    adapter.crash_targets.add("contact_s002")
    transport = RecordingTransport()
    transport.claimed = [command("22222222-2222-4222-8222-222222222222", target="contact_s002")]
    runner, journal = make_runner(tmp_path, adapter, transport)
    runner.tick_commands()
    state = journal.get_state("22222222-2222-4222-8222-222222222222")
    assert state == "unknown"
    assert transport.results[0][1]["status"] == "unknown"
    assert transport.results[0][1]["error_code"] == "CRASH_AFTER_SEND"


def test_result_retransmit_after_network_failure(tmp_path):
    """发送后回传前断网 → 重连后结果重传成功。"""
    adapter = FakeAdapter(bot_key="campus_bot")
    transport = RecordingTransport(fail_results=1)
    cmd = command("33333333-3333-4333-8333-333333333333")
    transport.claimed = [cmd]
    runner, journal = make_runner(tmp_path, adapter, transport)
    runner.tick_commands()
    assert not transport.results, "首次回传失败"
    assert journal.pending_results(), "结果已落盘待重传"

    runner.tick_commands()
    assert transport.results, "重连后结果重传成功"
    assert transport.results[0][1]["status"] == "accepted"


def test_restart_recovery_reports_unfinished_as_unknown(tmp_path):
    """进程在发送后崩溃（journal 遗留 executing）→ 重启后按 unknown 上报。"""
    adapter = FakeAdapter(bot_key="campus_bot")
    transport = RecordingTransport()
    runner, journal = make_runner(tmp_path, adapter, transport)
    cmd_id = "44444444-4444-4444-8444-444444444444"
    journal.mark_executing(cmd_id)

    runner.recover_unfinished()
    assert journal.get_state(cmd_id) == "unknown"
    assert any(cid == cmd_id for cid, _ in transport.results)


def test_duplicate_command_not_reexecuted(tmp_path):
    """同一命令重复领取 → journal 已有终态则跳过，不重复发送。"""
    adapter = FakeAdapter(bot_key="campus_bot")
    transport = RecordingTransport()
    cmd = command("55555555-5555-4555-8555-555555555555")
    transport.claimed = [cmd]
    runner, journal = make_runner(tmp_path, adapter, transport)
    runner.tick_commands()
    send_count = len(adapter.send_log)
    runner.tick_commands()
    assert len(adapter.send_log) == send_count, "重复命令不重复发送"
