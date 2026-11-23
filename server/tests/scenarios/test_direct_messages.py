"""群消息模型迁入 chat 应用与班务助手私聊的行为测试。"""

import pytest

from apps.chat.models import ChatMessage
from apps.notices.models import Notice

pytestmark = pytest.mark.django_db


def test_chatmessage_keeps_original_table(two_classes):
    assert ChatMessage._meta.db_table == "console_chatmessage"


def test_notice_reverse_relation_kept(two_classes):
    field = Notice._meta.get_field("chatmessage")
    assert field.related_model is ChatMessage
