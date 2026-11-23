from django.conf import settings
from django.db import models

KIND_CHOICES = [
    ("new", "新通知"),
    ("change", "已修改"),
    ("cancel", "已取消"),
    ("remind", "提醒"),
]


class ChatMessage(models.Model):
    classroom = models.ForeignKey("roster.Classroom", on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    notice = models.OneToOneField("notices.Notice", null=True, blank=True, on_delete=models.PROTECT)
    is_request = models.BooleanField(default=False)
    assistant_reply = models.TextField(blank=True)
    processing_until = models.DateTimeField(null=True, blank=True)
    draft = models.JSONField(default=dict)
    request_id = models.UUIDField()

    class Meta:
        db_table = "console_chatmessage"
        constraints = [models.UniqueConstraint(fields=["author", "request_id"], name="unique_chat_submission")]
        indexes = [models.Index(fields=["classroom", "id"])]

class DirectMessage(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="direct_messages")
    classroom = models.ForeignKey("roster.Classroom", on_delete=models.PROTECT, related_name="direct_messages")
    notice = models.ForeignKey(
        "notices.Notice", null=True, blank=True, on_delete=models.PROTECT, related_name="direct_messages"
    )
    assignment = models.ForeignKey(
        "notices.Assignment", null=True, blank=True, on_delete=models.PROTECT, related_name="direct_messages"
    )
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    notice_revision = models.IntegerField(default=1)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "kind", "notice_revision"], name="uniq_direct_message_delivery"
            )
        ]
        indexes = [models.Index(fields=["recipient", "-created_at"])]
