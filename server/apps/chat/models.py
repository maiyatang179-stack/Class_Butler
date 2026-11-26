from django.conf import settings
from django.db import models

KIND_CHOICES = [
    ("new", "新通知"),
    ("change", "已修改"),
    ("cancel", "已取消"),
    ("remind", "提醒"),
]

ASSISTANT_OPEN_STATUSES = ["collecting", "confirming"]


class AssistantRequest(models.Model):
    """助手页面已处理的表单提交：按 (用户, request_id) 去重防双击。"""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "request_id"], name="uniq_assistant_request")
        ]


class ChatMessage(models.Model):
    classroom = models.ForeignKey("roster.Classroom", on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    notice = models.OneToOneField("notices.Notice", null=True, blank=True, on_delete=models.PROTECT)
    is_request = models.BooleanField(default=False)
    assistant_reply = models.TextField(blank=True)
    processing_until = models.DateTimeField(null=True, blank=True)
    draft = models.JSONField(default=dict)
    request_id = models.UUIDField()

    class Meta:
        db_table = "console_chatmessage"
        constraints = [models.UniqueConstraint(fields=["author", "request_id"], name="unique_chat_submission")]
        indexes = [models.Index(fields=["classroom", "id"])]

class AssistantDraft(models.Model):
    """班务助手对话草稿：从逐项追问到确认发布的一次对话全过程。"""

    STATUS_COLLECTING = "collecting"
    STATUS_CONFIRMING = "confirming"
    STATUS_PUBLISHED = "published"
    STATUS_DISCARDED = "discarded"
    STATUS_CHOICES = [
        (STATUS_COLLECTING, "追问中"),
        (STATUS_CONFIRMING, "待确认"),
        (STATUS_PUBLISHED, "已发布"),
        (STATUS_DISCARDED, "已放弃"),
    ]


    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="assistant_drafts")
    classroom = models.ForeignKey("roster.Classroom", null=True, blank=True, on_delete=models.PROTECT)
    template = models.CharField(max_length=16, blank=True, default="")
    intent = models.CharField(
        max_length=16, default="publish",
        choices=[("publish", "发通知"), ("followup", "跟进已发通知")],
        verbose_name="草稿用途（第 7 批：发通知或跟进指令）",
    )
    slots = models.JSONField(default=dict)
    queue = models.JSONField(default=list, blank=True, verbose_name="待处理的多事项队列")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_COLLECTING)
    asking = models.CharField(max_length=32, blank=True, default="")
    notice = models.ForeignKey("notices.Notice", null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(status__in=ASSISTANT_OPEN_STATUSES),
                name="uniq_one_open_assistant_draft_per_user",
            )
        ]
        indexes = [models.Index(fields=["user", "status"])]


class AssistantTurn(models.Model):
    """助手对话的一条消息：用户输入或助手追问/卡片。"""

    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_CHOICES = [(ROLE_USER, "用户"), (ROLE_ASSISTANT, "助手")]

    KIND_ASK = "ask"
    KIND_CARD = "card"
    KIND_REPLY = "reply"
    KIND_PUBLISHED = "published"
    KIND_CHOICES = [
        (KIND_ASK, "追问"),
        (KIND_CARD, "确认卡片"),
        (KIND_REPLY, "普通回复"),
        (KIND_PUBLISHED, "发布结果"),
    ]

    draft = models.ForeignKey(AssistantDraft, on_delete=models.CASCADE, related_name="turns")
    role = models.CharField(max_length=9, choices=ROLE_CHOICES)
    kind = models.CharField(max_length=9, choices=KIND_CHOICES, default=KIND_REPLY)
    text = models.TextField()
    choices = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["draft", "id"])]


class DirectMessage(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="direct_messages")
    classroom = models.ForeignKey("roster.Classroom", on_delete=models.PROTECT, related_name="direct_messages")
    notice = models.ForeignKey(
        "notices.Notice", null=True, blank=True, on_delete=models.PROTECT, related_name="direct_messages"
    )
    assignment = models.ForeignKey(
        "notices.Assignment", null=True, blank=True, on_delete=models.PROTECT, related_name="direct_messages"
    )
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    notice_revision = models.IntegerField(default=1)
    batch = models.IntegerField(default=0, verbose_name="同版本同类私聊的批次（0 为到点提醒，手动催办从 1 起）")
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "kind", "notice_revision", "batch"], name="uniq_direct_message_delivery"
            )
        ]
        indexes = [models.Index(fields=["recipient", "-created_at"])]

class AssistantPreference(models.Model):
    """班务助手个人偏好：深度思考开关（第 10 批）。

    无记录视为“开”（deep_thinking=True），读取语义由
    workflows.assistant_prefs.deep_thinking_enabled 承担；
    只在用户第一次切换时才创建记录。
    """

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    deep_thinking = models.BooleanField(default=True)
