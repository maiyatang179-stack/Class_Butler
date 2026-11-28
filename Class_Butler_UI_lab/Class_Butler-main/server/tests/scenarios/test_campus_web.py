import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.chat.models import ChatMessage
from apps.console.models import PushDevice
from apps.console.reminders import send_pending
from apps.notices.models import Assignment
from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def test_web_publish_and_personal_receipt(client, two_classes, django_user_model):
    room = two_classes.class_a
    student = Student.objects.create(student_no="campus-test", name="小林",
                                     web_user=django_user_model.objects.create_user("class-student"))
    Membership.objects.create(classroom=room, student=student)
    thread = reverse("class-chat", args=[room.pk])
    client.force_login(two_classes.user_a)

    # 群聊里 @班务助手 开头的文字照常作为普通群消息发出，并提示去助手
    msg = {"text": "@班务助手 全班周五18点前交报告。", "request_id": str(uuid.uuid4())}
    response = client.post(thread, msg)
    assert response.status_code == 302
    assert client.post(thread, msg).url == response.url
    message = ChatMessage.objects.get()
    assert message.is_request is False, "@ 开头只是普通群消息"
    body = client.get(thread).content.decode()
    assert "发布通知请到" in body, "发送后应提示一次去助手发布"
    assert "「助手」" in body

    # 发布改走助手对话窗口
    assistant = reverse("assistant-chat")
    client.post(assistant, {"action": "text", "text": "提交报告，12月1日 18:00截止",
                            "request_id": str(uuid.uuid4())})
    client.post(assistant, {"action": "confirm", "request_id": str(uuid.uuid4())})
    assignment = Assignment.objects.get(student=student)

    client.force_login(student.web_user)
    assert client.get("/").url == "/tasks/"
    assert "提交报告" in client.get("/tasks/").content.decode()
    assert client.get(reverse("class-chat", args=[two_classes.class_b.pk])).status_code == 404
    path = reverse("task-receipt", args=[assignment.pk])
    client.post(path, {"action": "done"})
    assignment.refresh_from_db()
    first = assignment.done_at
    assert first and assignment.ack_at
    client.post(path, {"action": "done"})
    assignment.refresh_from_db()
    assert assignment.done_at == first
    client.force_login(two_classes.user_b)
    assert client.post(path, {"action": "done"}).status_code == 404


def test_push_rejects_invalid_endpoint(client, two_classes, settings):
    settings.WEB_PUSH_PRIVATE_KEY = "test"
    client.force_login(two_classes.user_a)
    response = client.post("/tasks/push/", {"endpoint": "http://localhost/internal", "keys": {}},
                           content_type="application/json")
    assert response.status_code == 400
    assert not PushDevice.objects.exists()
    send_pending()


def test_worker_encrypts_once_and_skips_completed(client, two_classes, settings, monkeypatch):
    import base64
    import secrets

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from requests import Response, Session

    from apps.notices.models import Notice, NoticeRevision

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode()

    private = ec.generate_private_key(ec.SECP256R1())
    settings.WEB_PUSH_PRIVATE_KEY = encode(private.private_numbers().private_value.to_bytes(32, "big"))
    pub = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    client.force_login(two_classes.user_a)
    payload = {"endpoint": "https://fcm.googleapis.com/fcm/send/test",
               "keys": {"p256dh": encode(pub), "auth": encode(secrets.token_bytes(16))}}
    assert client.post("/tasks/push/", payload, content_type="application/json").status_code == 204
    student = Student.objects.create(web_user=two_classes.user_a, student_no="push-demo", name="小林")
    room = two_classes.class_a
    Membership.objects.create(student=student, classroom=room)
    notice = Notice.objects.create(classroom=room, short_code="T-010", status="active", current_revision=1)
    NoticeRevision.objects.create(notice=notice, revision=1, title="资料", due_at=timezone.now()+timedelta(days=1))
    task = Assignment.objects.create(notice=notice, classroom=room, student=student)
    calls = []

    def accept(session, url, **kwargs):
        calls.append((url, kwargs))
        response = Response()
        response.status_code = 201
        return response

    monkeypatch.setattr(Session, "post", accept)
    send_pending()
    send_pending()
    assert len(calls) == 1 and calls[0][0] == payload["endpoint"]
    assert calls[0][1]["headers"]["content-encoding"] == "aes128gcm"
    task.done_at = task.nudged_at = timezone.now()
    task.save()
    send_pending()
    assert len(calls) == 1


def test_assistant_hint_hidden_for_students(client, two_classes, django_user_model):
    """A-9：学生在群里发 @班务助手 不显示“发布通知请到「助手」”提示。"""
    room = two_classes.class_a
    student = Student.objects.create(
        student_no="hint-student", name="小李",
        web_user=django_user_model.objects.create_user("hint-student-user"),
    )
    Membership.objects.create(classroom=room, student=student)
    thread = reverse("class-chat", args=[room.pk])
    client.force_login(student.web_user)
    client.post(thread, {"text": "@班务助手 请发布通知", "request_id": str(uuid.uuid4())})
    body = client.get(thread).content.decode()
    assert "发布通知请到" not in body, "学生不应看到去助手发布的提示"
    message = ChatMessage.objects.filter(text__startswith="@班务助手").get()
    assert message.author == student.web_user, "照常作为普通群消息发出"
