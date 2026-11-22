"""WeChatFerry 候选适配器（阶段 5 交付）。

依据 WeChatFerry 公开源码的消息模型与客户端接口设计字段转换；
上游项目已于 2026-07-10 归档，接口存在只证明设计有实现依据。
真实微信适配器须经真机验证后方可启用（见 docs/compatibility_matrix.md），
非官方个人号接入涉及账号受限风险，比赛演示请使用显式标注的模拟模式。
"""

import re
from datetime import UTC, datetime
from queue import Empty
from uuid import NAMESPACE_URL, uuid5

from class_gateway.adapters.base import Adapter, AdapterEvent, LoginStatus, SendOutcome


class WechatFerryAdapter(Adapter):
    def __init__(self, bot_key, wcf):
        super().__init__(bot_key=bot_key)
        self.wcf = wcf
        self.self_id = ""

    @classmethod
    def connect(cls, bot_key):
        try:
            from wcferry import Wcf
        except ImportError as exc:
            raise RuntimeError("真实网关缺少 wcferry，请安装 gateway 的 wechat 可选依赖。") from exc
        return cls(bot_key, Wcf(host="127.0.0.1", block=False))

    def get_login_status(self):
        self.self_id = self.wcf.get_self_wxid() if self.wcf.is_login() else ""
        return LoginStatus(logged_in=bool(self.self_id), fingerprint=self.self_id)

    def poll_events(self):
        if not self.self_id:
            return []
        if not self.wcf.is_receiving_msg() and not self.wcf.enable_receiving_msg():
            raise RuntimeError("微信消息订阅失败")
        events = []
        for _ in range(100):
            try:
                msg = self.wcf.get_msg(block=False)
            except Empty:
                break
            if msg.from_self() or not msg.is_text():
                continue
            group = msg.from_group()
            if group and not msg.is_at(self.self_id):
                continue
            key = msg.roomid if group else msg.sender
            text = msg.content.strip()
            if group:
                text = re.sub(r"^@[^\u2005]+?\u2005\s*|^@\S+\s+", "", text, count=1)
            events.append(AdapterEvent(
                event_id=str(uuid5(NAMESPACE_URL, f"{self.self_id}/{key}/{msg.id}")),
                bot_key=self.bot_key, source_message_id=str(msg.id),
                occurred_at=datetime.fromtimestamp(msg.ts, UTC).isoformat(),
                chat_type="group" if group else "direct", conversation_key=key,
                sender_key=msg.sender, mentioned_bot=bool(group), text=text,
            ))
        return events

    def list_contacts(self):
        return [contact["wxid"] for contact in self.wcf.get_friends()]

    def list_room_members(self, room_key):
        if not re.fullmatch(r"[0-9]+@chatroom", room_key):
            raise ValueError("群标识与微信普通群格式不匹配")
        friends = set(self.list_contacts())
        return [
            {"contact_key": key, "nickname": nickname, "is_friend": key in friends}
            for key, nickname in self.wcf.get_chatroom_members(room_key).items()
        ]

    def send_text(self, target_type, target_key, text):
        status = self.wcf.send_text(text, target_key)
        if status == 0:
            return SendOutcome(status="accepted")
        return SendOutcome(status="failed", error_code=f"WCF_SEND_{status}")
