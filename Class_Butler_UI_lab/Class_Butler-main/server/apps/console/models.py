from django.conf import settings
from django.db import models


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
