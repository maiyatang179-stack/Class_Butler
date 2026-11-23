"""S3 密码校验器：Django 默认四个校验器生效，演示密码满足规则且不修改已有用户。"""

import pytest
from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

pytestmark = pytest.mark.django_db


def _validators_by_name():
    return [v.__class__.__name__ for v in password_validation.get_default_password_validators()]


def test_settings_enable_four_default_validators():
    from django.conf import settings

    names = _validators_by_name()
    assert names == [
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    ]
    assert len(settings.AUTH_PASSWORD_VALIDATORS) == 4


def test_password_similar_to_username_rejected():
    user = User(username="teacher_li")
    with pytest.raises(ValidationError):
        password_validation.validate_password("teacher_li", user=user)


def test_password_too_short_rejected():
    with pytest.raises(ValidationError):
        password_validation.validate_password("aB1!")


def test_common_password_rejected():
    with pytest.raises(ValidationError):
        password_validation.validate_password("password123")


def test_pure_numeric_password_rejected():
    with pytest.raises(ValidationError):
        password_validation.validate_password("12345678901")


def test_strong_password_accepted():
    password_validation.validate_password("demo2026local")
    password_validation.validate_password("admin2026local")


def test_init_dev_data_passwords_satisfy_rules():
    password_validation.validate_password("admin2026local", user=User(username="admin"))
    password_validation.validate_password("demo2026local", user=User(username="owner_a"))


def _load_init_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "scripts" / "init_dev_data.py"
    spec = importlib.util.spec_from_file_location("init_dev_data", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_init_dev_data_keeps_existing_user_password_untouched(db):
    init_script = _load_init_script()
    from apps.roster.models import Classroom

    class_a = Classroom.objects.create(name="一班", short_prefix="UTA")
    class_b = Classroom.objects.create(name="二班", short_prefix="UTB")
    existing = User.objects.create_user("owner_a", password="keep-untouched-2026")
    original = existing.password

    init_script.ensure_web_users(bot=None, class_a=class_a, class_b=class_b)
    existing.refresh_from_db()
    assert existing.password == original
