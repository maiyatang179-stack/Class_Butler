import os
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_database_url(url: str) -> dict:
    if url.startswith("sqlite:"):
        name = url[len("sqlite:"):] or str(BASE_DIR / "db.sqlite3")
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": name}
    from urllib.parse import urlparse

    parsed = urlparse(url)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": parsed.path.lstrip("/"),
        "USER": parsed.username or "",
        "PASSWORD": parsed.password or "",
        "HOST": parsed.hostname or "127.0.0.1",
        "PORT": str(parsed.port or 5432),
    }


_database_url = os.environ.get("DATABASE_URL", "")
if _database_url:
    _default_db = _parse_database_url(_database_url)
else:
    _default_db = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(BASE_DIR / "db.sqlite3"),
    }
_default_db.setdefault("CONN_MAX_AGE", 60)
_default_db["TEST"] = {"CHARSET": "utf8"}

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("ALLOWED_HOSTS", "*").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.roster",
    "apps.notices",
    "apps.delivery",
    "apps.interpretation",
    "apps.workflows",
    "apps.console",
    "apps.gateway_api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.middleware.TraceIdMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "apps.console.context.workspace",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": _default_db}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = os.environ.get("CLASS_TIMEZONE", "Asia/Shanghai")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "apps" / "console" / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_FAILURE_VIEW = "apps.console.views.csrf_failure"

# Web 与 worker 使用同一个本机配置。部署时显式环境变量优先。
_model_file = dotenv_values(BASE_DIR / ".env", interpolate=False)


def _model_setting(key, default=""):
    return os.environ.get(key, _model_file.get(key) or default)


MODEL_BASE_URL = _model_setting("MODEL_BASE_URL")
MODEL_NAME = _model_setting("MODEL_NAME")
MODEL_API_KEY = _model_setting("MODEL_API_KEY")
MODEL_JSON_SCHEMA = _model_setting("MODEL_JSON_SCHEMA", "0") == "1"
MODEL_TIMEOUT_SECONDS = float(_model_setting("MODEL_TIMEOUT_SECONDS", "20"))

GATEWAY_LEASE_SECONDS = int(os.environ.get("GATEWAY_LEASE_SECONDS", "60"))
HEARTBEAT_STALE_SECONDS = int(os.environ.get("HEARTBEAT_STALE_SECONDS", "45"))
REPLY_CHOICE_TTL_SECONDS = int(os.environ.get("REPLY_CHOICE_TTL_SECONDS", "600"))

WEB_PUSH_PUBLIC_KEY = _model_setting("WEB_PUSH_PUBLIC_KEY")
WEB_PUSH_PRIVATE_KEY = _model_setting("WEB_PUSH_PRIVATE_KEY")
WEB_PUSH_SUBJECT = _model_setting("WEB_PUSH_SUBJECT", "mailto:admin@localhost.localdomain")
