from datetime import UTC
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "two_classes"


@pytest.fixture
def two_classes(db):
    from django.contrib.auth.models import User

    from apps.roster import services as roster_services
    from apps.roster.csv_import import commit_roster, parse_roster_csv
    from apps.roster.models import ClassRole

    class_a = roster_services.create_classroom("物流一班", "WL")
    class_b = roster_services.create_classroom("计算机二班", "JS")
    for classroom, csv_name in ((class_a, "roster_a.csv"), (class_b, "roster_b.csv")):
        preview = parse_roster_csv((FIXTURES / csv_name).read_text(encoding="utf-8"))
        assert not preview["errors"], preview["errors"]
        commit_roster(classroom, preview["rows"])

    user_a = User.objects.create_user("owner_a", password="pw")
    user_b = User.objects.create_user("owner_b", password="pw")
    ClassRole.objects.create(classroom=class_a, web_user=user_a, role=ClassRole.ROLE_TEACHER)
    ClassRole.objects.create(classroom=class_b, web_user=user_b, role=ClassRole.ROLE_TEACHER)
    teacher_a = User.objects.create_user("teacher_a", password="pw")
    ClassRole.objects.create(classroom=class_a, web_user=teacher_a, role=ClassRole.ROLE_MONITOR)

    return SimpleNamespace(
        class_a=class_a,
        class_b=class_b,
        user_a=user_a,
        user_b=user_b,
        teacher_a=teacher_a,
    )


@pytest.fixture
def frozen_now(monkeypatch):
    """时钟冻结：统一 patch django.utils.timezone.now。"""
    from datetime import datetime

    import django.utils.timezone as djtz

    current = datetime(2026, 11, 23, 9, 0, 0, tzinfo=UTC)

    def fake_now():
        return current

    def advance(**kwargs):
        nonlocal current
        from datetime import timedelta

        plural = {k: k + "s" for k in ("second", "minute", "hour", "day", "week") if k in kwargs}
        kwargs.update({plural[k]: v for k, v in kwargs.items() if k in plural})
        current = current + timedelta(**{k: v for k, v in kwargs.items() if k not in plural})

    monkeypatch.setattr(djtz, "now", fake_now)
    return SimpleNamespace(now=lambda: current, advance=advance)


@pytest.fixture(autouse=True)
def isolate_model_provider(settings):
    from apps.interpretation.providers.http_model import get_provider

    settings.MODEL_BASE_URL = ""
    get_provider.cache_clear()
    yield
    get_provider.cache_clear()


# 测试专用的独立随机加密密钥：让用例聚焦自身目的（回显、权限、流程），
# 不受本机 .env 是否配置 MODEL_KEY_ENCRYPTION_KEY 影响。
@pytest.fixture(autouse=True)
def model_encryption_key(settings):
    from cryptography.fernet import Fernet

    settings.MODEL_KEY_ENCRYPTION_KEY = Fernet.generate_key().decode()
    yield
