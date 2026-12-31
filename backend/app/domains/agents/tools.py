"""Narrow, typed agent tools (Phase 1). Claude sees the JSON schemas; the application validates and runs.

Every tool declares its version, risk, approval requirement, the permission the *requesting user* must
hold in the run's business unit, a strict input schema for the model (no constraints the API's strict mode
rejects), a Pydantic model that enforces the real limits, a deterministic summary for approval screens and
a handler. Tools never accept a business unit: the scope always comes from the run.

``send_client_message`` only *simulates* its external side effect (``simulated: true``).

Phase 2 adds two drafting tools for the creative project linked to the run's task (docs/phase-2/DESIGN.md
section 11): ``draft_creative_brief`` and ``draft_storyboard``. They write drafts a person still approves;
the project comes from the task, never from the model, and the content rules are the API's.

Phase 3 adds two drafting tools for stock work (docs/phase-3/DESIGN.md section 10):
``create_stock_idea_draft`` proposes an idea in the stock unit and ``draft_stock_metadata`` writes a metadata
draft for the one item linked to the task. The item comes from the run's snapshot, never from the model; the
text rules are ``stock/text.py``'s, so a refused title fails the step instead of being cut.

Phase 4 adds two drafting tools for client work (docs/phase-4/DESIGN.md section 10): ``draft_client_intake``
turns a client's request pasted into the task into a brief draft with open questions and suggested packages,
and ``draft_client_message`` drafts a message a person copies and sends. The client and project come from the
task's link (the run's snapshot), never from the model. No text holds an amount; a message names figures,
document numbers, dates and the bank account only as placeholders (``clients/placeholders.py``), filled from
data for the person who copies it. ``send_client_message`` is never offered for a Client Services task: there,
a person sends.

Phase 5 adds two drafting tools for KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 10):
``request_hpp_preview`` asks for an HPP and margin what-if (a product with options, cost changes in percent, a
new price) that the backend computes from today's figures for a person with ``kopi.costs.read``, and
``draft_kopi_daily_summary`` drafts a daily summary whose every figure is a placeholder
(``kopi/placeholders.py``), filled from the daily report for a person with ``kopi.reports.read``. Codes come
from the run's catalog snapshot; nothing is priced, costed, ordered or stored but the draft.
``send_client_message`` is never offered for a Kopi task either.

Phase 8 adds two drafting tools for the social media of KOPI BUKA TUTUP (docs/phase-8/DESIGN.md section 6):
``draft_social_post`` leaves one post in the state Draf on the content calendar and ``draft_content_ideas``
three to seven ideas. Neither gives a time, an account or a file, and neither asks for approval. No text holds
a figure: a price is a placeholder of the price list, and a name of the menu may have its own ("Kopi Botol
1L").
``publish_social_post``, which only simulated, is gone: publishing is people's work (ADR-028).
"""

from __future__ import annotations

import copy
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.agents.canonical import canonical_json
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.clients import drafts as client_drafts
from app.domains.clients import placeholders as client_placeholders
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.creative import briefs, drafts
from app.domains.creative.profiles import RenderProfile
from app.domains.creative.storyboard import MAX_SCENES, StoryboardInvalid, StoryboardSpec
from app.domains.creative.storyboards import storyboard_created_metadata
from app.domains.identity.policy import Permission
from app.domains.kopi import drafts as kopi_drafts
from app.domains.kopi import placeholders as kopi_placeholders
from app.domains.kopi.prices import MAX_PRICE as KOPI_MAX_PRICE
from app.domains.kopi.text import CODE_PATTERN as KOPI_CODE
from app.domains.kopi.text import PRODUCT_CODE_PATTERN as KOPI_PRODUCT_CODE
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.marketing import drafts as marketing_drafts
from app.domains.marketing.ai_text import figures_in
from app.domains.marketing.fields import TITLE_MAX as POST_TITLE_MAX
from app.domains.media.limits import MediaLimits
from app.domains.publishing import text as post_text
from app.domains.publishing.prices import price_codes
from app.domains.stock import drafts as stock_drafts
from app.domains.stock import ideas as stock_ideas
from app.domains.stock.metadata import MetadataIn, clean_category_list
from app.domains.stock.text import TextRejected as StockTextRejected
from app.domains.stock.text import clean_description, clean_keywords, clean_line, clean_note, clean_title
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


def _stock_text(clean: Callable[[Any], Any]) -> AfterValidator:
    """Stock text is refused, never rewritten (``stock/text.py``): the refusal's code is the error type."""

    def validate(value: Any) -> Any:
        try:
            return clean(value)
        except StockTextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _idea_field(name: str) -> AfterValidator:
    return _stock_text(lambda value: stock_ideas.clean_idea_field(name, value))


# The marketplaces of ``stock.rules.base.PlatformKey`` (a unit test holds the two together).
StockPlatformName = Literal["adobe_stock", "shutterstock"]
_RawText = Annotated[str, Field(max_length=1000)]  # bounds the raw input; stock/text.py sets the real limit


class CreateStockIdeaDraftArgs(ToolArgs):
    """A ``PROPOSED`` idea, cleaned as the API cleans a person's (``ideas.clean_idea_fields``)."""

    title: Annotated[str, Field(max_length=1000), _idea_field("title")]
    concept: Annotated[str, Field(max_length=8000), _idea_field("concept")]
    shot_notes: Annotated[str | None, Field(max_length=8000), _idea_field("shot_notes")]
    keywords_seed: Annotated[list[_RawText], Field(max_length=100), _idea_field("keywords_seed")]
    target_platforms: Annotated[list[StockPlatformName], Field(max_length=4), _idea_field("target_platforms")]
    priority: Literal["LOW", "MEDIUM", "HIGH"]
    rationale: Annotated[str, Field(max_length=4000), _idea_field("rationale")]


_CategoryList = Annotated[list[_RawText], Field(max_length=20), _stock_text(clean_category_list)]


class StockCategoriesArgs(ToolArgs):
    """One list per marketplace (empty: no category), so the schema stays closed and fully required."""

    adobe_stock: _CategoryList
    shutterstock: _CategoryList


class DraftStockMetadataArgs(ToolArgs):
    """A metadata draft for the task's item: the API's ``MetadataIn``; ``clean_metadata`` checks it again."""

    title: Annotated[str, Field(max_length=1000), _stock_text(clean_title)]
    description: Annotated[str, Field(max_length=1000), _stock_text(clean_description)]
    keywords: Annotated[list[_RawText], Field(max_length=200), _stock_text(clean_keywords)]
    categories: StockCategoriesArgs


def _client_text(max_length: int, *, required: bool, multi_line: bool = False) -> AfterValidator:
    """Client draft text is refused, never rewritten (``clients/placeholders.py``): the refusal's code is the
    error type. An optional field left blank is null."""

    def validate(value: str | None) -> str | None:
        if value is None or (not required and not value.strip()):
            if required:
                raise PydanticCustomError("EMPTY", "text required")
            return None
        try:
            return client_placeholders.check_intake_text(value, max_length=max_length, multi_line=multi_line)
        except client_placeholders.DraftTextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _message_text(value: str) -> str:
    try:
        return client_placeholders.check_message_text(value)
    except client_placeholders.DraftTextRejected as exc:
        raise PydanticCustomError(exc.code, "text rejected") from exc


def _at_most(limit: int) -> AfterValidator:
    def validate(values: list[Any]) -> list[Any]:
        if len(values) > limit:
            raise PydanticCustomError("TOO_MANY", "too many items")
        return values

    return AfterValidator(validate)


# The render profiles by value, in their order (a unit test holds the two together).
IntakeFormat = Literal["landscape_1080p", "vertical_1080p", "square_1080"]
_PACKAGE_CODE = re.compile(r"[A-Z0-9_]{2,30}")  # a rate card item's code (``client_schemas.RateCardItemIn``)


def _package_code(value: str) -> str:
    if not _PACKAGE_CODE.fullmatch(value):
        raise PydanticCustomError("INVALID_PACKAGE_CODE", "invalid package code")
    return value


def _profile_order(values: list[str]) -> list[str]:
    """Each format once, in profile order: two plans with the same formats store the same draft."""
    chosen = set(values)
    return [profile for profile in get_args(IntakeFormat) if profile in chosen]


class SuggestedPackageArgs(ToolArgs):
    code: Annotated[str, Field(max_length=100), AfterValidator(_package_code)]
    video_count: Annotated[int, Field(ge=1, le=client_drafts.MAX_VIDEO_COUNT)]


def _unique_packages(values: list[SuggestedPackageArgs]) -> list[SuggestedPackageArgs]:
    codes = [package.code for package in values]
    if len(set(codes)) != len(codes):
        raise PydanticCustomError("DUPLICATE_PACKAGE", "a package is suggested twice")
    return values


_QuestionText = Annotated[
    str, Field(max_length=1000), _client_text(client_drafts.QUESTION_MAX, required=True)
]


class DraftClientIntakeArgs(ToolArgs):
    """An intake draft for the task's client: what the client asked for, in words, and never an amount."""

    objective: Annotated[
        str, Field(max_length=4000), _client_text(client_drafts.OBJECTIVE_MAX, required=True, multi_line=True)
    ]
    audience: Annotated[
        str | None, Field(max_length=4000), _client_text(client_drafts.AUDIENCE_MAX, required=False)
    ]
    key_message: Annotated[
        str | None, Field(max_length=4000), _client_text(client_drafts.KEY_MESSAGE_MAX, required=False)
    ]
    duration_s: Annotated[int | None, Field(ge=client_drafts.MIN_DURATION_S, le=client_drafts.MAX_DURATION_S)]
    formats: Annotated[list[IntakeFormat], Field(max_length=10), AfterValidator(_profile_order)]
    deadline_text: Annotated[
        str | None, Field(max_length=1000), _client_text(client_drafts.DEADLINE_MAX, required=False)
    ]
    budget_text: Annotated[
        str | None, Field(max_length=1000), _client_text(client_drafts.BUDGET_MAX, required=False)
    ]
    open_questions: Annotated[
        list[_QuestionText], Field(max_length=100), _at_most(client_drafts.MAX_QUESTIONS)
    ]
    suggested_packages: Annotated[
        list[SuggestedPackageArgs],
        Field(max_length=100),
        _at_most(client_drafts.MAX_SUGGESTED_PACKAGES),
        AfterValidator(_unique_packages),
    ]


class DraftClientMessageArgs(ToolArgs):
    """A message for a person to copy and send: placeholders for every figure, number, date and account."""

    kind: client_drafts.MessageKind
    text: Annotated[str, Field(max_length=8000), AfterValidator(_message_text)]


def _kopi_code(pattern: re.Pattern[str]) -> AfterValidator:
    def validate(value: str) -> str:
        if not pattern.fullmatch(value):
            raise PydanticCustomError("INVALID_CODE", "invalid code")
        return value

    return AfterValidator(validate)


def _unique_codes(values: list[str]) -> list[str]:
    if len(set(values)) != len(values):
        raise PydanticCustomError("DUPLICATE_OPTION", "an option is named twice")
    return values


def _not_zero(value: int) -> int:
    if value == 0:
        raise PydanticCustomError("ZERO_PERCENT", "a cost change is not 0 %")
    return value


def _summary_text(value: str) -> str:
    try:
        return kopi_placeholders.check_summary_text(value)
    except kopi_placeholders.DraftTextRejected as exc:
        raise PydanticCustomError(exc.code, "text rejected") from exc


class KopiCostChangeArgs(ToolArgs):
    item_code: Annotated[str, Field(max_length=100), _kopi_code(KOPI_CODE)]
    percent: Annotated[
        int,
        Field(ge=kopi_drafts.MIN_CHANGE_PERCENT, le=kopi_drafts.MAX_CHANGE_PERCENT),
        AfterValidator(_not_zero),
    ]


def _unique_items(values: list[KopiCostChangeArgs]) -> list[KopiCostChangeArgs]:
    codes = [change.item_code for change in values]
    if len(set(codes)) != len(codes):
        raise PydanticCustomError("DUPLICATE_ITEM", "an item is changed twice")
    return values


_KopiOptionCode = Annotated[str, Field(max_length=100), _kopi_code(KOPI_CODE)]


class RequestHppPreviewArgs(ToolArgs):
    """An HPP and margin what-if for one product of the run's catalog: codes, percentages and a price only."""

    product_code: Annotated[str, Field(max_length=100), _kopi_code(KOPI_PRODUCT_CODE)]
    option_codes: Annotated[
        list[_KopiOptionCode],
        Field(max_length=100),
        _at_most(kopi_drafts.MAX_PREVIEW_OPTIONS),
        AfterValidator(_unique_codes),
    ]
    cost_changes: Annotated[
        list[KopiCostChangeArgs],
        Field(max_length=100),
        _at_most(kopi_drafts.MAX_COST_CHANGES),
        AfterValidator(_unique_items),
    ]
    new_price: Annotated[int | None, Field(ge=1, le=int(KOPI_MAX_PRICE))]


class DraftKopiDailySummaryArgs(ToolArgs):
    """A daily summary for a person to read: every figure of the day is one of the placeholders."""

    business_date: date
    text: Annotated[str, Field(max_length=8000), AfterValidator(_summary_text)]


def _drafted_caption(value: str) -> str:
    """As the API takes a person's, and every price written so that the application can fill it."""
    caption = post_text.clean_caption(value)
    price_codes(caption)
    return caption


def _suggested_picture(value: str) -> str:
    note = clean_note(value, max_length=marketing_drafts.PICTURE_MAX)
    if note is None:
        raise StockTextRejected("EMPTY")
    return note


# The platforms of ``publishing.platforms`` (a unit test holds the two together).
SocialPlatformName = Literal["instagram", "facebook", "tiktok"]
_PostTitle = Annotated[
    str, Field(max_length=1000), _stock_text(lambda value: clean_line(value, max_length=POST_TITLE_MAX))
]


class DraftSocialPostArgs(ToolArgs):
    """One post for the content calendar of KOPI BUKA TUTUP, checked as the API checks a person's."""

    title: _PostTitle
    platform: SocialPlatformName
    caption: Annotated[str, Field(max_length=8800), _stock_text(_drafted_caption)]
    hashtags: Annotated[
        list[Annotated[str, Field(max_length=200)]],
        Field(max_length=30),
        _stock_text(post_text.clean_hashtags),
    ]
    picture: Annotated[
        str,
        Field(max_length=4000),
        _stock_text(_suggested_picture),
    ]
    product_code: Annotated[str | None, Field(max_length=100)]
    campaign_ref: Annotated[str | None, Field(max_length=10)]

    @model_validator(mode="after")
    def _fits(self) -> DraftSocialPostArgs:
        try:
            post_text.check_length(self.caption, self.hashtags)
        except StockTextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc
        return self


class ContentIdeaArgs(ToolArgs):
    title: _PostTitle
    sentence: Annotated[
        str,
        Field(max_length=4000),
        _stock_text(lambda value: clean_line(value, max_length=marketing_drafts.SENTENCE_MAX)),
    ]


class DraftContentIdeasArgs(ToolArgs):
    ideas: Annotated[
        list[ContentIdeaArgs],
        Field(min_length=marketing_drafts.IDEAS_MIN, max_length=marketing_drafts.IDEAS_MAX),
    ]

    @field_validator("ideas")
    @classmethod
    def _differ(cls, value: list[ContentIdeaArgs]) -> list[ContentIdeaArgs]:
        if len({idea.title.casefold() for idea in value}) != len(value):
            raise PydanticCustomError("duplicate_title", "every idea has a title of its own")
        return value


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


async def _create_stock_idea_draft(ctx: ToolContext, args: CreateStockIdeaDraftArgs) -> dict[str, Any]:
    with _domain_rules():
        drafted = await stock_drafts.draft_idea(
            ctx.session, run=ctx.run, fields=args.model_dump(), now=ctx.now
        )
    ctx.audit.append(
        AuditEvent(
            action="stock.idea.created",
            resource_type=stock_ideas.RESOURCE_TYPE,
            resource_id=str(drafted.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=ctx.run.business_unit_id,
            run_id=ctx.run.id,
            metadata={
                "status": drafted.status,
                "source": stock_ideas.IdeaSource.AGENT.value,
                "task_id": str(drafted.task_id),
            },
        )
    )
    return {"idea_id": str(drafted.id), "status": drafted.status}


def _snapshot_item_id(snapshot: Any) -> uuid.UUID | None:
    """The item the run was shown: the only one it may describe."""
    item = snapshot.get("stock_item") if isinstance(snapshot, Mapping) else None
    try:
        return uuid.UUID(str(item["id"])) if isinstance(item, Mapping) else None
    except (KeyError, ValueError):
        return None


async def _draft_stock_metadata(ctx: ToolContext, args: DraftStockMetadataArgs) -> dict[str, Any]:
    item_id = _snapshot_item_id(ctx.run.input_snapshot)
    if item_id is None:
        raise ToolArgsInvalid("business_rule:no_stock_item")
    meta = MetadataIn(
        title=args.title,
        description=args.description,
        keywords=args.keywords,
        categories={key: names for key, names in args.categories.model_dump().items() if names},
    )
    with _domain_rules():
        drafted = await stock_drafts.draft_metadata(
            ctx.session, run=ctx.run, item_id=item_id, meta=meta, now=ctx.now
        )
    ctx.audit.append(
        AuditEvent(
            action="stock.metadata.version_created",
            resource_type="stock_item",
            resource_id=str(drafted.item_id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=ctx.run.business_unit_id,
            run_id=ctx.run.id,
            metadata={
                "metadata_version_id": str(drafted.id),
                "version_number": drafted.version_number,
                "author": "AGENT",
            },
        )
    )
    return {
        "item_id": str(drafted.item_id),
        "metadata_version_id": str(drafted.id),
        "version_number": drafted.version_number,
    }


def _client_draft_event(ctx: ToolContext, drafted: client_drafts.Drafted, metadata: dict[str, Any]) -> None:
    ctx.audit.append(
        AuditEvent(
            action="client.draft.created",
            resource_type=client_drafts.RESOURCE_TYPE,
            resource_id=str(drafted.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=ctx.run.business_unit_id,
            run_id=ctx.run.id,
            metadata={
                "kind": drafted.kind.value,
                "task_id": str(ctx.run.task_id),
                "client_id": str(drafted.client_id),
                "client_project_id": None
                if drafted.client_project_id is None
                else str(drafted.client_project_id),
                **metadata,
            },
        )
    )


def _snapshot_checked(name: str, ctx: ToolContext, args: Any) -> None:
    """The planning-time snapshot rule, again when the step runs (a stored step input is re-validated)."""
    snapshot = ctx.run.input_snapshot if isinstance(ctx.run.input_snapshot, Mapping) else {}
    tool = TOOLS[name]
    for violation in (
        tool.precondition(snapshot) if tool.precondition is not None else None,
        tool.snapshot_rule(args, snapshot) if tool.snapshot_rule is not None else None,
    ):
        if violation:
            raise ToolArgsInvalid(f"business_rule:{violation}")


async def _draft_client_intake(ctx: ToolContext, args: DraftClientIntakeArgs) -> dict[str, Any]:
    _snapshot_checked("draft_client_intake", ctx, args)
    with _domain_rules():
        drafted = await client_drafts.draft_intake(
            ctx.session, run=ctx.run, content=args.model_dump(mode="json"), now=ctx.now
        )
    _client_draft_event(ctx, drafted, {"packages": len(args.suggested_packages)})
    return {"draft_id": str(drafted.id)}


async def _draft_client_message(ctx: ToolContext, args: DraftClientMessageArgs) -> dict[str, Any]:
    _snapshot_checked("draft_client_message", ctx, args)
    with _domain_rules():
        drafted = await client_drafts.draft_message(
            ctx.session, run=ctx.run, message_kind=args.kind, text=args.text, now=ctx.now
        )
    _client_draft_event(ctx, drafted, {"message_kind": args.kind})
    return {"draft_id": str(drafted.id)}


def _kopi_draft_event(ctx: ToolContext, drafted: kopi_drafts.Drafted) -> None:
    ctx.audit.append(
        AuditEvent(
            action="kopi.draft.created",
            resource_type=kopi_drafts.RESOURCE_TYPE,
            resource_id=str(drafted.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=ctx.run.business_unit_id,
            run_id=ctx.run.id,
            metadata={"kind": drafted.kind.value, "task_id": str(ctx.run.task_id)},
        )
    )


async def _request_hpp_preview(ctx: ToolContext, args: RequestHppPreviewArgs) -> dict[str, Any]:
    _snapshot_checked("request_hpp_preview", ctx, args)
    with _domain_rules():
        drafted = await kopi_drafts.draft_preview(
            ctx.session, run=ctx.run, content=args.model_dump(mode="json"), now=ctx.now
        )
    _kopi_draft_event(ctx, drafted)
    return {"draft_id": str(drafted.id)}


async def _draft_kopi_daily_summary(ctx: ToolContext, args: DraftKopiDailySummaryArgs) -> dict[str, Any]:
    _snapshot_checked("draft_kopi_daily_summary", ctx, args)
    with _domain_rules():
        drafted = await kopi_drafts.draft_summary(
            ctx.session, run=ctx.run, day=args.business_date, text=args.text, now=ctx.now
        )
    _kopi_draft_event(ctx, drafted)
    return {"draft_id": str(drafted.id)}


def _needs_kopi_catalog(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check: a Kopi task whose requester may read the catalog and costs or reports (the
    handler checks the unit again)."""
    if snapshot.get("kopi_unit") is not True:
        return "not_a_kopi_task"
    return None if isinstance(snapshot.get("kopi_catalog"), Mapping) else "no_kopi_catalog"


def _shown_by(shown: Mapping[str, Any], key: str, name: str) -> dict[Any, Mapping[str, Any]]:
    """The rows of a list the run was shown, by what the model calls them."""
    rows = shown.get(key)
    return {row.get(name): row for row in rows if isinstance(row, Mapping)} if isinstance(rows, list) else {}


def _shown_codes(catalog: Mapping[str, Any], key: str) -> dict[Any, Mapping[str, Any]]:
    return _shown_by(catalog, key, "code")


def _sellable(product: Mapping[str, Any], option_codes: Sequence[str]) -> bool:
    """The selection keeps to the group rules the run was shown: at most one option of a ``PILIH_SATU`` group
    (none: its default) and at most ``max_select`` of a ``TAMBAHAN`` group. An option whose group the run
    was not shown (a snapshot frozen before the rules were in it) cannot be vouched for."""
    groups = _shown_codes(product, "groups")
    options = _shown_codes(product, "options")
    picked: dict[Any, int] = {}
    for code in option_codes:
        group = options[code].get("group")
        picked[group] = picked.get(group, 0) + 1
    for code, count in picked.items():
        group = groups.get(code)
        if group is None:
            return False
        limit = 1 if group.get("rule") == "PILIH_SATU" else group.get("max_select")
        if group.get("rule") not in ("PILIH_SATU", "TAMBAHAN") or not isinstance(limit, int) or count > limit:
            return False
    return True


def _shown_product(args: RequestHppPreviewArgs, snapshot: Mapping[str, Any]) -> str | None:
    """The product, its options and the changed items are ones the run was shown, and the selection is one
    its recipe sells (the handler checks the catalog again; a recipe changed since leaves a stale draft)."""
    catalog = snapshot.get("kopi_catalog")
    if not isinstance(catalog, Mapping):
        return "no_kopi_catalog"
    product = _shown_codes(catalog, "products").get(args.product_code)
    if product is None:
        return "unknown_product"
    if any(code not in _shown_codes(product, "options") for code in args.option_codes):
        return "unknown_option"
    if not _sellable(product, args.option_codes):
        return "option_selection_invalid"
    items = _shown_codes(catalog, "items")
    return None if all(change.item_code in items for change in args.cost_changes) else "unknown_item"


def _summary_day(args: DraftKopiDailySummaryArgs, snapshot: Mapping[str, Any]) -> str | None:
    """Today's business date or one of the 31 before it, as the run was shown (the handler checks again at
    the unit's cut-off)."""
    catalog = snapshot.get("kopi_catalog")
    if not isinstance(catalog, Mapping):
        return "no_kopi_catalog"
    try:
        today = date.fromisoformat(str(catalog.get("business_date")))
    except ValueError:
        return "no_kopi_catalog"
    return None if kopi_drafts.in_summary_range(args.business_date, today) else "date_out_of_range"


def _marketing_of(snapshot: Any) -> Mapping[str, Any]:
    shown = snapshot.get("marketing") if isinstance(snapshot, Mapping) else None
    return shown if isinstance(shown, Mapping) else {}


def _post_event(ctx: ToolContext, post_id: uuid.UUID, status: str) -> None:
    ctx.audit.append(
        AuditEvent(
            action="marketing.post.created",
            resource_type="social_post",
            resource_id=str(post_id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.AGENT,
            actor_user_id=ctx.run.requested_by,
            business_unit_id=ctx.run.business_unit_id,
            run_id=ctx.run.id,
            metadata={"status": status, "source": "AGENT", "task_id": str(ctx.run.task_id)},
        )
    )


async def _draft_social_post(ctx: ToolContext, args: DraftSocialPostArgs) -> dict[str, Any]:
    _snapshot_checked("draft_social_post", ctx, args)
    campaigns = _shown_by(_marketing_of(ctx.run.input_snapshot), "campaigns", "ref")
    campaign = campaigns.get(args.campaign_ref)
    with _domain_rules():
        post_id = await marketing_drafts.draft_post(
            ctx.session,
            run=ctx.run,
            content=marketing_drafts.PostDraft(
                title=args.title,
                platform=args.platform,
                caption=args.caption,
                hashtags=args.hashtags,
                picture=args.picture,
                product_code=args.product_code,
                campaign_id=None if campaign is None else uuid.UUID(str(campaign["id"])),
            ),
            now=ctx.now,
        )
    _post_event(ctx, post_id, "DRAFT")
    return {"post_id": str(post_id)}


async def _draft_content_ideas(ctx: ToolContext, args: DraftContentIdeasArgs) -> dict[str, Any]:
    _snapshot_checked("draft_content_ideas", ctx, args)
    with _domain_rules():
        post_ids = await marketing_drafts.draft_ideas(
            ctx.session,
            run=ctx.run,
            ideas=[marketing_drafts.IdeaDraft(idea.title, idea.sentence) for idea in args.ideas],
            now=ctx.now,
        )
    for post_id in post_ids:
        _post_event(ctx, post_id, "IDEA")
    return {"post_ids": [str(post_id) for post_id in post_ids]}


def _needs_marketing(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check: a Kopi task whose requester writes its posts (the handler checks the unit, and
    the database who asked)."""
    return None if _marketing_of(snapshot) else "not_marketing_work"


def _figures_of(fields: Mapping[str, str | Sequence[str] | None], shown: Mapping[str, Any]) -> str | None:
    products = _shown_by(shown, "products", "code").values()
    said = figures_in(fields, [str(product.get("name") or "") for product in products])
    return f"figure_in_{said[0]}" if said else None


def _shown_post(args: DraftSocialPostArgs, snapshot: Mapping[str, Any]) -> str | None:
    """No figure, and only what the run was shown. A placeholder in the title or the note stays a brace."""
    shown = _marketing_of(snapshot)
    for name, value in (("title", args.title), ("picture", args.picture)):
        if "{" in value:
            return f"placeholder_in_{name}"
    fields = {
        "title": args.title,
        "caption": args.caption,
        "hashtags": args.hashtags,
        "picture": args.picture,
    }
    if (figure := _figures_of(fields, shown)) is not None:
        return figure
    named = {*price_codes(args.caption), *([] if args.product_code is None else [args.product_code])}
    if named - set(_shown_by(shown, "products", "code")):
        return "unknown_product"
    known = _shown_by(shown, "campaigns", "ref")
    return None if args.campaign_ref is None or args.campaign_ref in known else "unknown_campaign"


def _shown_ideas(args: DraftContentIdeasArgs, snapshot: Mapping[str, Any]) -> str | None:
    texts = [text for idea in args.ideas for text in (idea.title, idea.sentence)]
    if any("{" in text for text in texts):
        return "placeholder_in_ideas"
    return _figures_of({"ideas": texts}, _marketing_of(snapshot))


def _needs_linked_client(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check: a Client Services task the requester may edit clients for, linked to a client
    (the handler checks the link again)."""
    if snapshot.get("client_unit") is not True:
        return "not_a_client_task"
    return None if isinstance(snapshot.get("client"), Mapping) else "no_linked_client"


def _not_a_client_services_task(snapshot: Mapping[str, Any]) -> str | None:
    """In Client Services and KOPI BUKA TUTUP the agent drafts and a person sends (docs/phase-4/DESIGN.md and
    docs/phase-5/DESIGN.md section 10)."""
    unit = snapshot.get("business_unit")
    code = unit.get("code") if isinstance(unit, Mapping) else None
    if code == CLIENT_UNIT_CODE:
        return "client_services_task"
    return "kopi_task" if code == KOPI_UNIT_CODE else None


def _shown_packages(args: DraftClientIntakeArgs, snapshot: Mapping[str, Any]) -> str | None:
    """Every suggested package is one the run was shown (the handler checks the rate card again)."""
    shown = snapshot.get("packages")
    codes = {p.get("code") for p in shown if isinstance(p, Mapping)} if isinstance(shown, list) else set()
    return None if all(package.code in codes for package in args.suggested_packages) else "unknown_package"


def _message_subject(args: DraftClientMessageArgs, snapshot: Mapping[str, Any]) -> str | None:
    """A message about a project's work needs a task linked to a project."""
    if args.kind in client_drafts.PROJECT_MESSAGE_KINDS and not isinstance(snapshot.get("project"), Mapping):
        return "no_linked_project"
    return None


def _needs_stock_unit(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check: the task is stock work (the handler checks the unit again)."""
    return None if snapshot.get("stock_unit") is True else "not_a_stock_task"


def _needs_stock_item(snapshot: Mapping[str, Any]) -> str | None:
    """Planning-time check: the run was shown the task's one item (the handler checks it again)."""
    return None if isinstance(snapshot.get("stock_item"), Mapping) else "no_stock_item"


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
_STOCK_PLATFORMS: dict[str, Any] = {"type": "string", "enum": list(get_args(StockPlatformName))}
_CATEGORY_NAMES: dict[str, Any] = {
    **_STRING_LIST,
    "description": "At most 5 names from this marketplace's list in <stock_item>; empty when it has none.",
}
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
    # Checked at planning time after the precondition, on the validated arguments against the same snapshot
    # (e.g. a suggested package the run was not shown): a reason, or None. The handler checks it again.
    snapshot_rule: Callable[[Any, Mapping[str, Any]], str | None] | None = None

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
        precondition=_not_a_client_services_task,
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
    ToolDefinition(
        name="create_stock_idea_draft",
        version=1,
        description=(
            "Propose an idea for a stock video clip worth making, in the stock unit, for a person to accept "
            "or discard. Only for a stock task. title one line of at most 120 characters; concept at most "
            "2000; shot_notes at most 2000, or null; up to 20 keywords_seed without commas; "
            "target_platforms; priority; rationale (why, at most 1000 characters) from general knowledge: "
            "you have no market data. Nothing is produced or submitted."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.STOCK_EDIT,
        args_model=CreateStockIdeaDraftArgs,
        input_schema=_schema(
            {
                "title": {"type": "string", "description": "Working title, one line (<= 120 chars)."},
                "concept": {"type": "string", "description": "What the clip shows (<= 2000 chars)."},
                "shot_notes": {
                    **_NULLABLE_STRING,
                    "description": "How to shoot or make it (<= 2000 chars), or null.",
                },
                "keywords_seed": {
                    **_STRING_LIST,
                    "description": "Up to 20 seed keywords, no commas (stored in lowercase).",
                },
                "target_platforms": {
                    "type": "array",
                    "items": _STOCK_PLATFORMS,
                    "description": "Marketplaces it is meant for (may be empty).",
                },
                "priority": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                "rationale": {
                    "type": "string",
                    "description": "Why this clip, from general knowledge, no invented data (<= 1000 chars).",
                },
            }
        ),
        handler=_create_stock_idea_draft,
        summarize=lambda a: _clip(f"Usulkan ide stock ({a.priority}): {a.title}"),
        precondition=_needs_stock_unit,
    ),
    ToolDefinition(
        name="draft_stock_metadata",
        version=1,
        description=(
            "Write a metadata DRAFT (title, description, keywords, categories) for the stock item linked to "
            "this task, shown in <stock_item>; the application chooses the item. A person reviews it and "
            "saves it as their own version; it never becomes current on its own. title one line of at most "
            "200 characters, no commas; description at most 200; 1 to 50 keywords of at most 50 characters, "
            "no commas; per marketplace up to 5 categories from its list, or an empty list."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.STOCK_EDIT,
        also_requires=(Permission.STOCK_READ,),  # like the API: it describes the item, so it reads it
        args_model=DraftStockMetadataArgs,
        input_schema=_schema(
            {
                "title": {"type": "string", "description": "Factual title, no commas (<= 200 chars)."},
                "description": {"type": "string", "description": "What the clip shows (<= 200 chars)."},
                "keywords": {
                    **_STRING_LIST,
                    "description": "1 to 50 keywords, most important first, no commas.",
                },
                "categories": _schema({"adobe_stock": _CATEGORY_NAMES, "shutterstock": _CATEGORY_NAMES}),
            }
        ),
        handler=_draft_stock_metadata,
        summarize=lambda a: _clip(f"Susun draf metadata stock ({len(a.keywords)} kata kunci): {a.title}"),
        precondition=_needs_stock_item,
    ),
    ToolDefinition(
        name="draft_client_intake",
        version=1,
        description=(
            "Turn the client's request in the task into an intake DRAFT for the client in <client_context>, "
            "for a person to review; the application chooses the client. objective at most 500 characters; "
            "audience, key_message one line of at most 500, or null; duration_s 5 to 600, or null; formats "
            "the client asked for (may be empty); deadline_text and budget_text the client's own words, one "
            "line of at most 100, or null; up to 10 open_questions of at most 300; up to 5 "
            "suggested_packages, codes from <client_context> only, 1 to 20 videos each. Never an amount: "
            "no Rp, no figures in thousands, no 'juta' or 'ribu'. Nothing is quoted or sent."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.CLIENTS_EDIT,
        args_model=DraftClientIntakeArgs,
        input_schema=_schema(
            {
                "objective": {"type": "string", "description": "What the video must achieve (<= 500 chars)."},
                "audience": {**_NULLABLE_STRING, "description": "Who it is for, one line, or null."},
                "key_message": {**_NULLABLE_STRING, "description": "The main message, one line, or null."},
                "duration_s": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "description": "Length the client asked for, 5 to 600 seconds, or null.",
                },
                "formats": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(get_args(IntakeFormat))},
                    "description": "Formats the client asked for, from the enum.",
                },
                "deadline_text": {
                    **_NULLABLE_STRING,
                    "description": "The client's deadline in words, or null.",
                },
                "budget_text": {
                    **_NULLABLE_STRING,
                    "description": "What the client said about budget, in words without any amount, or null.",
                },
                "open_questions": {**_STRING_LIST, "description": "Up to 10 questions to ask the client."},
                "suggested_packages": {
                    "type": "array",
                    "items": _schema(
                        {
                            "code": {
                                "type": "string",
                                "description": "A package code from <client_context>.",
                            },
                            "video_count": {"type": "integer", "description": "How many videos, 1 to 20."},
                        }
                    ),
                    "description": "Up to 5 packages of the rate card, each once (may be empty).",
                },
            }
        ),
        handler=_draft_client_intake,
        summarize=lambda a: _clip(
            f"Susun draf intake klien ({len(a.suggested_packages)} paket): " + _one_line(a.objective, 200)
        ),
        precondition=_needs_linked_client,
        snapshot_rule=_shown_packages,
    ),
    ToolDefinition(
        name="draft_client_message",
        version=1,
        description=(
            "Write a message DRAFT for the client in <client_context>, which a person copies and sends; the "
            "application chooses the client and fills the placeholders. kind: QUOTE_COVER, CLARIFICATION, "
            "or, for a task with a project, INVOICE_REMINDER, PROJECT_UPDATE, PREVIEW_COVER. text at most "
            "2000 characters. Every amount, document number, due date and bank account is a placeholder: "
            + ", ".join("{{" + name + "}}" for name in client_placeholders.PLACEHOLDERS)
            + ". No other {{...}}, and never an amount written out."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.CLIENTS_EDIT,
        args_model=DraftClientMessageArgs,
        input_schema=_schema(
            {
                "kind": {"type": "string", "enum": list(get_args(client_drafts.MessageKind))},
                "text": {
                    "type": "string",
                    "description": "The message (<= 2000 chars), figures only as placeholders.",
                },
            }
        ),
        handler=_draft_client_message,
        summarize=lambda a: _clip(f"Susun draf pesan klien ({a.kind}): " + _one_line(a.text, 200)),
        precondition=_needs_linked_client,
        snapshot_rule=_message_subject,
    ),
    ToolDefinition(
        name="request_hpp_preview",
        version=1,
        description=(
            "Ask for an HPP and margin what-if for one product of <kopi_context>, which the application "
            "computes from today's costs and prices for a person to read; you never write a figure. "
            "product_code and option_codes from <kopi_context> only (up to 10 options of that product; at "
            "most one of a PILIH_SATU group, at most max_select of a TAMBAHAN group; a group you leave out "
            "takes its default; a STOK product has none); up to 5 cost_changes, each an "
            "item_code from <kopi_context> and a whole percent from -50 to 200, not 0; new_price a whole "
            "rupiah base price from 1 to 10000000, or null to keep today's prices. Nothing is priced, costed "
            "or stored: a person decides."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.KOPI_COSTS_READ,
        args_model=RequestHppPreviewArgs,
        input_schema=_schema(
            {
                "product_code": {"type": "string", "description": "A product code from <kopi_context>."},
                "option_codes": {
                    **_STRING_LIST,
                    "description": "Option codes of that product, each once (may be empty).",
                },
                "cost_changes": {
                    "type": "array",
                    "items": _schema(
                        {
                            "item_code": {
                                "type": "string",
                                "description": "An item code from <kopi_context>.",
                            },
                            "percent": {
                                "type": "integer",
                                "description": "Whole percent, -50 to 200, not 0.",
                            },
                        }
                    ),
                    "description": "Up to 5 items whose average cost changes (may be empty).",
                },
                "new_price": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "description": "A new base price in whole rupiah, or null.",
                },
            }
        ),
        handler=_request_hpp_preview,
        summarize=lambda a: _clip(
            f"Hitung pratinjau HPP {a.product_code}"
            + (f" ({', '.join(a.option_codes)})" if a.option_codes else "")
            + (f", {len(a.cost_changes)} perubahan biaya" if a.cost_changes else "")
            + (", dengan harga baru" if a.new_price is not None else "")
        ),
        precondition=_needs_kopi_catalog,
        snapshot_rule=_shown_product,
    ),
    ToolDefinition(
        name="draft_kopi_daily_summary",
        version=1,
        description=(
            "Write a daily summary DRAFT for KOPI BUKA TUTUP that a person reads; the application fills the "
            "figures from the day's report. business_date YYYY-MM-DD, the business_date of <kopi_context> "
            "or one of the 31 days before it. text at most 1500 characters on at most 30 lines, with every "
            "figure as a placeholder: "
            + ", ".join("{{" + name + "}}" for name in kopi_placeholders.PLACEHOLDERS)
            + ". No other {{...}}, no digit or numeral and no number or percentage in words (dua, puluh, "
            "seratus, separuh, persen, %), not even a count."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.KOPI_REPORTS_READ,
        args_model=DraftKopiDailySummaryArgs,
        input_schema=_schema(
            {
                "business_date": {"type": "string", "format": "date", "description": "The day (YYYY-MM-DD)."},
                "text": {
                    "type": "string",
                    "description": "The summary (<= 1500 chars), figures only as placeholders.",
                },
            }
        ),
        handler=_draft_kopi_daily_summary,
        summarize=lambda a: _clip(
            f"Susun draf ringkasan harian {a.business_date.isoformat()}: " + _one_line(a.text, 200)
        ),
        precondition=_needs_kopi_catalog,
        snapshot_rule=_summary_day,
    ),
    ToolDefinition(
        name="draft_social_post",
        version=1,
        description=(
            "Write one social media post DRAFT for KOPI BUKA TUTUP on its content calendar; a person edits "
            "it, chooses the picture, account and time, and asks for approval. title: a working title, one "
            f"line of at most {POST_TITLE_MAX} characters; caption with its hashtags at most 2200; "
            "up to 10 hashtags, one word each; picture: what to photograph or film, in words, at most "
            f"{marketing_drafts.PICTURE_MAX} characters. product_code and campaign_ref from "
            "<marketing_context> only, or null. No digit or numeral and no number, fraction or percentage in "
            "words, in any language or as a figure of speech (satu, setengah, seribu, belasan, one, persen, "
            "%) anywhere, hashtags too, except inside a product's own name. A price is only "
            "{{harga:CODE}} in the caption, CODE a product code."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.MARKETING_EDIT,
        args_model=DraftSocialPostArgs,
        input_schema=_schema(
            {
                "title": {"type": "string", "description": "Working title, one line, not published."},
                "platform": {"type": "string", "enum": list(get_args(SocialPlatformName))},
                "caption": {"type": "string", "description": "The text of the post, without hashtags."},
                "hashtags": {**_STRING_LIST, "description": "Up to 10, one word each (may be empty)."},
                "picture": {"type": "string", "description": "Suggested photo or video, in words."},
                "product_code": {**_NULLABLE_STRING, "description": "The product it is about, or null."},
                "campaign_ref": {**_NULLABLE_STRING, "description": "Its campaign, or null."},
            }
        ),
        handler=_draft_social_post,
        summarize=lambda a: _clip(f"Susun draf kiriman {a.platform}: {a.title}"),
        precondition=_needs_marketing,
        snapshot_rule=_shown_post,
    ),
    ToolDefinition(
        name="draft_content_ideas",
        version=1,
        description=(
            f"Put {marketing_drafts.IDEAS_MIN} to {marketing_drafts.IDEAS_MAX} ideas for social media posts "
            "of KOPI BUKA TUTUP on its content calendar, for about one week; a person decides which becomes "
            f"a post. title: one line of at most {POST_TITLE_MAX} characters, each different; sentence: what "
            f"the post shows or tells, one line of at most {marketing_drafts.SENTENCE_MAX} characters. No "
            "digit or numeral, no number, fraction or percentage in words (satu, setengah, seribu) and no "
            "price."
        ),
        risk=RiskLevel.LOW,
        permission=Permission.MARKETING_EDIT,
        args_model=DraftContentIdeasArgs,
        input_schema=_schema(
            {
                "ideas": {
                    "type": "array",
                    "items": _schema(
                        {
                            "title": {"type": "string", "description": "The idea in a few words."},
                            "sentence": {"type": "string", "description": "What it shows or tells."},
                        }
                    ),
                    "description": "The ideas, the best first.",
                }
            }
        ),
        handler=_draft_content_ideas,
        summarize=lambda a: _clip(
            f"Usulkan {len(a.ideas)} ide kiriman: " + "; ".join(idea.title for idea in a.ideas)
        ),
        precondition=_needs_marketing,
        snapshot_rule=_shown_ideas,
    ),
)

_BY_NAME = {tool.name: tool for tool in _DEFINITIONS}  # a test adds a tool of its own here (HIGH risk)
TOOLS: Mapping[str, ToolDefinition] = MappingProxyType(_BY_NAME)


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
