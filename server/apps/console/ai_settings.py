from django import forms
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.debug import sensitive_post_parameters

from apps.console.navigation import classes_home, classes_home_label
from apps.roster.permissions import is_admin
from apps.workflows.model_settings import configure, current, fetch_models, normalize_base_url

MIN_TIMEOUT, MAX_TIMEOUT = 5, 180


class SettingsForm(forms.Form):
    base_url = forms.URLField(assume_scheme="https", label="API 基础地址",
                              help_text="OpenAI 兼容接口，通常以 /v1 结尾")
    api_key = forms.CharField(label="API Key", required=False, widget=forms.PasswordInput,
                              help_text="留空沿用已保存的密钥；更换服务地址时需要重新填写")
    model = forms.CharField(label="模型", max_length=200,
                            help_text="可以点“获取模型列表”后从下拉框选择，也可以直接填写")
    timeout = forms.IntegerField(label="超时（秒）", min_value=MIN_TIMEOUT, max_value=MAX_TIMEOUT)
    structured = forms.BooleanField(label="服务支持 JSON Schema 输出", required=False)

    def clean_base_url(self):
        try:
            return normalize_base_url(self.cleaned_data["base_url"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None


def _require_admin(request):
    if not is_admin(request.user):
        raise Http404


@sensitive_post_parameters("api_key")
@login_required
def settings_page(request):
    _require_admin(request)
    config, has_key = current()
    initial = {"base_url": config.base_url, "model": config.model,
               "timeout": int(config.timeout), "structured": config.structured}
    form = SettingsForm(request.POST if request.method == "POST" else None, initial=initial)
    status = ""
    if request.method == "POST" and form.is_valid():
        try:
            testing = request.POST.get("action") == "test"
            configure(form.cleaned_data, test=testing)
            status = "模型调用测试通过" if testing else "配置已保存，新请求立即生效"
            has_key = True
        except ValueError as exc:
            form.add_error(None, str(exc))
    return render(request, "console/ai_settings.html",
                  {"form": form, "status": status, "has_key": has_key,
                   "needs_rekey": config.needs_rekey,
                   "back_url": classes_home(request.user),
                   "back_label": classes_home_label(request.user)})


def _timeout(raw) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 15
    return max(MIN_TIMEOUT, min(value, MAX_TIMEOUT))


@sensitive_post_parameters("api_key")
@login_required
def model_list(request):
    """拉取模型列表（只读）。返回 {"models": [...]} 或 {"error": "中文说明"}，绝不回显密钥。"""
    _require_admin(request)
    if request.method != "POST":
        return JsonResponse({"error": "请用页面上的按钮获取模型列表"}, status=405)
    try:
        models = fetch_models(request.POST.get("base_url", ""), request.POST.get("api_key", ""),
                              _timeout(request.POST.get("timeout")))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"models": models})
