import base64
import json
from datetime import timedelta
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.console.models import PushDevice, PushReceipt
from apps.workflows.web_notices import personal, with_revision


def service_worker(request):
    return render(request, "console/service_worker.js", content_type="application/javascript")


def valid_subscription(data):
    endpoint = data["endpoint"]
    url = urlsplit(endpoint)
    host = url.hostname or ""
    trusted = host in {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com"}
    trusted = trusted or host.endswith((".notify.windows.com", ".push.apple.com", ".push.services.mozilla.com"))
    if not trusted or url.scheme != "https" or url.username or url.password or url.port or len(endpoint) > 1500:
        return False
    for key, size in (("p256dh", 65), ("auth", 16)):
        value = data["keys"][key]
        if not isinstance(value, str) or len(value) > 100:
            return False
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        if len(raw) != size:
            return False
        if key == "p256dh":
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    return True


@login_required
@require_POST
def subscription(request):
    if not settings.WEB_PUSH_PRIVATE_KEY:
        return HttpResponse("当前部署尚未配置浏览器推送", status=503)
    try:
        data = json.loads(request.body)
        if data == {"disable": True}:
            PushDevice.objects.filter(user=request.user, pk=request.session.pop("push_device", None)).delete()
            return HttpResponse(status=204)
        if not valid_subscription(data):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        return HttpResponseBadRequest("订阅地址或密钥无效")
    device, _ = PushDevice.objects.update_or_create(endpoint=data["endpoint"], defaults={
        "user": request.user, "keys": {k: data["keys"][k] for k in ("auth", "p256dh")}})
    request.session["push_device"] = device.pk
    return HttpResponse(status=204)


def send_pending():
    if not settings.WEB_PUSH_PRIVATE_KEY:
        return
    from pywebpush import WebPushException, webpush
    from requests import RequestException, Session

    class PushSession(Session):
        def post(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().post(*args, **kwargs)

    for device in PushDevice.objects.select_related("user").filter(user__is_active=True).iterator():
        now = timezone.now()
        rows = with_revision(personal(device.user)).filter(notice__status="active", done_at__isnull=True)
        rows = rows.filter(Q(created_at__gte=device.subscribed_at) | Q(reminder__lte=now) | Q(nudged_at__isnull=False))
        for task in rows.iterator():
            stamps = [("new", task.created_at), ("remind", task.reminder), ("manual", task.nudged_at)]
            eligible = [(when, kind) for kind, when in stamps if when and device.subscribed_at <= when <= now]
            if not eligible:
                continue
            stamp, kind = max(eligible)
            receipt, _ = PushReceipt.objects.get_or_create(device=device, assignment=task,
                event=f"{kind}/{stamp.isoformat()}", defaults={"retry_at": now})
            claim = PushReceipt.objects.filter(pk=receipt.pk, sent=False, retry_at__lte=now)
            if not claim.update(retry_at=now + timedelta(minutes=5)):
                continue
            try:
                with PushSession() as session:
                    response = webpush(subscription_info={"endpoint": device.endpoint, "keys": device.keys},
                        data=json.dumps({"tag": str(task.pk)}), vapid_private_key=settings.WEB_PUSH_PRIVATE_KEY,
                        vapid_claims={"sub": settings.WEB_PUSH_SUBJECT}, ttl=3600, timeout=10, requests_session=session)
                if 200 <= response.status_code < 300:
                    PushReceipt.objects.filter(pk=receipt.pk).update(sent=True)
            except WebPushException as exc:
                if exc.response is not None and exc.response.status_code in (404, 410):
                    device.delete()
                    break
            except RequestException:
                continue
