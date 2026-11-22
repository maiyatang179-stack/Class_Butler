import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings

from apps.interpretation.models import ModelConfiguration


def cipher():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest()))


def active_configuration():
    row = ModelConfiguration.objects.filter(pk=1).first()
    if row:
        return row.base_url, row.model, cipher().decrypt(row.encrypted_key.encode()).decode(), row.timeout, row.structured
    return settings.MODEL_BASE_URL, settings.MODEL_NAME, settings.MODEL_API_KEY, settings.MODEL_TIMEOUT_SECONDS, settings.MODEL_JSON_SCHEMA
