"""Narrow, typed agent tools (Phase 1). Claude sees the JSON schemas; the application validates and runs.

Every tool declares its version, risk, approval requirement, the permission the *requesting user* must
hold in the run's business unit, a strict input schema for the model (no constraints the API's strict mode
rejects), a Pydantic model that enforces the real limits, a deterministic summary for approval screens and
a handler. Tools never accept a business unit: the scope always comes from the run.

The two risky tools only *simulate* their external side effect in Phase 1 (``simulated: true``).

Phase 2 adds two drafting tools for the creative project linked to the run's task (docs/phase-2/DESIGN.md
section 11): ``draft_creative_brief`` and ``draft_storyboard``. They write drafts a person still approves;
the project comes from the task, never from the model, and the content rules are the API's.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.agents.canonical import canonical_json
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.creative import briefs, drafts
from app.domains.creative.profiles import RenderProfile
from app.domains.creative.storyboard import MAX_SCENES, StoryboardInvalid, StoryboardSpec
from app.domains.creative.storyboards import storyboard_created_metadata
from app.domains.identity.policy import Permission
from app.domains.media.limits import MediaLimits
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


class DraftCreativeBriefArgs(ToolArgs):
    """A new version of the project's brief: the API's ``BriefIn``. ``validate_brief`` checks it again."""

    objective: Annotated[str, Field(max_length=4000), _text(briefs.OBJECTIVE_MAX_LENGTH, required=True)]
    audience: Annotated[str, Field(max_length=1000), _line(briefs.AUDIENCE_MAX_LENGTH)]
    key_messages: Annotated[
        list[Annotated[str, Field(max_length=1000), _line(briefs.KEY_MESSAGE_MAX_LENGTH)]],
        Field(min_length=1, max_length=briefs.MAX_KEY_MESSAGES),
    ]
    target_duration_seconds: Annotated[
        int, Field(ge=briefs.MIN_DURATION_SECONDS, le=briefs.MAX_DURATION_SECONDS)
    ]
    profile: RenderProfile
    style_notes: Annotated[
        str | None, Field(max_length=4000), _text(briefs.STYLE_NOTES_MAX_LENGTH, required=False)
    ]


# The storyboard exactly as the API takes it (docs/phase-2/DESIGN.md section 7). Its numbers are validated
# from JSON numbers only and dumped as JSON numbers, so a stored step input validates again unchanged.
DraftStoryboardArgs = StoryboardSpec


# ---------------------------------------------------------------------- execution
@dataclass(frozen=True)
class ToolContext:
    session: AsyncSession
    run: AgentRun
    step_id: uuid.UUID
    now: datetime
    limits: MediaLimits  # the worker's configured media limits (storyboards are checked against them)
    # Audit events of the tool's own changes: recorded by the executor only when the handler succeeds.
    audit: list[AuditEvent] = field(default_factory=list)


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


@contextmanager
def _domain_rules() -> Iterator[None]:
    """A refusal by the domain's rules fails the step with its reason, like a planning-time denial."""
    try:
        yield
    except StoryboardInvalid as exc:  # every problem is a field error: the first one is the reason
        first = exc.field_errors[0].code if exc.field_errors else "storyboard_invalid"
        raise ToolArgsInvalid(f"business_rule:{first}") from exc
    except ValidationFailed as exc:
        first = exc.field_errors[0].code if exc.field_errors else "invalid"
        raise ToolArgsInvalid(f"invalid_arguments:{first}") from exc
    except Conflict as exc:
        raise ToolArgsInvalid(f"business_rule:{exc.code.lower()}") from exc


async def _draft_creative_brief(ctx: ToolContext, args: DraftCreativeBriefArgs) -> dict[str, Any]:
    content = briefs.BriefContent(
        objective=args.objective,
        audience=args.audience,
        key_messages=tuple(args.key_messages),
        target_duration_seconds=args.target_duration_seconds,
        profile=args.profile.value,
        style_notes=args.style_notes,
    )
    with _domain_rules():
        drafted = await drafts.draft_brief(
            ctx.session,
            task_id=ctx.run.task_id,
            business_unit_id=ctx.run.business_unit_id,
            content=content,
            author_id=ctx.run.requested_by,
            run_id=ctx.run.id,
            now=ctx.now,
        )
    return {
        "project_id": str(drafted.project.id),
        "brief_id": str(drafted.brief.id),
        "brief_version": drafted.brief.version_number,
        "status": drafted.brief.status,
    }


async def _draft_storyboard(ctx: ToolContext, args: StoryboardSpec) -> dict[str, Any]:
    with _domain_rules():
        drafted = await drafts.draft_storyboard(
            ctx.session,
            task_id=ctx.run.task_id,
            business_unit_id=ctx.run.business_unit_id,
            spec=args,
            author_id=ctx.run.requested_by,
            run_id=ctx.run.id,
            now=ctx.now,
            limits=ctx.limits,
        )
    storyboard, project = drafted.storyboard, drafted.project
    ctx.audit.append(
        AuditEvent(
            action="creative.storyboard.created",
            resource_type="creative_project",
            resource_id=str(project.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=project.business_unit_id,
            run_id=ctx.run.id,
            metadata=storyboard_created_metadata(
                storyboard, project=project, status_from=drafted.status_from
            ),
        )
    )
    return {
        "project_id": str(project.id),
        "storyboard_id": str(storyboard.id),
        "storyboard_version": storyboard.version_number,
        "spec_hash": storyboard.spec_hash,
        "total_duration_s": str(storyboard.total_duration_seconds),
        "project_status": project.status,
    }


def _needs_creative_project(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check on what the run was given: the handler checks the project again."""
    return None if snapshot.get("creative_project") else "no_creative_project"


def _one_line(text: str, limit: int) -> str:
    return _clip(" ".join(text.split()), limit)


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
_NULLABLE_NUMBER: dict[str, Any] = {"anyOf": [{"type": "number"}, {"type": "null"}]}
_STRING_LIST: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
_PROFILE: dict[str, Any] = {
    "type": "string",
    "enum": [profile.value for profile in RenderProfile],
    "description": "Output format: landscape_1080p (1920x1080), vertical_1080p (1080x1920), square_1080.",
}
_TEXT_OVERLAY: dict[str, Any] = _schema(
    {
        "content": {
            "type": "string",
            "description": "Plain text, at most 120 characters on at most 2 lines.",
        },
        "position": {"type": "string", "enum": ["TOP", "CENTER", "BOTTOM"]},
        "size": {"type": "string", "enum": ["S", "M", "L"]},
    }
)
_SCENE: dict[str, Any] = _schema(
    {
        "asset_version_id": {
            "type": "string",
            "format": "uuid",
            "description": "version_id of a VIDEO or IMAGE entry of <asset_catalog>.",
        },
        "kind": {"type": "string", "enum": ["VIDEO", "IMAGE"], "description": "The kind of that entry."},
        "in_s": {
            **_NULLABLE_NUMBER,
            "description": "VIDEO: start in the clip, seconds (null: 0). IMAGE: null.",
        },
        "out_s": {
            **_NULLABLE_NUMBER,
            "description": "VIDEO: end in the clip, at most its duration (null: its end). IMAGE: null.",
        },
        "duration_s": {
            **_NULLABLE_NUMBER,
            "description": "IMAGE: seconds on screen, 0.5 to 60. VIDEO: null.",
        },
        "fit": {
            "type": "string",
            "enum": ["FIT", "FILL"],
            "description": "FIT shows the whole picture with bars; FILL crops it to fill the frame.",
        },
        "keep_audio": {"type": "boolean", "description": "Keep the clip's own sound."},
        "audio_volume": {"type": "number", "description": "Volume of the clip's sound, 0 to 1."},
        "transition": {
            "type": "string",
            "enum": ["CUT", "CROSSFADE"],
            "description": "How the scene follows the previous one. The first scene is a CUT.",
        },
        "transition_s": {
            "type": "number",
            "description": "Crossfade length, 0.25 to 2 seconds (any for CUT).",
        },
        "text": {"anyOf": [_TEXT_OVERLAY, {"type": "null"}], "description": "Text over the scene, or null."},
    }
)
_MUSIC: dict[str, Any] = _schema(
    {
        "asset_version_id": {
            "type": "string",
            "format": "uuid",
            "description": "version_id of an AUDIO entry of <asset_catalog>.",
        },
        "volume": {"type": "number", "description": "0 to 1."},
        "fade_in_s": {"type": "number", "description": "0 to 5 seconds."},
        "fade_out_s": {"type": "number", "description": "0 to 5 seconds."},
    }
)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    version: int
    description: str
    risk: RiskLevel
    permission: Permission
    args_model: type[BaseModel]
    input_schema: Mapping[str, Any]
    handler: ToolHandler
    summarize: Callable[[Any], str]
    rule: Callable[[Any, datetime], str | None] | None = None
    also_requires: tuple[Permission, ...] = ()  # further permissions the requester must hold in the unit
    # Checked at planning time against the run's input snapshot (no database access): a reason, or None.
    precondition: Callable[[Mapping[str, Any]], str | None] | None = None

    @property
    def requires_approval(self) -> bool:
        return self.risk is not RiskLevel.LOW

    @property
    def permissions(self) -> tuple[Permission, ...]:
        """Every permission the requester (and an approver) must hold in the run's unit."""
        return (self.permission, *self.also_requires)

    def api_definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": copy.deepcopy(dict(self.input_schema)),
            "strict": True,
        }

    def validate_args(self, raw: Any, now: datetime) -> BaseModel:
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
    ToolDefinition(
        name="draft_creative_brief",
        version=1,
        description=(
            "Write a new DRAFT version of the brief of the video project linked to this task, for a person "
            "to review and approve. Only for a task with a <creative_project>; the application finds the "
            "project. objective at most 1000 characters; audience one line of at most 200; 1 to 5 "
            "key_messages, one line of at most 200 each; target_duration_seconds 5 to 180; profile; "
            "style_notes at most 1000 characters, or null. Nothing is approved or rendered."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.CREATIVE_EDIT,
        args_model=DraftCreativeBriefArgs,
        input_schema=_schema(
            {
                "objective": {
                    "type": "string",
                    "description": "What the video must achieve (<= 1000 chars).",
                },
                "audience": {"type": "string", "description": "Who it is for, one line (<= 200 chars)."},
                "key_messages": {
                    **_STRING_LIST,
                    "description": "1 to 5 key messages, one line of at most 200 characters each.",
                },
                "target_duration_seconds": {"type": "integer", "description": "Planned length, 5 to 180."},
                "profile": _PROFILE,
                "style_notes": {
                    **_NULLABLE_STRING,
                    "description": "Tone, look and pacing (<= 1000 chars), or null.",
                },
            }
        ),
        handler=_draft_creative_brief,
        summarize=lambda a: _clip(
            f"Susun draf brief video ({a.profile.value}, {a.target_duration_seconds} detik): "
            + _one_line(a.objective, 200)
        ),
        precondition=_needs_creative_project,
    ),
    ToolDefinition(
        name="draft_storyboard",
        version=1,
        description=(
            "Write a new storyboard version (the timeline of the video) for the video project linked to this "
            "task, for a person to review before anything is rendered. Only when the project's brief is "
            "approved; use its profile. Use only version_id values of <asset_catalog>, with their kind. "
            f"1 to {MAX_SCENES} scenes, in order; the first one is a CUT. A VIDEO scene plays its clip from "
            "in_s to out_s; an IMAGE scene lasts duration_s. Every scene lasts at least 0.5 seconds and "
            "longer than the crossfades into and out of it. The video lasts at most 180 seconds (a CROSSFADE "
            "overlaps two scenes). Music is an AUDIO entry, or null."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.CREATIVE_EDIT,
        also_requires=(Permission.ASSETS_READ,),  # like the API: its answers describe the selected assets
        args_model=DraftStoryboardArgs,
        input_schema=_schema(
            {
                "profile": _PROFILE,
                "scenes": {"type": "array", "items": _SCENE, "description": "1 to 30 scenes, in order."},
                "music": {
                    "anyOf": [_MUSIC, {"type": "null"}],
                    "description": "Music under the video, or null.",
                },
            }
        ),
        handler=_draft_storyboard,
        summarize=lambda a: _clip(
            f"Susun draf storyboard ({a.profile.value}): {len(a.scenes)} adegan"
            + (", dengan musik" if a.music is not None else "")
        ),
        precondition=_needs_creative_project,
    ),
)

TOOLS: Mapping[str, ToolDefinition] = MappingProxyType({tool.name: tool for tool in _DEFINITIONS})


class PermissionHolder(Protocol):
    """The requester: a ``Principal`` when the run is created, its current ``Actor`` when it is planned."""

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool: ...


def offered_tools(
    granted: Iterable[str],
    snapshot: Mapping[str, Any],
    *,
    requester: PermissionHolder,
    business_unit_id: uuid.UUID,
) -> tuple[str, ...]:
    """The tools the model is shown for one run: the agent's granted tools for which the requester holds
    every permission in the run's unit and whose precondition the run's frozen input snapshot meets. A tool
    the model could only propose to have it denied (and its whole plan with it) stays out of its reach, and
    its schema out of the request, whose size sets the worst-case reservation against the run budget
    (ADR-011). This narrows what the model sees and authorizes nothing: the planner and the executor still
    check every proposal, permissions and preconditions included."""
    return tuple(
        name
        for name in granted
        if all(requester.can_in_business_unit(p, business_unit_id) for p in TOOLS[name].permissions)
        and ((precondition := TOOLS[name].precondition) is None or precondition(snapshot) is None)
    )
