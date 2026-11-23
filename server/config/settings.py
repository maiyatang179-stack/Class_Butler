import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent

# 所有配置统一读取：进程环境变量优先，其次本机 server/.env，最后默认值。
_ENV_FILE = dotenv_values(BASE_DIR / ".env", interpolate=False)


def _env(key, default="", environ=None, file=None):
    environ = os.environ if environ is None else environ
    file = _ENV_FILE if file is None else file
    value = environ.get(key)
    if value is None and file is not None:
        value = file.get(key)
    return default if value is None else value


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


_database_url = _env("DATABASE_URL", "")
if _database_url:
    _default_db = _parse_database_url(_database_url)
else:
    _default_db = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(BASE_DIR / "db.sqlite3"),
    }
_default_db.setdefault("CONN_MAX_AGE", 60)
_default_db["TEST"] = {"CHARSET": "utf8"}

_INSECURE_SECRET_KEY = "dev-insecure-key-change-me"

DEBUG = _env("DJANGO_DEBUG", "0") == "1"
SECRET_KEY = _env("DJANGO_SECRET_KEY", "")
if not DEBUG and (not SECRET_KEY or SECRET_KEY == _INSECURE_SECRET_KEY):
    raise ImproperlyConfigured(
        "DJANGO_DEBUG=0 时拒绝使用空值或公开默认值作为 DJANGO_SECRET_KEY 启动，"
        "请在环境变量或 server/.env 中配置独立密钥。"
    )
if not SECRET_KEY:
    SECRET_KEY = _INSECURE_SECRET_KEY
ALLOWED_HOSTS = [h for h in _env("ALLOWED_HOSTS", "").split(",") if h]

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

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = _env("CLASS_TIMEZONE", "Asia/Shanghai")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "apps" / "console" / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = _env("SESSION_COOKIE_SECURE", "0") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_FAILURE_VIEW = "apps.console.views.csrf_failure"

# API Key 加密密钥：与 SECRET_KEY 解耦，仅存在本机 .env，禁止入库或输出。
MODEL_KEY_ENCRYPTION_KEY = _env("MODEL_KEY_ENCRYPTION_KEY")

# Web 与 worker 使用同一个本机配置；部署时显式环境变量优先。
MODEL_BASE_URL = _env("MODEL_BASE_URL")
MODEL_NAME = _env("MODEL_NAME")
MODEL_API_KEY = _env("MODEL_API_KEY")
MODEL_JSON_SCHEMA = _env("MODEL_JSON_SCHEMA", "0") == "1"
MODEL_TIMEOUT_SECONDS = float(_env("MODEL_TIMEOUT_SECONDS", "20"))

GATEWAY_LEASE_SECONDS = int(_env("GATEWAY_LEASE_SECONDS", "60"))
HEARTBEAT_STALE_SECONDS = int(_env("HEARTBEAT_STALE_SECONDS", "45"))
REPLY_CHOICE_TTL_SECONDS = int(_env("REPLY_CHOICE_TTL_SECONDS", "600"))

WEB_PUSH_PUBLIC_KEY = _env("WEB_PUSH_PUBLIC_KEY")
WEB_PUSH_PRIVATE_KEY = _env("WEB_PUSH_PRIVATE_KEY")
WEB_PUSH_SUBJECT = _env("WEB_PUSH_SUBJECT", "mailto:admin@localhost.localdomain")
