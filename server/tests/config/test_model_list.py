"""第 9 批：AI 设置页拉取模型列表。全部 mock httpx，不访问网络。"""

from contextlib import contextmanager

import httpx
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.models import User

from apps.interpretation.models import ModelConfiguration
from apps.interpretation.providers import model_list
from apps.interpretation.providers.model_list import MAX_MODELS, ModelListError, list_models
from apps.workflows.model_settings import configure, fetch_models

pytestmark = pytest.mark.django_db

VALID_KEY = Fernet.generate_key().decode()
SAVED_KEY = "saved-secret-key-9a7"
TYPED_KEY = "typed-secret-key-3f1"
BASE = "https://models.example.com/v1"


class FakeGet:
    """记录请求并返回预设响应；raises 为异常时抛出。"""

    def __init__(self, status=200, json=None, text=None, raises=None):
        self.status, self.json, self.text, self.raises = status, json, text, raises
        self.calls = []

    @contextmanager
    def __call__(self, method, url, headers=None, timeout=None, follow_redirects=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "timeout": timeout,
                           "follow_redirects": follow_redirects})
        if self.raises is not None:
            raise self.raises
        request = httpx.Request(method, url)
        if self.text is not None:
            yield httpx.Response(self.status, text=self.text, request=request)
        else:
            yield httpx.Response(self.status, json=self.json, request=request)


@pytest.fixture
def fake_get(monkeypatch):
    def install(**kwargs):
        fake = FakeGet(**kwargs)
        monkeypatch.setattr(model_list.httpx, "stream", fake)
        return fake
    return install


@pytest.fixture
def saved_config(settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    configure({"base_url": BASE, "model": "gpt-saved", "api_key": SAVED_KEY,
               "timeout": 30, "structured": False})
    return ModelConfiguration.objects.get(pk=1)


# ---- interpretation 层：解析与错误 ----

def test_parses_openai_format_dedupes_and_sorts(fake_get):
    fake = fake_get(json={"object": "list", "data": [
        {"id": "gpt-b"}, {"id": "Gpt-a"}, {"id": "gpt-b"}, {"id": "  "}, {"object": "model"}]})
    assert list_models(BASE + "/", "k", 30) == ["Gpt-a", "gpt-b"]
    call = fake.calls[0]
    assert call["url"] == BASE + "/models"
    assert call["headers"] == {"Authorization": "Bearer k"}
    assert call["follow_redirects"] is False
    assert call["timeout"] == 15.0, "超时最多 15 秒"


def test_parses_models_key_and_plain_strings(fake_get):
    fake_get(json={"models": [{"name": "qwen-max"}, "deepseek-chat"]})
    assert list_models(BASE, "k", 10) == ["deepseek-chat", "qwen-max"]
    fake_get(json=["m2", "m1", "m1"])
    assert list_models(BASE, "k", 10) == ["m1", "m2"]


def test_list_capped_at_max_models(fake_get):
    fake_get(json={"data": [{"id": f"model-{i:04d}"} for i in range(MAX_MODELS + 50)]})
    models = list_models(BASE, "k", 10)
    assert len(models) == MAX_MODELS
    assert models[0] == "model-0000"


@pytest.mark.parametrize("kwargs, expected", [
    ({"status": 401, "json": {"error": "bad key"}}, "API Key 不对"),
    ({"status": 403, "json": {}}, "API Key 不对"),
    ({"status": 404, "json": {}}, "不支持列出模型"),
    ({"status": 500, "json": {}}, "返回错误（500）"),
    ({"raises": httpx.ReadTimeout("slow")}, "超时"),
    ({"raises": httpx.ConnectError("refused")}, "连不上模型服务"),
    ({"text": "<html>not json</html>"}, "返回内容无法识别"),
    ({"json": {"data": "oops"}}, "返回内容无法识别"),
    ({"json": {"data": []}}, "没有找到可用模型"),
    ({"raises": httpx.InvalidURL("bad")}, "地址格式不正确"),
    ({"raises": UnicodeEncodeError("idna", "x", 0, 1, "label too long")}, "地址格式不正确"),
    ({"text": "x" * (model_list.MAX_BODY_BYTES + 1)}, "返回内容过大"),
])
def test_errors_have_chinese_message_without_secret(fake_get, kwargs, expected):
    fake_get(**kwargs)
    with pytest.raises(ModelListError) as info:
        list_models(BASE, TYPED_KEY, 10)
    message = str(info.value)
    assert expected in message
    assert TYPED_KEY not in message
    assert info.value.__cause__ is None, "不应把底层异常（可能含请求信息）链出去"


# ---- workflows 层：地址校验与密钥选择 ----

def test_typed_key_is_used(fake_get, saved_config):
    fake = fake_get(json={"data": [{"id": "m"}]})
    assert fetch_models("https://other.example.com/v1", TYPED_KEY, 20) == ["m"]
    assert fake.calls[0]["headers"]["Authorization"] == f"Bearer {TYPED_KEY}"


def test_blank_key_same_url_uses_saved_key(fake_get, saved_config):
    fake = fake_get(json={"data": [{"id": "m"}]})
    assert fetch_models(BASE + "/", "", 20) == ["m"]
    assert fake.calls[0]["headers"]["Authorization"] == f"Bearer {SAVED_KEY}"


def test_blank_key_different_url_errors_without_request(fake_get, saved_config):
    fake = fake_get(json={"data": [{"id": "m"}]})
    with pytest.raises(ValueError, match="更换服务地址时请先填写 API Key"):
        fetch_models("https://other.example.com/v1", "", 20)
    assert fake.calls == []


def test_blank_key_nothing_saved_errors(fake_get, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    settings.MODEL_API_KEY = ""
    fake = fake_get(json={"data": [{"id": "m"}]})
    with pytest.raises(ValueError, match="请先填写 API Key"):
        fetch_models(BASE, "", 20)
    assert fake.calls == []


def test_blank_key_undecryptable_saved_key_asks_to_refill(fake_get, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    ModelConfiguration.objects.update_or_create(pk=1, defaults={
        "base_url": BASE, "model": "m", "timeout": 30, "structured": False,
        "encrypted_key": Fernet(Fernet.generate_key()).encrypt(b"x").decode()})
    fake = fake_get(json={"data": [{"id": "m"}]})
    with pytest.raises(ValueError, match="无法解密"):
        fetch_models(BASE, "", 20)
    assert fake.calls == []


@pytest.mark.parametrize("url, expected", [
    ("http://models.example.com/v1", "需要 HTTPS"),
    ("https://user:pw@models.example.com/v1", "不含账号"),
    ("https://models.example.com/v1?x=1", "不含账号"),
    ("ftp://localhost/v1", "完整的 API 基础地址"),
    ("not a url", "完整的 API 基础地址"),
    ("https://a.com:abc/v1", "完整的 API 基础地址"),
    ("https://a.com:99999/v1", "完整的 API 基础地址"),
    ("https://xn--/v1", "完整的 API 基础地址"),
    ("https://exa mple.com/v1", "完整的 API 基础地址"),
])
def test_invalid_url_rejected_without_request(fake_get, url, expected):
    fake = fake_get(json={"data": [{"id": "m"}]})
    with pytest.raises(ValueError, match=expected):
        fetch_models(url, TYPED_KEY, 20)
    assert fake.calls == []


def test_local_http_allowed(fake_get):
    fake_get(json={"data": [{"id": "local-model"}]})
    assert fetch_models("http://127.0.0.1:8765/v1", TYPED_KEY, 20) == ["local-model"]


def test_fetch_does_not_change_saved_configuration(fake_get, saved_config):
    before = ModelConfiguration.objects.values().get(pk=1)
    fake_get(json={"data": [{"id": "new-model"}]})
    fetch_models("https://other.example.com/v1", TYPED_KEY, 20)
    assert ModelConfiguration.objects.values().get(pk=1) == before


# ---- console 层：接口与页面 ----

@pytest.fixture
def admin_client(client, settings):
    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    client.force_login(User.objects.create_superuser("ai-admin", password="unused-pass-123"))
    return client


def test_endpoint_returns_models_json(fake_get, admin_client):
    fake_get(json={"data": [{"id": "b"}, {"id": "a"}]})
    response = admin_client.post("/settings/ai/models/",
                                 {"base_url": BASE, "api_key": TYPED_KEY, "timeout": "30"})
    assert response.status_code == 200
    assert response.json() == {"models": ["a", "b"]}
    assert TYPED_KEY not in response.content.decode()


def test_endpoint_error_json_without_secret(fake_get, admin_client):
    fake_get(status=401, json={"error": {"message": f"invalid key {TYPED_KEY}"}})
    response = admin_client.post("/settings/ai/models/",
                                 {"base_url": BASE, "api_key": TYPED_KEY, "timeout": "abc"})
    assert response.status_code == 400
    assert "API Key 不对" in response.json()["error"]
    assert TYPED_KEY not in response.content.decode()


def test_api_key_marked_sensitive_in_both_views(rf):
    from apps.console import ai_settings

    for view in (ai_settings.settings_page, ai_settings.model_list):
        request = rf.post("/x", {"api_key": "k"})
        request.user = User(is_superuser=False)
        try:
            view(request)
        except Exception:  # noqa: BLE001 - 只关心装饰器给请求打上的标记
            pass
        assert request.sensitive_post_parameters == ("api_key",)


def test_endpoint_get_not_allowed_for_admin(admin_client):
    assert admin_client.get("/settings/ai/models/").status_code == 405


def test_endpoint_hidden_from_non_admin(fake_get, client, two_classes):
    fake = fake_get(json={"data": [{"id": "m"}]})
    for username in ("owner_a", "teacher_a"):
        client.force_login(User.objects.get(username=username))
        assert client.post("/settings/ai/models/", {"base_url": BASE, "api_key": "k"}).status_code == 404
        assert client.get("/settings/ai/models/").status_code == 404
    student = User.objects.create_user("ai-student", password="unused-pass-456")
    client.force_login(student)
    assert client.post("/settings/ai/models/", {"base_url": BASE, "api_key": "k"}).status_code == 404
    assert fake.calls == []


def test_endpoint_requires_csrf(fake_get, settings):
    from django.test import Client

    settings.MODEL_KEY_ENCRYPTION_KEY = VALID_KEY
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(User.objects.create_superuser("ai-admin-csrf", password="unused-pass-789"))
    fake = fake_get(json={"data": [{"id": "m"}]})
    # 项目的 CSRF 失败页返回 401（会话过期提示），关键是请求被拦下、没有发出去。
    assert strict.post("/settings/ai/models/", {"base_url": BASE, "api_key": "k"}).status_code in (401, 403)
    assert fake.calls == []


def test_settings_page_has_fetch_button_and_no_saved_key(admin_client, saved_config):
    html = admin_client.get("/settings/ai/").content.decode()
    assert "获取模型列表" in html
    assert 'data-models-url="/settings/ai/models/"' in html
    assert 'id="model-choices"' in html
    assert SAVED_KEY not in html
    assert 'value="gpt-saved"' in html
    assert 'name="timeout" value="30"' in html, "超时显示为整数秒，不显示 30.0"


def test_manual_model_still_saves_without_fetch(admin_client, saved_config):
    response = admin_client.post("/settings/ai/", {
        "base_url": BASE, "api_key": "", "model": "typed-by-hand", "timeout": 30, "action": "save"})
    assert response.status_code == 200
    assert "配置已保存" in response.content.decode()
    assert ModelConfiguration.objects.get(pk=1).model == "typed-by-hand"


def test_settings_form_rejects_remote_http(admin_client):
    response = admin_client.post("/settings/ai/", {
        "base_url": "http://models.example.com/v1", "api_key": "k", "model": "m",
        "timeout": 30, "action": "save"})
    assert "远程模型接口需要 HTTPS" in response.content.decode()
    assert not ModelConfiguration.objects.exists()
