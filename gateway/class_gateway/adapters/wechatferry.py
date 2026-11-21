"""WeChatFerry 候选适配器（阶段 5 交付）。

依据 WeChatFerry 公开源码的消息模型与客户端接口设计字段转换；
上游项目已于 2026-07-10 归档，接口存在只证明设计有实现依据。
真实微信适配器须经真机验证后方可启用（见 docs/compatibility_matrix.md），
非官方个人号接入涉及账号受限风险，比赛演示请使用显式标注的模拟模式。
"""

from datetime import UTC, datetime

from class_gateway.adapters.base import Adapter, AdapterEvent, LoginStatus, SendOutcome

AT_MESSAGE_TYPE = 20037  # WeChatFerry：被 @ 的群消息类型；手打昵称与 @所有人 不属于该类型


def ts_to_rfc3339(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


def translate_message(msg, bot_key: str) -> AdapterEvent | None:
    """wcferry 消息模型 → AdapterEvent。

    - 过滤自发消息（from_self）
    - 群消息：chat_type=group，conversation_key=roomid
    - 私聊：chat_type=direct，conversation_key=sender
    - @ 检测语义：仅真实 @（AT 消息类型）置 mentioned_bot=True
    - 返回 None 表示无关消息（无关群聊、非业务私聊由上层过滤）
    """
    if msg.from_self():
        return None
    is_group = bool(getattr(msg, "from_group", lambda: False)())
    return AdapterEvent(
        schema_version=1,
        event_id=f"wcf-{msg.id}",
        bot_key=bot_key,
        source_message_id=str(msg.id),
        occurred_at=ts_to_rfc3339(int(getattr(msg, "ts", 0) or 0)),
        chat_type="group" if is_group else "direct",
        conversation_key=msg.roomid if is_group else msg.sender,
        sender_key=msg.sender,
        mentioned_bot=(int(getattr(msg, "type", 0) or 0) == AT_MESSAGE_TYPE),
        text=str(getattr(msg, "content", "") or ""),
    )


def translate_send_result(ret: int) -> SendOutcome:
    """发送返回码 → 确定成功 / 确定失败 / 异常三态。"""
    if ret == 0:
        return SendOutcome(status="failed", error_code="SEND_REJECTED")
    if ret > 0:
        return SendOutcome(status="accepted", provider_message_id=str(ret))
    raise RuntimeError(f"wcferry send returned {ret}")


class WechatFerryAdapter(Adapter):
    def __init__(self, bot_key: str, wcf=None):
        super().__init__(bot_key=bot_key)
        self.wcf = wcf

    def poll_events(self) -> list[AdapterEvent]:
        if self.wcf is None:
            return []
        events = []
        for msg in self.wcf.get_messages():
            event = translate_message(msg, self.bot_key)
            if event is not None:
                events.append(event)
        return events

    def list_room_members(self, room_key: str) -> list[dict]:
        if self.wcf is None:
            return []
        members = []
        for contact in self.wcf.get_chatroom_members(room_key):
            members.append(
                {
                    "contact_key": contact.get("wxid", ""),
                    "nickname": contact.get("name", ""),
                    "is_friend": contact.get("is_friend", False),
                }
            )
        return members

    def list_contacts(self) -> list[str]:
        if self.wcf is None:
            return []
        return [c.get("wxid", "") for c in self.wcf.get_contacts()]

    def send_text(self, target_type: str, target_key: str, text: str) -> SendOutcome:
        if self.wcf is None:
            raise RuntimeError("wcferry 未初始化，须先通过真机能力试验")
        ret = self.wcf.send_text(text, target_key)
        return translate_send_result(ret)

    def get_login_status(self) -> LoginStatus:
        if self.wcf is None:
            return LoginStatus(logged_in=False, fingerprint="")
        info = self.wcf.get_user_info()
        return LoginStatus(logged_in=True, fingerprint=str(info.get("wxid", "")))
