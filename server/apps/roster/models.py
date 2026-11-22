import uuid

from django.conf import settings
from django.db import models


class BotAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot_key = models.CharField(max_length=64, unique=True)
    account_fingerprint = models.CharField(max_length=128, blank=True)
    token_hash = models.CharField(max_length=128, blank=True)
    paused = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.bot_key


class Classroom(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=128)
    short_prefix = models.CharField(max_length=8, unique=True)
    timezone = models.CharField(max_length=64, default="Asia/Shanghai")
    next_seq = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name}({self.short_prefix})"


class RoomBinding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    room_key = models.CharField(max_length=128)
    room_name = models.CharField(max_length=255, blank=True)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bot", "room_key"],
                condition=models.Q(active=True),
                name="uniq_active_room_per_bot",
            )
        ]
        indexes = [models.Index(fields=["bot", "room_key"])]

    def __str__(self):
        return f"{self.bot.bot_key}:{self.room_key}->{self.classroom.short_prefix}"


class Student(models.Model):
    web_user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="student_profile")
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student_no = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name}({self.student_no})"


class Membership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    group_key = models.CharField(max_length=64, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "student"], name="uniq_membership_per_class")
        ]

    def __str__(self):
        return f"{self.classroom.short_prefix}:{self.student.student_no}"


class ContactBinding(models.Model):
    STATUS_PENDING = "pending"
    STATUS_VERIFIED = "verified"
    STATUS_CONFLICT = "conflict"
    STATUS_INVALID = "invalid"
    STATUS_CHOICES = [
        (STATUS_PENDING, "待确认"),
        (STATUS_VERIFIED, "已确认"),
        (STATUS_CONFLICT, "联系人冲突"),
        (STATUS_INVALID, "已失效"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    contact_key = models.CharField(max_length=128)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bot", "contact_key"],
                condition=models.Q(status="verified"),
                name="uniq_verified_contact_per_bot",
            ),
            models.UniqueConstraint(
                fields=["bot", "student"],
                condition=models.Q(status="verified"),
                name="uniq_verified_student_per_bot",
            ),
        ]
        indexes = [models.Index(fields=["bot", "contact_key"])]

    def __str__(self):
        return f"{self.bot.bot_key}:{self.contact_key}->{self.student.student_no}({self.status})"


class ClassRole(models.Model):
    ROLE_OWNER = "owner"
    ROLE_PUBLISHER = "publisher"
    ROLE_CHOICES = [(ROLE_OWNER, "班级负责人"), (ROLE_PUBLISHER, "授权发布人")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    web_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT, null=True, blank=True)
    sender_key = models.CharField(max_length=128, blank=True)
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "web_user"], name="uniq_class_web_user"),
            models.UniqueConstraint(fields=["classroom", "bot", "sender_key"], name="uniq_class_bot_sender"),
        ]

    def __str__(self):
        return f"{self.classroom.short_prefix}:{self.sender_key or self.web_user}({self.role})"


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.CharField(max_length=128)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=255, blank=True)
    trace_id = models.CharField(max_length=64, blank=True)
    summary = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["classroom", "action"])]

    def __str__(self):
        return f"{self.action}:{self.object_ref}"


class GroupPlan(models.Model):
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    title = models.CharField(max_length=100)
    mode = models.CharField(max_length=12, choices=[("self", "学生自选"), ("fixed", "指定分组")])
    names = models.JSONField(default=list)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["classroom"], condition=models.Q(active=True),
                                              name="one_active_group_plan")]


class GroupChoice(models.Model):
    plan = models.ForeignKey(GroupPlan, on_delete=models.PROTECT)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    group_name = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "student"], name="one_choice_per_plan")]
