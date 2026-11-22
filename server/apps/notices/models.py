import uuid

from django.db import models

from apps.roster.models import Classroom, Student


class Notice(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_ACTIVE = "active"
    STATUS_CANCELLED = "cancelled"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "草稿"),
        (STATUS_ACTIVE, "已发布"),
        (STATUS_CANCELLED, "已取消"),
        (STATUS_CLOSED, "已归档"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    short_code = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    current_revision = models.IntegerField(default=0)
    created_by = models.CharField(max_length=128, blank=True)
    source_event = models.ForeignKey("delivery.InboxEvent", on_delete=models.PROTECT, null=True, blank=True)
    pending_questions = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.short_code


class NoticeRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notice = models.ForeignKey(Notice, on_delete=models.PROTECT)
    revision = models.IntegerField(default=1)
    title = models.CharField(max_length=255)
    source_excerpt = models.TextField(blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    remind_at = models.DateTimeField(null=True, blank=True)
    revision_reason = models.CharField(max_length=255, blank=True)
    group_plan = models.ForeignKey("roster.GroupPlan", null=True, blank=True, on_delete=models.PROTECT)
    audience_snapshot = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["notice", "revision"], name="uniq_notice_revision")
        ]

    def __str__(self):
        return f"{self.notice.short_code}/r{self.revision}"


class Assignment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notice = models.ForeignKey(Notice, on_delete=models.PROTECT)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    nudged_at = models.DateTimeField(null=True, blank=True)
    target_group_at_publish = models.CharField(max_length=64, blank=True)
    ack_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["notice", "student"], name="uniq_assignment_per_notice")
        ]
        indexes = [models.Index(fields=["classroom", "student"])]

    def __str__(self):
        return f"{self.notice.short_code}:{self.student.student_no}"
