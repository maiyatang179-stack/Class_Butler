from queue import Empty
from unittest.mock import Mock

from class_gateway.adapters.wechatferry import WechatFerryAdapter


def test_wcf_contract_group_filter_members_and_send():
    client = Mock()
    client.get_self_wxid.return_value = "bot"
    adapter = WechatFerryAdapter("campus", client)
    assert adapter.get_login_status().fingerprint == "bot"
    msg = Mock(id=12, roomid="23@chatroom", sender="teacher", ts=1, content="@班务助手　发布")
    msg.from_self.return_value = False
    msg.from_group.return_value = True
    msg.is_at.side_effect = [False, True]
    client.get_msg.side_effect = [msg, msg, Empty()]
    events = adapter.poll_events()
    assert len(events) == 1 and events[0].text == "发布"
    msg.is_at.assert_called_with("bot")
    client.get_friends.return_value = [{"wxid": "s1"}]
    client.get_chatroom_members.return_value = {"s1": "张同学", "s2": "李同学"}
    assert [m["is_friend"] for m in adapter.list_room_members("23@chatroom")] == [True, False]
    client.send_text.side_effect = [0, 1]
    assert adapter.send_text("direct", "s1", "提醒").status == "accepted"
    assert adapter.send_text("direct", "s1", "提醒").status == "failed"
