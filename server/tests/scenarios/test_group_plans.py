from datetime import timedelta

import pytest
from django.http import Http404
from django.utils import timezone

from apps.roster.grouping import change_groups
from apps.roster.models import GroupPlan, Membership
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db


def test_choices_close_and_preserve_task_snapshot(two_classes, django_user_model):
    room = two_classes.class_a
    owner = two_classes.user_a
    member = Membership.objects.filter(classroom=room).select_related("student").first()
    user = django_user_model.objects.create_user("group-student")
    member.student.web_user = user
    member.student.save()
    change_groups(owner, room.pk, {"action": "create", "title": "实训课", "mode": "self", "names": "甲组\n乙组"})
    plan = GroupPlan.objects.get(classroom=room, active=True)
    change_groups(user, room.pk, {"action": "join", "plan_id": plan.pk, "group_name": "甲组"})
    item = PublishItem("报告", "group", "甲组", timezone.now()+timedelta(days=1), 60, "报告")
    notice = publish_notice(classroom_id=room.pk, bot=None, sender_key=owner.username,
                            source_event=None, item=item, web_user=owner)
    assert notice.noticerevision_set.get(revision=1).group_plan_id == plan.pk
    change_groups(owner, room.pk, {"action": "lock", "plan_id": plan.pk})
    with pytest.raises(ValueError):
        change_groups(user, room.pk, {"action": "join", "plan_id": plan.pk, "group_name": "乙组"})
    assert notice.assignment_set.get().student_id == member.student_id
    change_groups(owner, room.pk, {"action": "close", "plan_id": plan.pk})
    member.refresh_from_db()
    assert member.group_key == ""
    assert notice.assignment_set.get().target_group_at_publish == "甲组"
    change_groups(owner, room.pk, {"action": "create", "title": "下一课", "mode": "fixed", "names": "新组"})
    new = GroupPlan.objects.get(classroom=room, active=True)
    with pytest.raises(ValueError):
        change_groups(user, room.pk, {"action": "join", "plan_id": new.pk, "group_name": "新组"})
    with pytest.raises(ValueError):
        change_groups(user, room.pk, {"action": "join", "plan_id": plan.pk, "group_name": "甲组"})
    with pytest.raises(Http404):
        change_groups(two_classes.user_b, room.pk, {"action": "close", "plan_id": new.pk})
    change_groups(owner, room.pk, {"action": "assign", "plan_id": new.pk, f"student_{member.student_id}": "新组"})
    member.refresh_from_db()
    assert member.group_key == "新组"
