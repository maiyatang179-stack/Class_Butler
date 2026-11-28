"""测试专用配置入口：在导入正式 settings 前注入安全自足的测试环境变量。

pytest-django 加载 settings 早于 tests/conftest.py，因此测试密钥必须在这里
注入。用 setdefault 而不是覆盖，允许外部用更强的显式环境变量替换。
DEBUG 保持关闭，不绕过 config.settings 的安全启动规则。
"""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "unit-test-only-secret-key-0123456789abcdef")
os.environ.setdefault("DJANGO_DEBUG", "0")

from config.settings import *  # noqa: E402,F403
