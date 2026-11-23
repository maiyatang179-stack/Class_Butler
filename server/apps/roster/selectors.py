"""班委网站使用的班级查询。

页面访问过滤基于 permissions.can_view_class（学生凭班籍也能进入班级页）；
管理类页面在各自视图里再用 can_manage_class 收紧。
"""

from django.core.exceptions import ValidationError
from django.http import Http404

from apps.roster.models import Classroom
from apps.roster.permissions import can_view_class, managed_class_ids


def get_authorized_class(user, class_id) -> Classroom:
    try:
        classroom = Classroom.objects.get(pk=class_id)
    except (Classroom.DoesNotExist, ValueError, TypeError, ValidationError) as e:
        raise Http404 from e
    if not can_view_class(user, classroom):
        raise Http404
    return classroom


def list_authorized_classes(user):
    return Classroom.objects.filter(id__in=managed_class_ids(user)).order_by("name")
