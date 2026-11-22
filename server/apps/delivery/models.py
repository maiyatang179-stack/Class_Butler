import uuid

from django.db import models

from apps.roster.models import BotAccount


class GatewaySession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    instance_id = models.CharField(max_length=128)
    epoch = models.IntegerField(default=1)
    account_fingerprint = models.CharField(max_length=128, blank=True)
    lease_token = models.CharField(max_length=128, blank=True)
    adapter_mode = models.CharField(max_length=32, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bot", "instance_id"], name="uniq_bot_instance")
        ]

    def __str__(self):
        return f"{self.bot.bot_key}:{self.instance_id}@{self.epoch}"


class InboxEvent(models.Model):
    STATUS_RECEIVED = "received"
    STATUS_PROCESSING = "processing"
    STATUS_APPLIED = "applied"
    STATUS_IGNORED = "ignored"
    STATUS_NEEDS_REVIEW = "needs_review"
    STATUS_CHOICES = [
        (STATUS_RECEIVED, "已接收"),
        (STATUS_PROCESSING, "处理中"),
        (STATUS_APPLIED, "已应用"),
        (STATUS_IGNORED, "已忽略"),
        (STATUS_NEEDS_REVIEW, "待复核"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    source_message_id = models.CharField(max_length=128)
    conversation_key = models.CharField(max_length=128)
    sender_key = models.CharField(max_length=128)
    chat_type = models.CharField(max_length=16, choices=[("group", "群聊"), ("direct", "私聊")])
    mentioned_bot = models.BooleanField(default=False)
    text = models.TextField(blank=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    received_at = models.DateTimeField(auto_now_add=True)
    recognition = models.CharField(max_length=255, blank=True, default="")
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processing_attempt = models.PositiveIntegerField(default=0)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bot", "conversation_key", "source_message_id"],
                name="uniq_inbox_event_triple",
            )
        ]
        indexes = [models.Index(fields=["status", "received_at"])]

    def __str__(self):
        return f"{self.bot.bot_key}:{self.conversation_key}:{self.source_message_id}"


class OutboundJobQuerySet(models.QuerySet):
    def cancel_queued(self):
        return self.filter(state=self.model.STATE_QUEUED).update(
            state=self.model.STATE_SKIPPED, last_error="通知已取消"
        )


class OutboundJob(models.Model):
    objects = OutboundJobQuerySet.as_manager()

    KIND_INITIAL = "initial"
    KIND_REMINDER = "reminder"
    KIND_CHANGE = "change"
    KIND_ACK = "ack"
    KIND_CLARIFY = "clarify"
    KIND_CHOICES = [
        (KIND_INITIAL, "首次通知"),
        (KIND_REMINDER, "提醒"),
        (KIND_CHANGE, "变更说明"),
        (KIND_ACK, "群内回应"),
        (KIND_CLARIFY, "澄清询问"),
    ]
    STATE_QUEUED = "queued"
    STATE_LEASED = "leased"
    STATE_ACCEPTED = "accepted"
    STATE_FAILED = "failed"
    STATE_UNKNOWN = "unknown"
    STATE_SKIPPED = "skipped"
    STATE_CHOICES = [
        (STATE_QUEUED, "排队中"),
        (STATE_LEASED, "已领取"),
        (STATE_ACCEPTED, "已受理"),
        (STATE_FAILED, "失败"),
        (STATE_UNKNOWN, "结果未知"),
        (STATE_SKIPPED, "已跳过"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    notice = models.ForeignKey("notices.Notice", on_delete=models.PROTECT, null=True, blank=True)
    assignment = models.ForeignKey("notices.Assignment", on_delete=models.PROTECT, null=True, blank=True)
    revision = models.IntegerField(default=1)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    dedupe_key = models.CharField(max_length=255, unique=True)
    target_type = models.CharField(max_length=16, choices=[("direct", "私聊"), ("group", "群聊")])
    target_key = models.CharField(max_length=128)
    text = models.TextField()
    run_at = models.DateTimeField()
    lease_until = models.DateTimeField(null=True, blank=True)
    state = models.CharField(max_length=16, choices=STATE_CHOICES, default=STATE_QUEUED)
    attempt = models.IntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["state", "run_at"])]

    def __str__(self):
        return f"{self.kind}:{self.dedupe_key}"


class Issue(models.Model):
    KIND_NO_FRIEND = "no_friend"
    KIND_CONTACT_CONFLICT = "contact_conflict"
    KIND_SEND_FAILED = "send_failed"
    KIND_UNKNOWN_RESULT = "unknown_result"
    KIND_EXPIRED_REMINDER = "expired_reminder"
    KIND_MATCH_CONFLICT = "match_conflict"
    KIND_EVENT_CONFLICT = "event_conflict"
    KIND_RESULT_CONFLICT = "result_conflict"
    KIND_CHOICES = [
        (KIND_NO_FRIEND, "缺好友"),
        (KIND_CONTACT_CONFLICT, "联系人冲突"),
        (KIND_SEND_FAILED, "发送失败"),
        (KIND_UNKNOWN_RESULT, "结果未知"),
        (KIND_EXPIRED_REMINDER, "过期提醒"),
        (KIND_MATCH_CONFLICT, "匹配冲突"),
        (KIND_EVENT_CONFLICT, "事件内容冲突"),
        (KIND_RESULT_CONFLICT, "结果回报冲突"),
    ]
    STATUS_OPEN = "open"
    STATUS_RESOLVED = "resolved"
    STATUS_CHOICES = [(STATUS_OPEN, "待处理"), (STATUS_RESOLVED, "已处理")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=32, choices=KIND_CHOICES)
    classroom_id = models.UUIDField(null=True, blank=True)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT, null=True, blank=True)
    notice_code = models.CharField(max_length=32, blank=True)
    command_id = models.UUIDField(null=True, blank=True)
    event_id = models.UUIDField(null=True, blank=True)
    detail = models.TextField(blank=True)
    owner = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_OPEN)
    resolution = models.TextField(blank=True)
    resolved_by = models.CharField(max_length=128, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["classroom_id", "kind", "status"])]

    def __str__(self):
        return f"{self.kind}:{self.id.hex[:8]}"


class ReplyChoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.ForeignKey(BotAccount, on_delete=models.PROTECT)
    sender_key = models.CharField(max_length=128)
    source_event = models.ForeignKey(InboxEvent, on_delete=models.PROTECT)
    candidate_ids = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    superseded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bot", "sender_key", "source_event"], name="uniq_reply_choice")
        ]
        indexes = [models.Index(fields=["bot", "sender_key"])]

    def __str__(self):
        return f"choice:{self.sender_key}:{self.id.hex[:8]}"
