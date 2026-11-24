"""助手对话草稿与消息模型：条件唯一约束、默认值与关联行为。"""

import pytest
from django.db.utils import IntegrityError

from apps.chat.models import AssistantDraft, AssistantTurn
from apps.notices.models import Notice, NoticeRevision

pytestmark = pytest.mark.django_db


def _draft(two_classes, **overrides):
    defaults = dict(user=two_classes.user_a, classroom=two_classes.class_a)
    defaults.update(overrides)
    return AssistantDraft.objects.create(**defaults)


def test_draft_defaults(two_classes):
    draft = _draft(two_classes)
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.template == ""
    assert draft.asking == ""
    assert draft.slots == {}
    assert draft.classroom == two_classes.class_a
    assert draft.notice is None


def test_only_one_open_draft_per_user(two_classes):
    _draft(two_classes)
    with pytest.raises(IntegrityError):
        _draft(two_classes)


def test_open_draft_can_coexist_with_finished(two_classes):
    _draft(two_classes, status=AssistantDraft.STATUS_PUBLISHED)
    _draft(two_classes, status=AssistantDraft.STATUS_DISCARDED)
    collecting = _draft(two_classes)
    assert collecting.status == AssistantDraft.STATUS_COLLECTING
    with pytest.raises(IntegrityError):
        _draft(two_classes, status=AssistantDraft.STATUS_CONFIRMING)


def test_draft_discarded_allows_new_draft(two_classes):
    first = _draft(two_classes)
    first.status = AssistantDraft.STATUS_DISCARDED
    first.save(update_fields=["status"])
    second = _draft(two_classes)
    assert second.status == AssistantDraft.STATUS_COLLECTING


def test_turns_ordered_by_creation(two_classes):
    draft = _draft(two_classes)
    AssistantTurn.objects.create(draft=draft, role=AssistantTurn.ROLE_USER, text="明晚集合")
    AssistantTurn.objects.create(draft=draft, role=AssistantTurn.ROLE_ASSISTANT, text="地点在哪里？")
    turns = list(draft.turns.order_by("id"))
    assert [t.role for t in turns] == ["user", "assistant"]
    assert turns[1].choices == []


def test_notice_template_default_is_other(two_classes):
    notice = Notice.objects.create(
        classroom=two_classes.class_a, short_code="WL-900", created_by="x"
    )
    assert notice.template == "other"
    revision = NoticeRevision.objects.create(
        notice=notice, revision=1, title="旧数据"
    )
    assert revision.details == {}


def test_turn_kind_default_is_reply(two_classes):
    draft = _draft(two_classes)
    turn = AssistantTurn.objects.create(draft=draft, role=AssistantTurn.ROLE_ASSISTANT, text="普通回复")
    assert turn.kind == AssistantTurn.KIND_REPLY
