"""S1 安全配置：_env 统一读取（环境变量优先、空值回默认）、DEBUG 默认关闭与安全启动规则。

子进程加载真实 Django settings 验证启动行为；进程内 monkeypatch.setenv
与替换 _ENV_FILE 验证读取优先级。
"""

import subprocess
import sys
from pathlib import Path

import pytest

SERVER_DIR = Path(__file__).resolve().parents[2]

_PROBE = (
    "import os\n"
    "import sys\n"
    f"sys.path.insert(0, {str(SERVER_DIR)!r})\n"
    "import dotenv\n"
    "dotenv.dotenv_values = lambda *a, **k: {}\n"
    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
    "import django\n"
    "django.setup()\n"
    "from django.conf import settings\n"
    "print(f'DEBUG={settings.DEBUG}')\n"
    "print('SECRET=set' if settings.SECRET_KEY else 'SECRET=empty')\n"
)


def _run_probe(extra_env):
    import os

    env = dict(os.environ)
    for key in ("DJANGO_SECRET_KEY", "DJANGO_DEBUG", "DATABASE_URL"):
        env.pop(key, None)
    for key, value in extra_env.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


def test_debug_defaults_to_off_without_any_configuration():
    result = _run_probe({"DJANGO_SECRET_KEY": "unit-strong-secret-key-0123456789", "DJANGO_DEBUG": None})
    assert result.returncode == 0, result.stderr
    assert "DEBUG=False" in result.stdout


def test_default_secret_key_is_rejected_when_debug_off():
    result = _run_probe({"DJANGO_SECRET_KEY": "dev-insecure-key-change-me", "DJANGO_DEBUG": "0"})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert "DJANGO_SECRET_KEY" in result.stderr


@pytest.mark.parametrize("weak_key", [
    "",  # 空值
    "short-key-123",  # 少于 32 字符
    "change-me-to-a-long-random-string",  # env.example 占位符原样复制
    "prefix-change-me-suffix-0123456789ab",  # 含 change-me 的变体
])
def test_weak_secret_keys_are_rejected_when_debug_off(weak_key):
    result = _run_probe({"DJANGO_SECRET_KEY": weak_key, "DJANGO_DEBUG": "0"})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr


def test_debug_off_with_strong_secret_key_starts():
    result = _run_probe({"DJANGO_SECRET_KEY": "unit-strong-secret-key-0123456789", "DJANGO_DEBUG": "0"})
    assert result.returncode == 0, result.stderr
    assert "DEBUG=False" in result.stdout
    assert "SECRET=set" in result.stdout


def test_debug_on_with_default_secret_key_boots_for_local_dev():
    result = _run_probe({"DJANGO_SECRET_KEY": "dev-insecure-key-change-me", "DJANGO_DEBUG": "1"})
    assert result.returncode == 0, result.stderr
    assert "DEBUG=True" in result.stdout


def test_env_takes_priority_over_env_file(monkeypatch):
    import config.settings as settings_module

    monkeypatch.setenv("MODEL_TIMEOUT_SECONDS", "30")
    monkeypatch.setattr(settings_module, "_ENV_FILE", {"MODEL_TIMEOUT_SECONDS": "40"})
    assert settings_module._env("MODEL_TIMEOUT_SECONDS", "20") == "30"


def test_env_file_used_when_environment_missing(monkeypatch):
    import config.settings as settings_module

    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.setattr(settings_module, "_ENV_FILE", {"MODEL_NAME": "from-file"})
    assert settings_module._env("MODEL_NAME", "default") == "from-file"


def test_unset_key_returns_default(monkeypatch):
    import config.settings as settings_module

    monkeypatch.delenv("WEB_PUSH_SUBJECT", raising=False)
    monkeypatch.setattr(settings_module, "_ENV_FILE", {})
    assert settings_module._env("WEB_PUSH_SUBJECT", "fallback") == "fallback"
    assert settings_module._env("WEB_PUSH_SUBJECT") == ""


@pytest.mark.parametrize("empty_value", [None, ""])
def test_empty_values_fall_back_to_default(monkeypatch, empty_value):
    import config.settings as settings_module

    monkeypatch.delenv("MODEL_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setattr(settings_module, "_ENV_FILE", {"MODEL_TIMEOUT_SECONDS": empty_value})
    assert settings_module._env("MODEL_TIMEOUT_SECONDS", "20") == "20"


def test_empty_environment_value_falls_back_to_env_file(monkeypatch):
    import config.settings as settings_module

    monkeypatch.setenv("MODEL_NAME", "")
    monkeypatch.setattr(settings_module, "_ENV_FILE", {"MODEL_NAME": "from-file"})
    assert settings_module._env("MODEL_NAME", "default") == "from-file"
