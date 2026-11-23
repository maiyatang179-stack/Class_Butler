"""群消息模型迁入 chat 应用与班务助手私聊的行为测试。"""

import pytest

from apps.chat.models import KIND_CHOICES, ChatMessage, DirectMessage
from apps.notices.models import Assignment, Notice
from apps.roster.models import Membership

pytestmark = pytest.mark.django_db


def test_chatmessage_keeps_original_table(two_classes):
    assert ChatMessage._meta.db_table == "console_chatmessage"


def test_notice_reverse_relation_kept(two_classes):
    field = Notice._meta.get_field("chatmessage")
    assert field.related_model is ChatMessage


def _assignment(two_classes):
    membership = Membership.objects.filter(classroom=two_classes.class_a).first()
    notice = Notice.objects.create(
        classroom=two_classes.class_a, short_code="WL-001", current_revision=1
    )
    return Assignment.objects.create(
        notice=notice, student=membership.student, classroom=two_classes.class_a
    )


def test_directmessage_fields_and_choices(two_classes):
    assert dict(KIND_CHOICES).keys() == {"new", "change", "cancel", "remind"}
    assert DirectMessage._meta.get_field("notice").null
    assert DirectMessage._meta.get_field("assignment").null
    assert DirectMessage._meta.get_field("read_at").null
    index_fields = [idx.fields for idx in DirectMessage._meta.indexes]
    assert ["recipient", "-created_at"] in index_fields
    constraint_names = {c.name for c in DirectMessage._meta.constraints}
    assert "uniq_direct_message_delivery" in constraint_names


def test_directmessage_delivery_unique_via_get_or_create(two_classes):
    assignment = _assignment(two_classes)
    DirectMessage.objects.get_or_create(
        assignment=assignment,
        kind="new",
        notice_revision=1,
        defaults={
            "recipient": two_classes.user_a,
            "classroom": two_classes.class_a,
            "notice": assignment.notice,
            "text": "第一条",
        },
    )
    _, created = DirectMessage.objects.get_or_create(
        assignment=assignment,
        kind="new",
        notice_revision=1,
        defaults={
            "recipient": two_classes.user_a,
            "classroom": two_classes.class_a,
            "notice": assignment.notice,
            "text": "第二条",
        },
    )
    assert not created
    assert DirectMessage.objects.count() == 1


def test_directmessage_ordering_oldest_first(two_classes):
    assignment = _assignment(two_classes)
    first = DirectMessage.objects.create(
        recipient=two_classes.user_a,
        classroom=two_classes.class_a,
        notice=assignment.notice,
        assignment=assignment,
        kind="new",
        text="旧",
    )
    second = DirectMessage.objects.create(
        recipient=two_classes.user_a,
        classroom=two_classes.class_a,
        notice=assignment.notice,
        assignment=assignment,
        kind="change",
        text="新",
    )
    ordered = list(DirectMessage.objects.order_by("created_at"))
    assert ordered == [first, second]
    assert DirectMessage.objects.order_by("-created_at").first() == second
