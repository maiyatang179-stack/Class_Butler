from django.db import models


class ModelConfiguration(models.Model):
    base_url = models.URLField(max_length=500)
    model = models.CharField(max_length=200)
    encrypted_key = models.TextField()
    timeout = models.PositiveIntegerField(default=60)
    structured = models.BooleanField(default=False)
