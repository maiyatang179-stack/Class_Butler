"""S1 安全配置：统一读取函数、环境变量优先级、DEBUG 默认关闭与安全启动规则。

子进程加载 Django settings 验证真实启动行为：在进程内屏蔽 server/.env
（替换 dotenv_values），仅以显式环境变量驱动各场景，确保测试目的真实、
不依赖本机 .env 内容，也不绕过产品代码中的安全启动规则。
"""

import os
import subprocess
import sys
from pathlib import Path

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


def _run_probe(extra_env: dict[str, str | None]) -> subprocess.CompletedProcess:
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


def test_empty_secret_key_fails_to_start_when_debug_off():
    result = _run_probe({"DJANGO_SECRET_KEY": "", "DJANGO_DEBUG": "0"})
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


def test_env_reads_environment_first_then_file():
    from config.settings import _env

    environ = {"MODEL_TIMEOUT_SECONDS": "30", "MODEL_NAME": "from-environ"}
    file = {"MODEL_TIMEOUT_SECONDS": "40", "MODEL_NAME": "from-file", "WEB_PUSH_SUBJECT": "only-in-file"}

    assert _env("MODEL_TIMEOUT_SECONDS", "20", environ=environ, file=file) == "30"
    assert _env("MODEL_NAME", "default", environ=environ, file=file) == "from-environ"
    assert _env("WEB_PUSH_SUBJECT", "default", environ=environ, file=file) == "only-in-file"
    assert _env("NOT_SET_ANYWHERE", "fallback", environ=environ, file=file) == "fallback"
    assert _env("NOT_SET_ANYWHERE", environ=environ, file=file) == ""
    assert _env("EMPTY_IN_ENV", "fallback", environ={"EMPTY_IN_ENV": ""}, file={}) == ""
