from django.conf import settings
from django.db import models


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
        constraints = [models.UniqueConstraint(fields=["author", "request_id"], name="unique_chat_submission")]
        indexes = [models.Index(fields=["classroom", "id"])]


class PushDevice(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    endpoint = models.URLField(max_length=1500, unique=True)
    keys = models.JSONField()
    subscribed_at = models.DateTimeField(auto_now_add=True)


class PushReceipt(models.Model):
    device = models.ForeignKey(PushDevice, on_delete=models.CASCADE)
    assignment = models.ForeignKey("notices.Assignment", on_delete=models.CASCADE)
    event = models.CharField(max_length=120)
    retry_at = models.DateTimeField()
    sent = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "assignment", "event"], name="unique_task_push")]
