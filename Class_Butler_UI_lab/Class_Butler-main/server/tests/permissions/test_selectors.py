"""阶段 1 验收：授权查询互不越界（AC-3 selectors/permissions 层）。"""

import pytest

pytestmark = pytest.mark.django_db


def test_owner_sees_only_own_class(two_classes):
    from apps.roster.selectors import list_authorized_classes

    assert list(c.id for c in list_authorized_classes(two_classes.user_a)) == [
        two_classes.class_a.id
    ]


def test_cross_class_access_returns_404(two_classes):
    from django.http import Http404

    from apps.roster.selectors import get_authorized_class

    with pytest.raises(Http404):
        get_authorized_class(two_classes.user_a, two_classes.class_b.id)
    with pytest.raises(Http404):
        get_authorized_class(two_classes.user_b, two_classes.class_a.id)


def test_unknown_or_malformed_id_returns_404(two_classes):
    from django.http import Http404

    from apps.roster.selectors import get_authorized_class

    for bad in ("00000000-0000-0000-0000-000000000000", "not-a-uuid", ""):
        with pytest.raises(Http404):
            get_authorized_class(two_classes.user_a, bad)


def test_superuser_sees_all(two_classes, django_user_model):
    admin = django_user_model.objects.create_superuser("root", password="pw")
    from apps.roster.permissions import managed_class_ids

    ids = managed_class_ids(admin)
    assert {two_classes.class_a.id, two_classes.class_b.id} <= ids


def test_unauthenticated_sees_nothing(two_classes, django_user_model):
    from django.contrib.auth.models import AnonymousUser

    from apps.roster.permissions import managed_class_ids

    assert managed_class_ids(AnonymousUser()) == set()


def test_monitor_role_scoped_to_own_class(two_classes):
    from apps.roster.permissions import managed_class_ids

    assert managed_class_ids(two_classes.teacher_a) == {two_classes.class_a.id}


def test_view_class_requires_role_or_membership(two_classes, django_user_model):
    from apps.roster.permissions import can_view_class

    student = django_user_model.objects.create_user("viewer-student", password="pw")
    assert not can_view_class(student, two_classes.class_a)
    from apps.roster.models import Membership, Student

    s = Student.objects.create(student_no="V001", name="旁听", web_user=student)
    Membership.objects.create(classroom=two_classes.class_a, student=s)
    assert can_view_class(student, two_classes.class_a)
    assert not can_view_class(student, two_classes.class_b)

def test_class_teachers_returns_only_teachers(two_classes, django_user_model):
    """D-1：class_teachers 只返回本班全部老师，不含学委与学生；空班返回空。"""
    from apps.roster.models import ClassRole
    from apps.roster.selectors import class_teachers

    extra = django_user_model.objects.create_user("teacher_extra", password="pw")
    ClassRole.objects.create(
        classroom=two_classes.class_a, web_user=extra, role=ClassRole.ROLE_TEACHER
    )
    teachers = class_teachers(two_classes.class_a)
    assert set(teachers) == {two_classes.user_a, extra}, "应返回本班全部老师（含增配的第二位）"
    assert two_classes.teacher_a not in teachers, "学委不算本班老师"
    assert two_classes.user_b not in teachers, "别班老师不算本班老师"

    from apps.roster import services as roster_services

    empty = roster_services.create_classroom("空班", "EM")
    assert class_teachers(empty) == []
