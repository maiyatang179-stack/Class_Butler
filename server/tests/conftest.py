import os
import sys
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "two_classes"
CONTRACTS = REPO_ROOT / "contracts" / "v1"

sys.path.insert(0, str(REPO_ROOT / "gateway"))

# 测试环境自足：在导入 Django settings 前注入安全的测试专用配置，
# 不依赖本机 server/.env，也不能通过 DEBUG=1 绕过安全启动规则。
os.environ.setdefault("DJANGO_SECRET_KEY", "unit-test-only-secret-key-0123456789abcdef")
os.environ.setdefault("DJANGO_DEBUG", "0")


def load_jsonl(path: Path) -> list[dict]:
    import json

    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.fixture
def bot(db):
    from apps.gateway_api.auth import hash_token
    from apps.roster.models import BotAccount

    return BotAccount.objects.create(
        bot_key="campus_bot",
        token_hash=hash_token("test-token"),
        account_fingerprint="fp-test",
    )


@pytest.fixture
def api_client(bot):
    from django.test import Client

    return Client(HTTP_AUTHORIZATION="Bearer test-token")


@pytest.fixture
def two_classes(db, bot):
    from apps.roster import services as roster_services
    from apps.roster.csv_import import commit_roster, parse_roster_csv
    from apps.roster.models import ClassRole

    class_a = roster_services.create_classroom("物流一班", "WL")
    class_b = roster_services.create_classroom("计算机二班", "JS")
    for classroom, csv_name in ((class_a, "roster_a.csv"), (class_b, "roster_b.csv")):
        preview = parse_roster_csv((FIXTURES / csv_name).read_text(encoding="utf-8"))
        assert not preview["errors"], preview["errors"]
        commit_roster(classroom, preview["rows"])

    binding_a = roster_services.bind_room(bot, "room_a", "物流一班群", class_a, actor="admin")
    binding_b = roster_services.bind_room(bot, "room_b", "计算机二班群", class_b, actor="admin")

    contacts = {}
    for classroom in (class_a, class_b):
        for membership in classroom.membership_set.filter(active=True).select_related("student"):
            contact_key = f"contact_{membership.student.student_no.lower()}"
            contacts[membership.student.student_no] = roster_services.confirm_contact_binding(
                bot, contact_key, membership.student, verified_by="admin"
            )

    from django.contrib.auth.models import User

    user_a = User.objects.create_user("owner_a", password="pw")
    user_b = User.objects.create_user("owner_b", password="pw")
    ClassRole.objects.create(classroom=class_a, web_user=user_a, role=ClassRole.ROLE_OWNER)
    ClassRole.objects.create(classroom=class_b, web_user=user_b, role=ClassRole.ROLE_OWNER)
    teacher_a = User.objects.create_user("teacher_a", password="pw")
    ClassRole.objects.create(classroom=class_a, web_user=teacher_a, role=ClassRole.ROLE_PUBLISHER)
    ClassRole.objects.create(classroom=class_a, bot=bot, sender_key="teacher_03", role=ClassRole.ROLE_PUBLISHER)
    ClassRole.objects.create(classroom=class_b, bot=bot, sender_key="teacher_b1", role=ClassRole.ROLE_PUBLISHER)

    return SimpleNamespace(
        bot=bot,
        class_a=class_a,
        class_b=class_b,
        binding_a=binding_a,
        binding_b=binding_b,
        contacts=contacts,
        user_a=user_a,
        user_b=user_b,
        teacher_a=teacher_a,
        events=load_jsonl(FIXTURES / "events.jsonl"),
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
