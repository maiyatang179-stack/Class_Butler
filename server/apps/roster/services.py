from django.db import transaction

from apps.roster.models import AuditEvent, Classroom


def create_classroom(name: str, short_prefix: str, timezone_name: str = "Asia/Shanghai",
                     actor: str = "system", summary: str = "") -> Classroom:
    if Classroom.objects.filter(short_prefix=short_prefix).exists():
        raise ValueError("短码前缀已存在")
    with transaction.atomic():
        classroom = Classroom.objects.create(name=name, short_prefix=short_prefix, timezone=timezone_name)
        AuditEvent.objects.create(
            actor=actor,
            classroom=classroom,
            action="classroom.create",
            object_ref=short_prefix,
            summary=summary or f"创建班级「{name}」",
        )
    return classroom
