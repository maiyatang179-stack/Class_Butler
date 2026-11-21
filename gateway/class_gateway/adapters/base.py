from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime


def rfc3339_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class AdapterEvent:
    schema_version: int = 1
    event_id: str = ""
    bot_key: str = ""
    source_message_id: str = ""
    occurred_at: str = ""
    chat_type: str = "group"
    conversation_key: str = ""
    sender_key: str = ""
    mentioned_bot: bool = False
    text: str = ""

    def to_payload(self) -> dict:
        return asdict(self)


@dataclass
class SendOutcome:
    status: str
    provider_message_id: str | None = None
    error_code: str | None = None


@dataclass
class LoginStatus:
    logged_in: bool = False
    fingerprint: str = ""


@dataclass
class Adapter(ABC):
    """接入能力协议：新增接入插件只需实现以下五项能力。"""

    bot_key: str = ""
    send_log: list = field(default_factory=list)
    post_send_hook: object = None

    @abstractmethod
    def poll_events(self) -> list[AdapterEvent]:
        """接收消息（含 @ 检测语义：mentioned_bot 仅真实 @ 为 True）。"""

    @abstractmethod
    def list_room_members(self, room_key: str) -> list[dict]:
        """列群成员：[{contact_key, nickname, is_friend}]"""

    @abstractmethod
    def list_contacts(self) -> list[str]:
        """列好友 contact_key。"""

    @abstractmethod
    def send_text(self, target_type: str, target_key: str, text: str) -> SendOutcome:
        """发送文本：确定成功 / 确定失败 / 异常三态。"""

    @abstractmethod
    def get_login_status(self) -> LoginStatus:
        """查询登录状态。"""
