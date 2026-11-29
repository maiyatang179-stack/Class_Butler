"""解析协议：封闭输入、五意图判别联合、严格校验（证据子串、时间顺序、小组存在性）。

协议中不存在任何联系人或发送类字段，模型无权选择好友或执行发送。
"""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class PublishItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    audience_type: Literal["group", "class"]
    audience_label: str
    due_at: datetime
    remind_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    submission_method: str | None = None
    location: str | None = None
    evidence: str
    # 第 15 批：模型建议的通知类型与补充信息，均可省略；类型由 workflows 按模板表校验
    template: str | None = None
    materials: str | None = None
    link: str | None = None
    # 第 16 批：长通知的其他要点（活动时间、人数、加分等），每行“标签：内容”
    highlights: list[str] = Field(default_factory=list)  # 条数由 workflows 截到 6 行，这里不限，免得整条识别失败


class ReviseChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    due_at: datetime | None = None
    remind_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    title: str | None = None


class ExtractRequest(BaseModel):
    """解析输入：仅原文、发送时间、时区和本班可选小组名。"""

    model_config = ConfigDict(extra="forbid")

    text: str
    sent_at: datetime
    timezone: str
    known_groups: list[str] = Field(default_factory=list)
    # 第 15 批：本班最近通知的概况（编号、事项、时间、完成人数），只含统计数字，不含学生姓名
    recent_notices: list[dict] = Field(default_factory=list)


class ExtractResult(BaseModel):
    _verified_model: str = PrivateAttr(default="")
    model_config = ConfigDict(extra="forbid")

    intent: Literal["publish", "revise", "cancel", "query", "unknown", "chat"]
    items: list[PublishItem] = Field(default_factory=list)
    target_hint: str | None = None
    changes: ReviseChanges | None = None
    filter_hint: str | None = None
    questions: list[str] = Field(default_factory=list)
    reply: str | None = Field(default=None, max_length=1200)

    @model_validator(mode="after")
    def _check_shape(self):
        if self.intent == "chat" and not (self.reply or "").strip():
            raise ValueError("chat 意图必须包含回复")
        if self.intent == "publish" and not self.items:
            raise ValueError("publish 意图必须至少包含一个事项")
        if self.intent == "revise" and (not self.target_hint or self.changes is None):
            raise ValueError("revise 意图必须包含目标与变更字段")
        if self.intent == "unknown" and not self.questions:
            raise ValueError("unknown 意图必须包含澄清问题")
        return self


def validate_result(request: ExtractRequest, result: ExtractResult) -> ExtractResult:
    """领域校验：证据子串、时间顺序、小组存在性。失败抛 ValueError，由调用方降级草稿。"""
    if result.intent == "publish":
        for item in result.items:
            if not item.evidence.strip() or item.evidence not in request.text:
                raise ValueError("证据必须是原文子串")
            if item.due_at <= request.sent_at:
                raise ValueError("截止时间必须晚于消息发送时间")
            if item.remind_before_minutes is not None:
                remind_at = item.due_at - timedelta(minutes=item.remind_before_minutes)
                if remind_at < request.sent_at:
                    raise ValueError("提醒时间早于消息发送时间，请确认提醒提前量")
            if item.audience_type == "group" and item.audience_label not in request.known_groups:
                raise ValueError(f"小组「{item.audience_label}」不在本班名册")
            if item.location is not None and item.location and item.location not in request.text:
                raise ValueError("地点必须是原文子串")
    if result.intent == "revise" and result.changes and result.changes.due_at:
        if result.changes.due_at <= request.sent_at:
            raise ValueError("新的截止时间必须晚于消息发送时间")
    return result


def degraded_result(reason: str) -> ExtractResult:
    """超时、格式异常、证据不符统一降级为草稿（unknown 意图 + 澄清问题）。"""
    return ExtractResult(
        intent="unknown",
        questions=[f"通知解析未能完成（{reason}），请补充事项、对象和时间，或由班委在网站手工创建。"],
    )


class DraftEdits(BaseModel):
    """对话中老师要求修改草稿的字段；未提到的字段保持 None。"""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=60)
    due_at: datetime | None = None
    remind_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    location: str | None = None
    materials: str | None = None
    link: str | None = None
    submission_method: str | None = None


class ChatRequest(BaseModel):
    """班务对话输入：老师这句话、当前草稿卡片、最近几轮对话与本班通知概况。"""

    model_config = ConfigDict(extra="forbid")

    text: str
    sent_at: datetime
    timezone: str
    draft_card: str = ""
    history: list[dict] = Field(default_factory=list)
    recent_notices: list[dict] = Field(default_factory=list)


class ChatResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply: str = Field(min_length=1, max_length=1200)
    edits: DraftEdits | None = None
