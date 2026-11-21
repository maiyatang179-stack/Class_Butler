from django.core.exceptions import ValidationError
from django.http import Http404

from apps.roster.models import ClassRole, Classroom


def authorized_class_ids(user) -> set:
    if not user.is_authenticated:
        return set()
    if user.is_superuser:
        return set(Classroom.objects.values_list("id", flat=True))
    return set(ClassRole.objects.filter(web_user=user).values_list("classroom_id", flat=True))


def get_authorized_class(user, class_id) -> Classroom:
    try:
        classroom = Classroom.objects.get(pk=class_id)
    except (Classroom.DoesNotExist, ValueError, TypeError, ValidationError) as e:
        raise Http404 from e
    if class_id not in authorized_class_ids(user):
        raise Http404
    return classroom


def list_authorized_classes(user):
    return Classroom.objects.filter(id__in=authorized_class_ids(user)).order_by("name")
