import uuid

from django.conf import settings
from django.db import models

from apps.roster.models import Classroom, Student


class Notice(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_CANCELLED = "cancelled"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "已发布"),
        (STATUS_CANCELLED, "已取消"),
        (STATUS_CLOSED, "已归档"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    short_code = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    template = models.CharField(max_length=16, default="other")
    current_revision = models.IntegerField(default=0)
    created_by = models.CharField(max_length=128, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="notices_published", verbose_name="发布人",
    )
    on_behalf_of = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="notices_on_behalf", verbose_name="代哪位老师发布",
    )
    teacher_seen_at = models.DateTimeField(null=True, blank=True, verbose_name="被代发老师知晓时间")
    team_plan = models.ForeignKey(
        "roster.TeamPlan", null=True, blank=True, on_delete=models.PROTECT,
        related_name="notices", verbose_name="这条通知用的组队方案",
    )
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

    team_plan = models.ForeignKey("roster.TeamPlan", null=True, blank=True, on_delete=models.PROTECT,
                                  verbose_name="发布时的小组方案")
    audience_label = models.CharField(max_length=64, blank=True, default="",
                                      verbose_name="发送对象（发全班为空、发小组为组名）")
    audience_snapshot = models.JSONField(default=list)
    details = models.JSONField(default=dict, blank=True)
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
