"""Narrow, typed agent tools (Phase 1). Claude sees the JSON schemas; the application validates and runs.

Every tool declares its version, risk, approval requirement, the permission the *requesting user* must
hold in the run's business unit, a strict input schema for the model (no constraints the API's strict mode
rejects), a Pydantic model that enforces the real limits, a deterministic summary for approval screens and
a handler. Tools never accept a business unit: the scope always comes from the run.

The two risky tools only *simulate* their external side effect in Phase 1 (``simulated: true``).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.agents.canonical import canonical_json
from app.domains.identity.policy import Permission
from app.infrastructure.models import AgentRun, Task

# Never registered, whatever a prompt, a document or a model output asks for (blueprint section 6.4).
PROHIBITED_TOOL_NAMES = frozenset(
    {
        "run_sql",
        "run_shell",
        "read_any_file",
        "fetch_any_url",
        "publish_anything_without_policy_check",
        "change_user_role",
        "transfer_money",
    }
)
MAX_SCHEDULE_AHEAD = timedelta(days=90)


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ToolArgsInvalid(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason[:100]
        super().__init__(self.reason)


# ---------------------------------------------------------------------- argument validation
def _line(max_length: int, min_length: int = 1) -> AfterValidator:
    def validate(value: str) -> str:
        try:
            return clean_single_line(value, max_length=max_length, min_length=min_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _text(max_length: int, *, required: bool) -> AfterValidator:
    def validate(value: str | None) -> str | None:
        if value is None:
            if required:
                raise PydanticCustomError("missing_text", "text required")
            return None
        try:
            cleaned = clean_multi_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc
        if not cleaned and required:
            raise PydanticCustomError("too_short", "text required")
        return cleaned or None

    return AfterValidator(validate)


def _hashtag(value: str) -> str:
    tag = value.strip()
    body = tag[1:]
    if not (
        tag.startswith("#") and 1 <= len(body) <= 50 and body.isascii() and body.replace("_", "").isalnum()
    ):
        raise PydanticCustomError("invalid_hashtag", "invalid hashtag")
    return tag


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class CreateSubtaskDraftArgs(ToolArgs):
    title: Annotated[str, Field(max_length=1000), _line(200, 3)]
    description: Annotated[str | None, Field(max_length=8000), _text(2000, required=False)]
    priority: Annotated[int, Field(ge=1, le=5)]


ContentChannel = Literal["INSTAGRAM", "TIKTOK", "YOUTUBE", "FACEBOOK", "WEBSITE", "EMAIL"]


class DraftContentBriefArgs(ToolArgs):
    title: Annotated[str, Field(max_length=1000), _line(200, 3)]
    objective: Annotated[str, Field(max_length=4000), _text(1000, required=True)]
    audience: Annotated[str, Field(max_length=1000), _line(200, 2)]
    key_messages: Annotated[
        list[Annotated[str, Field(max_length=1000), _line(200, 2)]], Field(min_length=1, max_length=5)
    ]
    channels: Annotated[list[ContentChannel], Field(min_length=1, max_length=4)]

    @field_validator("channels")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise PydanticCustomError("duplicate_channel", "channels must be unique")
        return value


class SendClientMessageArgs(ToolArgs):
    recipient_name: Annotated[str, Field(max_length=1000), _line(120, 2)]
    channel: Literal["EMAIL", "WHATSAPP"]
    subject: Annotated[str, Field(max_length=1000), _line(150, 3)]
    body: Annotated[str, Field(max_length=8000), _text(2000, required=True)]


class PublishSocialPostArgs(ToolArgs):
    channel: Literal["INSTAGRAM", "TIKTOK", "YOUTUBE", "FACEBOOK"]
    caption: Annotated[str, Field(max_length=8800), _text(2200, required=True)]
    hashtags: Annotated[
        list[Annotated[str, Field(max_length=60), AfterValidator(_hashtag)]], Field(max_length=30)
    ]
    scheduled_for: datetime | None

    @field_validator("scheduled_for")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise PydanticCustomError("timezone_required", "timezone required")
        return value


# ---------------------------------------------------------------------- execution
@dataclass(frozen=True)
class ToolContext:
    session: AsyncSession
    run: AgentRun
    step_id: uuid.UUID
    now: datetime


ToolHandler = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


async def _create_subtask_draft(ctx: ToolContext, args: CreateSubtaskDraftArgs) -> dict[str, Any]:
    task = Task(
        id=uuid.uuid4(),
        business_unit_id=ctx.run.business_unit_id,
        title=args.title,
        description=args.description,
        task_type="GENERAL",
        status="DRAFT",
        priority=args.priority,
        requested_by=ctx.run.requested_by,
        assigned_agent_key=None,
        parent_task_id=ctx.run.task_id,
        due_at=None,
        created_at=ctx.now,
        updated_at=ctx.now,
        version=1,
    )
    ctx.session.add(task)
    await ctx.session.flush()
    return {"task_id": str(task.id), "title": task.title, "status": task.status}


async def _draft_content_brief(_ctx: ToolContext, args: DraftContentBriefArgs) -> dict[str, Any]:
    return {"brief": args.model_dump(mode="json"), "stored": True}


def _simulated_reference(prefix: str, step_id: uuid.UUID) -> str:
    return f"SIM-{prefix}-{step_id.hex[:12].upper()}"


async def _send_client_message(ctx: ToolContext, args: SendClientMessageArgs) -> dict[str, Any]:
    return {
        "simulated": True,
        "external_reference": _simulated_reference("MSG", ctx.step_id),
        "channel": args.channel,
        "recipient_name": args.recipient_name,
        "sent_at": ctx.now.isoformat(),
    }


async def _publish_social_post(ctx: ToolContext, args: PublishSocialPostArgs) -> dict[str, Any]:
    return {
        "simulated": True,
        "external_reference": _simulated_reference("POST", ctx.step_id),
        "channel": args.channel,
        "scheduled_for": args.scheduled_for.isoformat() if args.scheduled_for else None,
        "published_at": None if args.scheduled_for else ctx.now.isoformat(),
    }


def _publish_rules(args: PublishSocialPostArgs, now: datetime) -> str | None:
    if args.scheduled_for is not None:
        if args.scheduled_for <= now:
            return "scheduled_in_past"
        if args.scheduled_for > now + MAX_SCHEDULE_AHEAD:
            return "scheduled_too_far_ahead"
    return None


def _clip(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------- JSON schemas shown to the model
def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_NULLABLE_STRING: dict[str, Any] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_STRING_LIST: dict[str, Any] = {"type": "array", "items": {"type": "string"}}


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    version: int
    description: str
    risk: RiskLevel
    permission: Permission
    args_model: type[ToolArgs]
    input_schema: Mapping[str, Any]
    handler: ToolHandler
    summarize: Callable[[Any], str]
    rule: Callable[[Any, datetime], str | None] | None = None

    @property
    def requires_approval(self) -> bool:
        return self.risk is not RiskLevel.LOW

    def api_definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
            "strict": True,
        }

    def validate_args(self, raw: Any, now: datetime) -> ToolArgs:
        """Strict validation of model-proposed arguments plus the tool's business rules."""
        if not isinstance(raw, Mapping):
            raise ToolArgsInvalid("invalid_arguments:not_an_object")
        try:
            args = self.args_model.model_validate_json(canonical_json(dict(raw)))
        except ValidationError as exc:
            errors = exc.errors()
            kind = errors[0]["type"] if errors else "invalid"
            raise ToolArgsInvalid(f"invalid_arguments:{kind}") from exc
        except (TypeError, ValueError) as exc:  # e.g. NaN or values that are not JSON
            raise ToolArgsInvalid("invalid_arguments:not_json") from exc
        if self.rule is not None:
            violation = self.rule(args, now)
            if violation:
                raise ToolArgsInvalid(f"business_rule:{violation}")
        return args


_DEFINITIONS = (
    ToolDefinition(
        name="create_subtask_draft",
        version=1,
        description=(
            "Create a DRAFT subtask under the task being planned, in the same business unit. Use it to "
            "break the work into concrete steps a person will pick up. Title at most 200 characters, "
            "description at most 2000 characters (or null), priority 1 (highest) to 5 (lowest)."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.TASKS_CREATE,
        args_model=CreateSubtaskDraftArgs,
        input_schema=_schema(
            {
                "title": {"type": "string", "description": "Subtask title, at most 200 characters."},
                "description": {
                    **_NULLABLE_STRING,
                    "description": "Details (at most 2000 characters) or null.",
                },
                "priority": {
                    "type": "integer",
                    "enum": [1, 2, 3, 4, 5],
                    "description": "1 highest, 5 lowest.",
                },
            }
        ),
        handler=_create_subtask_draft,
        summarize=lambda a: _clip(f"Buat draft subtask: {a.title}"),
    ),
    ToolDefinition(
        name="draft_content_brief",
        version=1,
        description=(
            "Write a structured content brief (title, objective, audience, 1-5 key messages, 1-4 channels) "
            "and store it with the plan for people to review. Nothing is published."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.TASKS_CREATE,
        args_model=DraftContentBriefArgs,
        input_schema=_schema(
            {
                "title": {"type": "string", "description": "Brief title, at most 200 characters."},
                "objective": {
                    "type": "string",
                    "description": "What the content must achieve (<= 1000 chars).",
                },
                "audience": {"type": "string", "description": "Target audience, at most 200 characters."},
                "key_messages": {
                    **_STRING_LIST,
                    "description": "1 to 5 key messages, each <= 200 characters.",
                },
                "channels": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["INSTAGRAM", "TIKTOK", "YOUTUBE", "FACEBOOK", "WEBSITE", "EMAIL"],
                    },
                    "description": "1 to 4 distinct channels.",
                },
            }
        ),
        handler=_draft_content_brief,
        summarize=lambda a: _clip(f"Susun brief konten: {a.title}"),
    ),
    ToolDefinition(
        name="send_client_message",
        version=1,
        description=(
            "Propose a message to a client or customer. A person must approve the exact message before it is "
            "sent. Recipient name <= 120 characters, subject <= 150 characters, body <= 2000 characters."
        ),
        risk=RiskLevel.MEDIUM,
        permission=Permission.CLIENT_MESSAGES_SEND,
        args_model=SendClientMessageArgs,
        input_schema=_schema(
            {
                "recipient_name": {"type": "string", "description": "Name of the client or customer."},
                "channel": {"type": "string", "enum": ["EMAIL", "WHATSAPP"]},
                "subject": {"type": "string", "description": "Subject line, at most 150 characters."},
                "body": {"type": "string", "description": "Message text, at most 2000 characters."},
            }
        ),
        handler=_send_client_message,
        summarize=lambda a: _clip(f"Kirim pesan {a.channel} ke {a.recipient_name}: {a.subject}"),
    ),
    ToolDefinition(
        name="publish_social_post",
        version=1,
        description=(
            "Propose publishing (or scheduling) a social media post. A person with high-risk approval "
            "rights must approve the exact post first. Caption <= 2200 characters, up to 30 hashtags like "
            "#KopiBukaTutup, scheduled_for is an ISO-8601 date-time with timezone in the next 90 days, or "
            "null to publish now."
        ),
        risk=RiskLevel.HIGH,
        permission=Permission.SOCIAL_POSTS_PUBLISH,
        args_model=PublishSocialPostArgs,
        input_schema=_schema(
            {
                "channel": {"type": "string", "enum": ["INSTAGRAM", "TIKTOK", "YOUTUBE", "FACEBOOK"]},
                "caption": {"type": "string", "description": "Post caption, at most 2200 characters."},
                "hashtags": {**_STRING_LIST, "description": "Up to 30 hashtags, each starting with #."},
                "scheduled_for": {
                    "anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}],
                    "description": "When to publish (with timezone), or null for now.",
                },
            }
        ),
        handler=_publish_social_post,
        summarize=lambda a: _clip(
            f"Publikasikan post {a.channel}"
            + (f" terjadwal {a.scheduled_for.isoformat()}" if a.scheduled_for else "")
            + f": {a.caption[:120]}"
        ),
        rule=_publish_rules,
    ),
)

TOOLS: Mapping[str, ToolDefinition] = MappingProxyType({tool.name: tool for tool in _DEFINITIONS})
