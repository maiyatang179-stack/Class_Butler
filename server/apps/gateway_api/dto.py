from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class InboundEventModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    event_id: str
    bot_key: str
    source_message_id: str
    occurred_at: str
    chat_type: Literal["group", "direct"]
    conversation_key: str
    sender_key: str
    mentioned_bot: bool
    text: str


class HeartbeatModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_key: str
    account_fingerprint: str = ""
    instance_id: str
    epoch: int = 1
    logged_in: bool = True
    version: str = ""
    adapter_mode: str = ""


class RosterMemberModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_key: str
    nickname: str = ""
    is_friend: bool = False


class RosterSnapshotModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_key: str
    room_key: str
    snapshot_at: str
    members: list[RosterMemberModel]


class ClaimModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_key: str
    lease_token: str
    batch_size: int = Field(default=10, ge=1, le=50)


class CommandResultModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_id: str
    lease_token: str
    status: Literal["accepted", "failed", "unknown"]
    executed_at: str
    provider_message_id: str | None = None
    error_code: str | None = None
