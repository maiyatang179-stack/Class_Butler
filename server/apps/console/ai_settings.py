from urllib.parse import urlsplit

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render

from apps.workflows.model_settings import configure, current


class SettingsForm(forms.Form):
    base_url = forms.URLField(assume_scheme="https", label="API 基础地址", help_text="OpenAI 兼容接口，通常以 /v1 结尾")
    model = forms.CharField(label="模型名称", max_length=200)
    api_key = forms.CharField(label="API Key", required=False, widget=forms.PasswordInput,
                              help_text="留空沿用已保存密钥，更换服务地址需重新填写")
    timeout = forms.IntegerField(label="超时（秒）", min_value=5, max_value=180)
    structured = forms.BooleanField(label="服务支持 JSON Schema 输出", required=False)

    def clean_base_url(self):
        value = self.cleaned_data["base_url"].rstrip("/")
        url = urlsplit(value)
        if url.username or url.password or url.query or url.fragment:
            raise forms.ValidationError("请填写不含账号、参数和片段的基础地址")
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            raise forms.ValidationError("远程模型接口需要 HTTPS")
        return value


@login_required
def settings_page(request):
    if not request.user.is_superuser:
        raise Http404
    config, has_key = current()
    initial = {"base_url": config.base_url, "model": config.model,
               "timeout": config.timeout, "structured": config.structured}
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
                   "needs_rekey": config.needs_rekey})
