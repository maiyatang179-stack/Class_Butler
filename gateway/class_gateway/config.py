import os
from dataclasses import dataclass, field


@dataclass
class GatewayConfig:
    base_url: str
    token: str
    bot_key: str
    adapter_mode: str = "fake"
    journal_path: str = "gateway_journal.sqlite3"
    heartbeat_interval: float = 15.0
    poll_interval: float = 5.0
    claim_batch_size: int = 10
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        return cls(
            base_url=os.environ.get("GATEWAY_BASE_URL", "http://127.0.0.1:8000"),
            token=os.environ.get("GATEWAY_TOKEN", ""),
            bot_key=os.environ.get("BOT_KEY", "campus_bot"),
            adapter_mode=os.environ.get("ADAPTER_MODE", "fake"),
            journal_path=os.environ.get("JOURNAL_PATH", "gateway_journal.sqlite3"),
            heartbeat_interval=float(os.environ.get("HEARTBEAT_INTERVAL", "15")),
            poll_interval=float(os.environ.get("POLL_INTERVAL", "5")),
            claim_batch_size=int(os.environ.get("CLAIM_BATCH_SIZE", "10")),
            extra={"fixtures_dir": os.environ.get("FIXTURES_DIR", "")},
        )
