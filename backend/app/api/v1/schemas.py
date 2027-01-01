"""Request/response models of the public API (``/api/v1``).

Request models forbid unknown fields (mass-assignment defence) and validate free text; business
rules are validated again in the domain services.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

import email_validator
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer
from pydantic.json_schema import WithJsonSchema
from pydantic_core import PydanticCustomError

from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.creative.storyboard import StoryboardSpec
from app.domains.identity.policy import RoleCode, ScopeType

_USD_SCALE = Decimal("0.00000001")  # the scale of every numeric(20, 8) money column


def _usd_text(value: Decimal) -> str:
    """Money as fixed-point text with 8 decimals: exact, and never exponent notation (``0E-8``)."""
    return format(value.quantize(_USD_SCALE), "f")


# USD amounts leave the API as strings so no client parses money into a binary float.
Usd = Annotated[Decimal, PlainSerializer(_usd_text, return_type=str, when_used="json")]


def _single_line(max_length: int) -> AfterValidator:
    def validate(value: str) -> str:
        try:
            return clean_single_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _multi_line(max_length: int) -> AfterValidator:
    def validate(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            cleaned = clean_multi_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc
        return cleaned or None

    return AfterValidator(validate)


def _required_multi_line(max_length: int) -> AfterValidator:
    def validate(value: str) -> str:
        try:
            cleaned = clean_multi_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc
        if not cleaned:
            raise PydanticCustomError("too_short", "text rejected")
        return cleaned

    return AfterValidator(validate)


def _optional_single_line(max_length: int) -> AfterValidator:
    """A single line that may be left blank: blank is no value."""

    def validate(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return clean_single_line(value, max_length=max_length, min_length=0) or None
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _tag(value: str) -> str:
    """One tag: a single line of at most 40 characters. A blank tag passes as "" and is dropped by the
    library, with repeats that differ only in case."""
    try:
        return clean_single_line(value, max_length=40, min_length=0)
    except TextRejected as exc:
        raise PydanticCustomError(exc.code, "text rejected") from exc


def _email(value: str) -> str:
    try:
        result = email_validator.validate_email(
            value.strip(),
            check_deliverability=False,  # no DNS lookups from request handling
            test_environment=True,  # permits the reserved ".test" domain used by local fixtures
            allow_smtputf8=False,
            allow_quoted_local=False,
            allow_domain_literal=False,
            allow_display_name=False,
        )
    except email_validator.EmailNotValidError as exc:
        raise PydanticCustomError("invalid_email", "invalid e-mail address") from exc
    return result.normalized


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise PydanticCustomError("timezone_required", "timezone required")
    return value


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------- shared
class RoleGrantOut(BaseModel):
    grant_id: uuid.UUID
    role: RoleCode
    role_name: str
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None


class RevokedCount(BaseModel):
    revoked: int


# ---------------------------------------------------------------------- me / units
class MeUser(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    status: str


class MeSession(BaseModel):
    id: uuid.UUID
    created_at: datetime
    auth_time: datetime
    mfa_authenticated: bool
    idle_expires_at: datetime
    expires_at: datetime
    step_up_valid_until: datetime | None


class MeBusinessUnit(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    permissions: list[str]


class MeResponse(BaseModel):
    user: MeUser
    session: MeSession
    csrf_token: str
    roles: list[RoleGrantOut]
    global_permissions: list[str]
    business_units: list[MeBusinessUnit]
    ai_installed: bool = Field(description="False: every request to the AI is refused (AI_NOT_INSTALLED).")


class BusinessUnitOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    currency_code: str


class BusinessUnitList(BaseModel):
    items: list[BusinessUnitOut]


# ---------------------------------------------------------------------- office
class ClientCardsOut(BaseModel):
    """Client Services counts; a card is null for a reader without the permission that acts on it."""

    quotes_pending_approval: int | None = Field(
        description="Quotes waiting for approval (clients.quotes.approve)."
    )
    payments_pending_verification: int | None = Field(
        description="Payments to verify (clients.payments.verify)."
    )
    refunds_pending_approval: int | None = Field(description="Refunds to decide (clients.refunds.approve).")
    withholding_refs_missing: int | None = Field(
        description=(
            "Verified payments with PPh 23 withheld and no bukti potong number (clients.payments.verify)."
        )
    )
    receivables_overdue: int | None = Field(
        description="Issued invoices past their due date that still ask for money (clients.reports.read)."
    )
    milestones_overdue: int | None = Field(
        description="Open milestones of open projects past their date (clients.summary.read)."
    )


class KopiCardsOut(BaseModel):
    """KOPI BUKA TUTUP cards; a card is null for a reader without the permission that reads or acts on it."""

    net_sales_today: str | None = Field(
        description="Net sales of the current business date, whole rupiah (kopi.reports.read)."
    )
    gross_profit_yesterday: str | None = Field(
        description="Yesterday's gross profit, only once yesterday is closed (kopi.reports.read)."
    )
    yesterday_closed: bool | None = Field(description="Whether yesterday is closed (kopi.reports.read).")
    low_stock: int | None = Field(
        description="Active items below their minimum or below zero (kopi.catalog.read)."
    )
    pending_discounts: int | None = Field(
        description="Orders waiting for a discount decision (kopi.discounts.approve)."
    )
    pending_stock_counts: int | None = Field(description="Stock counts to approve (kopi.inventory.approve).")
    pending_refunds: int | None = Field(description="Refunds to decide (kopi.refunds.approve).")


class MarketingCardsOut(BaseModel):
    missed: int = Field(description="Posts that should be online by now and are not.")
    waiting: int = Field(description="Posts waiting for approval.")
    online_this_week: int = Field(description="Posts that went online since Monday, WIB, and still are.")


class UnitOverviewOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    task_counts: dict[str, int]
    open_task_count: int
    client_cards: ClientCardsOut | None = Field(
        default=None, description="Client Services units only, when the reader holds a permission for a card."
    )
    kopi_cards: KopiCardsOut | None = Field(
        default=None, description="KOPI BUKA TUTUP units only, when the reader holds a permission for a card."
    )
    marketing_cards: MarketingCardsOut | None = Field(
        default=None, description="KOPI BUKA TUTUP units only, for who reads marketing (marketing.read)."
    )


class OverviewTotals(BaseModel):
    task_counts: dict[str, int]
    open_task_count: int


class WorkerStatusOut(BaseModel):
    alive: bool
    last_seen_at: datetime | None
    provider: str | None


class RosterEntryOut(BaseModel):
    key: str
    name: str
    enabled: bool
    state: Literal[
        "IDLE", "PLANNING", "WORKING", "WAITING_APPROVAL", "BLOCKED", "FAILED", "PAUSED", "DISABLED"
    ]
    active_runs: int
    waiting_approval_runs: int
    last_run_status: str | None
    last_run_at: datetime | None


class AgentsOverviewOut(BaseModel):
    enabled: bool
    paused_reason: str | None
    phase: int
    worker: WorkerStatusOut
    roster: list[RosterEntryOut]
    pending_approvals: int
    runs_by_status: dict[str, int]


class OfficeOverviewOut(BaseModel):
    generated_at: datetime
    business_units: list[UnitOverviewOut]
    totals: OverviewTotals
    agents: AgentsOverviewOut


class ActivityItemOut(BaseModel):
    seq: int
    run_id: uuid.UUID
    business_unit_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    agent_key: str
    event_type: str
    trust_level: Literal["SYSTEM", "USER", "UNTRUSTED", "VERIFIED_TOOL_RESULT"]
    actor_type: str
    payload: dict[str, Any]
    created_at: datetime


class ActivityPageOut(BaseModel):
    items: list[ActivityItemOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- tasks
TaskStatus = Literal[
    "DRAFT",
    "QUEUED",
    "ASSIGNED",
    "IN_PROGRESS",
    "WAITING_APPROVAL",
    "BLOCKED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
]


class TaskCreate(RequestModel):
    business_unit_id: uuid.UUID
    title: Annotated[str, Field(max_length=1000), _single_line(240)]
    description: Annotated[str | None, Field(default=None, max_length=20_000), _multi_line(10_000)] = None
    task_type: Literal["GENERAL"] = "GENERAL"
    priority: Annotated[int, Field(ge=1, le=5, strict=True)] = 3
    due_at: Annotated[datetime | None, AfterValidator(_aware)] = None


class UserRef(BaseModel):
    id: uuid.UUID
    display_name: str


class TaskUpdate(RequestModel):
    """Only the fields present in the body change; ``description``/``due_at`` may be set to null."""

    expected_version: Annotated[int, Field(ge=1, strict=True)]
    title: Annotated[str, Field(max_length=1000), _single_line(240)] | None = None
    description: Annotated[str | None, Field(max_length=20_000), _multi_line(10_000)] = None
    priority: Annotated[int, Field(ge=1, le=5, strict=True)] | None = None
    due_at: Annotated[datetime | None, AfterValidator(_aware)] = None
    status: TaskStatus | None = None


class TaskOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    task_type: str
    status: str
    priority: int
    requested_by: UserRef
    assigned_agent_key: str | None
    parent_task_id: uuid.UUID | None
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class TaskPageOut(BaseModel):
    items: list[TaskOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- sessions
class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    mfa_authenticated: bool
    ip_address: str | None
    user_agent: str | None
    current: bool


class SessionList(BaseModel):
    items: list[SessionOut]


# ---------------------------------------------------------------------- users & roles
class RoleOut(BaseModel):
    code: RoleCode
    name: str
    description: str
    requires_mfa: bool
    global_only: bool
    privileged: bool
    permissions: list[str]


class RoleList(BaseModel):
    items: list[RoleOut]


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    status: str
    last_login_at: datetime | None
    created_at: datetime
    roles: list[RoleGrantOut]


class UserList(BaseModel):
    items: list[UserOut]


class UserInvite(RequestModel):
    email: Annotated[str, Field(max_length=320), AfterValidator(_email)]
    display_name: Annotated[str, Field(max_length=1000), _single_line(160)]


class RoleGrantCreate(RequestModel):
    role: RoleCode
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None = None


# ---------------------------------------------------------------------- audit
class AuditEntryOut(BaseModel):
    id: uuid.UUID
    seq: int
    occurred_at: datetime
    actor_type: str
    actor_user_id: uuid.UUID | None
    business_unit_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    reason_code: str | None
    request_id: str | None
    metadata: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEntryOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- agents
RunMode = Literal["PLAN_ONLY", "PLAN_AND_EXECUTE"]
RunStatusName = Literal[
    "RECEIVED",
    "PLANNING",
    "POLICY_CHECK",
    "WAITING_APPROVAL",
    "RUNNING",
    "WAITING_EXTERNAL",
    "VERIFYING",
    "COMPLETED",
    "REJECTED",
    "FAILED",
    "CANCELLED",
    "EXPIRED",
]
ApprovalStatusName = Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED", "CANCELLED", "CONSUMED"]
AgentKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,99}$")]


class ToolInfoOut(BaseModel):
    name: str
    version: int
    risk_level: str
    requires_approval: bool
    permission: str
    description: str


class AgentOut(BaseModel):
    key: str
    name: str
    description: str
    version: int
    model_alias: str
    model_id: str
    prompt_version: str
    tools: list[ToolInfoOut]
    max_turns: int
    max_tool_calls: int
    max_runtime_seconds: int
    prohibited_actions: list[str]
    is_enabled: bool
    updated_at: datetime | None


class AgentList(BaseModel):
    items: list[AgentOut]


class ReasonBody(RequestModel):
    reason: Annotated[str, Field(max_length=2000), _single_line(300)] | None = None


class RequiredReasonBody(RequestModel):
    reason: Annotated[str, Field(max_length=2000), _single_line(500)]


class ReopenIn(RequiredReasonBody):
    client_requested: bool | None = Field(
        default=None,
        description="Required when the studio project is linked to a client video: whether the client asked "
        "for the round (counted against the video's revision allowance). Ignored otherwise.",
    )


class AgentControlsOut(BaseModel):
    all_runs_paused: bool
    reason: str | None
    updated_at: datetime
    updated_by_name: str | None


class UnitSpendOut(BaseModel):
    business_unit_id: uuid.UUID
    code: str
    spent_usd: Usd
    model_calls: int


class AgentUsageOut(BaseModel):
    day_start: datetime
    day_end: datetime
    daily_budget_usd: Usd
    run_budget_usd: Usd
    spent_today_usd: Usd
    remaining_today_usd: Usd
    by_business_unit: list[UnitSpendOut]
    videos_daily_budget_usd: Usd = Field(description="Automatic videos are in none of the figures above.")
    videos_spent_today_usd: Usd


class AgentRunCreate(RequestModel):
    task_id: uuid.UUID
    mode: RunMode = "PLAN_AND_EXECUTE"
    agent_key: AgentKey = "orchestrator"


class AgentRunCancel(RequestModel):
    reason: Annotated[str, Field(max_length=2000), _single_line(300)] | None = None


class AgentRunOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    agent_key: str
    agent_version: int
    mode: str
    status: str
    requested_by: UserRef
    model_alias: str
    model_id: str | None
    prompt_version: str
    plan_summary: str | None
    result_summary: str | None
    failure_code: str | None
    model_calls: int
    tool_call_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: Usd
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime
    can_cancel: bool


class AgentRunPageOut(BaseModel):
    items: list[AgentRunOut]
    next_cursor: str | None


class DraftRatingOut(BaseModel):
    """Whether people used a draft of the agent: the last word on it."""

    verdict: Literal["USED", "NOT_USED"]
    reason: str | None
    note: str | None = Field(description="A person's own words; render as text.")
    source: Literal["BUTTON", "ACTION"] = Field(
        description="ACTION: from what a person did with the draft, such as accepting the idea."
    )
    decided_by: UserRef
    decided_at: datetime
    version: int


class StepOut(BaseModel):
    id: uuid.UUID
    step_index: int
    tool_name: str
    tool_version: int
    risk_level: str
    requires_approval: bool
    input: dict[str, Any]
    input_hash: str
    policy_decision: str
    policy_reason: str | None
    status: str
    output: dict[str, Any] | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    feedback: DraftRatingOut | None = Field(description="Null: not rated yet, or not a draft.")
    can_rate: bool = Field(description="A draft the caller may rate (they may request this kind of draft).")


class RunEventOut(BaseModel):
    seq: int
    event_type: str
    trust_level: str
    actor_type: str
    actor_user_id: uuid.UUID | None
    payload: dict[str, Any]
    created_at: datetime


class ModelUsageOut(BaseModel):
    id: uuid.UUID
    status: str
    model_id: str | None
    reserved_usd: Usd
    cost_usd: Usd | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    stop_reason: str | None
    outcome: str | None
    created_at: datetime
    settled_at: datetime | None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    tool_name: str
    risk_level: str
    status: str
    summary: str
    payload: dict[str, Any]
    payload_hash: str
    requested_by: UserRef
    requested_at: datetime
    expires_at: datetime
    decided_by: UserRef | None
    decided_at: datetime | None
    decision_reason: str | None
    can_decide: bool
    requires_step_up: bool
    self_approval: bool


class ApprovalPageOut(BaseModel):
    items: list[ApprovalOut]
    next_cursor: str | None


class ApprovalApprove(RequestModel):
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    reason: Annotated[str, Field(max_length=2000), _single_line(500)] | None = None


class RunDocumentOut(BaseModel):
    document_id: uuid.UUID
    version_id: uuid.UUID
    version: int
    title: str
    heading: str = Field(description="Of the part that was shown; empty before the first heading.")


class AgentRunDetailOut(BaseModel):
    run: AgentRunOut
    steps: list[StepOut]
    approvals: list[ApprovalOut]
    events: list[RunEventOut]
    usage: list[ModelUsageOut]
    documents: list[RunDocumentOut] = Field(
        description="Parts of the Knowledge Base the model was shown, as they were then."
    )


class NotificationOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    title: str
    body: str | None
    link_path: str
    run_id: uuid.UUID | None
    approval_id: uuid.UUID | None
    created_at: datetime
    read_at: datetime | None


class NotificationPageOut(BaseModel):
    items: list[NotificationOut]
    next_cursor: str | None
    unread_count: int


class NotificationSummaryOut(BaseModel):
    unread_count: int
    pending_approvals: int


class MarkedCount(BaseModel):
    marked: int


# ---------------------------------------------------------------------- assets
MediaKindName = Literal["VIDEO", "IMAGE", "AUDIO"]
UploadSourceName = Literal["OWN", "CLIENT_PROVIDED", "LICENSED", "AI_GENERATED"]
AssetKindName = Literal["VIDEO", "IMAGE", "AUDIO", "RENDER_OUTPUT"]
AssetStatusName = Literal["PROCESSING", "READY", "QUARANTINED", "REJECTED"]
PreviewVariantName = Literal["thumbnail", "preview"]


class UploadIntentCreate(RequestModel):
    """What the browser is about to upload. The file name, MIME type, size and SHA-256 are checked in the
    domain (``media.declarations``), which reports every problem as a field error."""

    business_unit_id: uuid.UUID
    kind: MediaKindName
    filename: Annotated[str, Field(min_length=1, max_length=1024)]
    mime_type: Annotated[str, Field(min_length=1, max_length=100)]
    size_bytes: Annotated[int, Field(strict=True)]
    sha256: Annotated[str, Field(min_length=1, max_length=128)]
    title: Annotated[str, Field(max_length=1000), _single_line(200)]
    source: UploadSourceName
    license_note: Annotated[str | None, Field(default=None, max_length=4000), _multi_line(1000)] = None
    project_id: uuid.UUID | None = None


class UploadIntentOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    status: str
    filename: str
    mime_type: str
    size_bytes: int
    upload_url: str  # signed for one PUT of exactly size_bytes with the Content-Type in headers
    method: Literal["PUT"]
    headers: dict[str, str]
    upload_url_expires_at: datetime
    expires_at: datetime  # complete the upload before this time
    created_at: datetime


class AssetVersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    scan_status: str
    reason_code: str | None
    mime_type: str
    size_bytes: int
    created_at: datetime
    processed_at: datetime | None
    duration_seconds: float | None = Field(
        description="Length of a clean video or audio file in seconds; null for images and before the scan."
    )
    display_width: int | None = Field(description="Width as displayed (after rotation); null for audio.")
    display_height: int | None = Field(description="Height as displayed (after rotation); null for audio.")
    has_audio: bool | None = Field(description="Whether the clean file has an audio track.")
    warnings: list[Literal["HDR_SOURCE", "DATA_STREAMS_IGNORED"]] = Field(
        description="Accepted with a warning: HDR_SOURCE (HDR colours are converted on a best-effort basis), "
        "DATA_STREAMS_IGNORED (data tracks such as timecode or GPS are dropped from the derivatives)."
    )


class SignedUrlOut(BaseModel):
    """A signed GET URL for one file: anyone holding it can fetch the file until ``expires_at`` (5 minutes).
    Use it at once; do not store, log or share it."""

    url: str
    expires_at: datetime
    expires_in_seconds: int = Field(
        description="The URL's lifetime from when it was signed. A client counts it from when it asked for "
        "the URL, by its own clock, so a clock that differs from the server's does not cut the URL short or "
        "outlive it."
    )


class AssetOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    title: str
    description: str | None
    tags: list[str]
    status: str
    source: str
    license_note: str | None
    rights_status: str
    rights_decided_by: UserRef | None
    rights_decided_at: datetime | None
    rights_note: str | None  # the approver's note on the decision
    bound_project_id: uuid.UUID | None
    original_filename: str | None
    created_by: UserRef | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int
    latest_version: AssetVersionOut | None
    thumbnail: SignedUrlOut | None = None  # signed when the asset has a clean version with a thumbnail


class AssetPageOut(BaseModel):
    items: list[AssetOut]
    next_cursor: str | None


class AssetUpdate(RequestModel):
    """Only the fields present in the body change; ``description`` and ``license_note`` may be set to null.
    The source of an upload cannot change. Changing the license note of an asset whose rights were confirmed
    puts them back to UNCONFIRMED; revoked rights stay revoked."""

    expected_version: Annotated[int, Field(ge=1, strict=True)]
    # Title and tags may be left out but not set to null (400 null_not_allowed): their schemas show no null.
    # The type stays optional for validation: a union with a schema-less None would change the error paths.
    title: Annotated[
        Annotated[str, Field(max_length=1000), _single_line(200)] | None,
        WithJsonSchema({"type": "string", "maxLength": 1000}),
    ] = None
    description: Annotated[str | None, Field(max_length=8000), _multi_line(2000)] = None
    tags: Annotated[
        Annotated[
            list[Annotated[str, Field(max_length=400), AfterValidator(_tag)]],
            Field(max_length=50),  # at most 10 remain once blanks and repeats are dropped
        ]
        | None,
        WithJsonSchema({"type": "array", "items": {"type": "string", "maxLength": 400}, "maxItems": 50}),
    ] = None
    license_note: Annotated[str | None, Field(max_length=4000), _multi_line(1000)] = None


class AssetArchive(RequestModel):
    reason: Annotated[str, Field(max_length=2000), _single_line(300)]


class RightsDecisionIn(RequestModel):
    """Confirm or revoke the right to use an upload, for the version (license note) the approver has read."""

    decision: Literal["CONFIRM", "REVOKE"]
    note: Annotated[str, Field(max_length=4000), _required_multi_line(500)]
    expected_version: Annotated[int, Field(ge=1, strict=True)]


class OriginalUrlIn(RequestModel):
    purpose: Literal["PLAY", "DOWNLOAD"]  # PLAY opens inline in the browser; DOWNLOAD saves the file


# ---------------------------------------------------------------------- creative studio
ProjectStatusName = Literal[
    "DRAFT", "BRIEF_APPROVED", "PLANNED", "GENERATING", "EDITING", "QA", "REVIEW", "APPROVED", "DELIVERED"
]
RenderProfileName = Literal["landscape_1080p", "vertical_1080p", "square_1080"]


class CreativeProjectCreate(RequestModel):
    business_unit_id: uuid.UUID
    title: Annotated[str, Field(max_length=1000), _single_line(200)]
    description: Annotated[str | None, Field(default=None, max_length=16_000), _multi_line(4000)] = None
    task_id: uuid.UUID | None = Field(
        default=None, description="A task of the same unit with no project yet."
    )


class CreativeProjectUpdate(RequestModel):
    """Only the fields present in the body change; ``description`` may be set to null. The title is not part
    of the approved work: it can change whatever the status."""

    expected_version: Annotated[int, Field(ge=1, strict=True)]
    # The title may be left out but not set to null (400 null_not_allowed); see AssetUpdate.title.
    title: Annotated[
        Annotated[str, Field(max_length=1000), _single_line(200)] | None,
        WithJsonSchema({"type": "string", "maxLength": 1000}),
    ] = None
    description: Annotated[str | None, Field(max_length=16_000), _multi_line(4000)] = None


class CreativeProjectOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    status: str
    task_id: uuid.UUID | None
    revision_round: int
    approved_brief_id: uuid.UUID | None
    approved_version_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    version: int


class CreativeProjectPageOut(BaseModel):
    items: list[CreativeProjectOut]
    next_cursor: str | None


class AssetSelectionIn(RequestModel):
    asset_id: uuid.UUID


class SelectedAssetOut(BaseModel):
    asset: AssetOut
    added_by: UserRef
    added_at: datetime


class SelectedAssetListOut(BaseModel):
    items: list[SelectedAssetOut]  # at most 50, in the order they were selected


class BriefIn(RequestModel):
    """A new version of the project's brief. Every text field is plain text, shown as text."""

    objective: Annotated[str, Field(max_length=4000), _required_multi_line(1000)]
    audience: Annotated[str, Field(max_length=1000), _single_line(200)]
    key_messages: Annotated[
        list[Annotated[str, Field(max_length=1000), _single_line(200)]], Field(min_length=1, max_length=5)
    ]
    target_duration_seconds: Annotated[int, Field(ge=5, le=180, strict=True)]
    profile: RenderProfileName
    style_notes: Annotated[str | None, Field(default=None, max_length=4000), _multi_line(1000)] = None


class BriefOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    version_number: int
    objective: str
    audience: str
    key_messages: list[str]
    target_duration_seconds: int
    profile: str
    style_notes: str | None
    status: str  # DRAFT or APPROVED; the project's approved_brief_id names the current one
    created_by: UserRef
    created_by_run_id: uuid.UUID | None  # set when an agent run drafted the version
    created_at: datetime
    approved_by: UserRef | None
    approved_at: datetime | None


class BriefPageOut(BaseModel):
    items: list[BriefOut]
    next_cursor: str | None


class BriefApprovalOut(BaseModel):
    brief: BriefOut
    project: CreativeProjectOut


class StoryboardOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    version_number: int
    # As checked and stored: seconds and volumes in hundredths. Null when the stored version no longer reads
    # under the current rules (it was valid when written): it is listed, but not opened or rendered.
    spec: StoryboardSpec | None
    spec_hash: str  # SHA-256 of the canonical JSON of ``spec``
    profile: str
    total_duration_seconds: float  # the scenes minus the crossfade overlaps
    created_by: UserRef
    created_by_run_id: uuid.UUID | None  # set when an agent run drafted the version
    created_at: datetime


class StoryboardPageOut(BaseModel):
    items: list[StoryboardOut]
    next_cursor: str | None


class StoryboardCreatedOut(BaseModel):
    storyboard: StoryboardOut
    project: CreativeProjectOut  # the first storyboard moves the project to PLANNED


class RenderRequestIn(RequestModel):
    """Render one storyboard version of the project. The render's profile is the storyboard's."""

    storyboard_id: uuid.UUID


class QaFormatOut(BaseModel):
    container: str
    video_streams: int
    audio_streams: int
    other_streams: int
    video_codec: str | None
    video_profile: str | None
    pixel_format: str | None
    width: int | None
    height: int | None
    square_pixels: bool
    frame_rate: str | None = Field(description="Average frame rate as a fraction, e.g. 30/1.")
    nominal_frame_rate: str | None
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None


class QaAnalysisOut(BaseModel):
    black_ms: int = Field(description="Black pictures, in intervals of at least half a second.")
    frozen_ms: int = Field(description="Frozen pictures, in intervals of at least half a second.")
    loudness_lufs: float = Field(description="Integrated loudness (EBU R128); silence measures -70.")


class QaReportOut(BaseModel):
    """What automatic QA measured on the output (docs/phase-2/DESIGN.md section 8). Each stage runs only if
    the one before passed, so later fields may be missing. ``failures`` and ``warnings`` are codes such as
    ``QA_TOO_MUCH_BLACK``; a warning never fails a render."""

    format: QaFormatOut | None = None
    boxes: list[str] = Field(default_factory=list, description="Top-level MP4 boxes, in file order.")
    duration_ms: int | None = Field(default=None, description="Decoded duration of the output.")
    expected_duration_ms: int
    still_ms: int = Field(description="How long the timeline shows still images (not judged as frozen).")
    analysis: QaAnalysisOut | None = None
    failures: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


RenderStatusName = Literal["QUEUED", "RENDERING", "QA", "SUCCEEDED", "QA_FAILED", "FAILED"]


class RenderJobOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    storyboard_id: uuid.UUID
    storyboard_version: int
    profile: str
    status: RenderStatusName
    failure_code: str | None = Field(
        description="Why a render failed: the first QA failure for QA_FAILED, otherwise e.g. "
        "ASSET_UNAVAILABLE, RENDER_FAILED, RENDER_TIMEOUT or RENDER_UNAVAILABLE."
    )
    qa_report: QaReportOut | None
    output_version_id: uuid.UUID | None  # the version a SUCCEEDED render made
    output_version_number: int | None
    requested_by: UserRef
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime


class RenderPageOut(BaseModel):
    items: list[RenderJobOut]
    next_cursor: str | None


class RenderRequestedOut(BaseModel):
    render: RenderJobOut
    project: CreativeProjectOut  # PLANNED and REVIEW go to EDITING


class VersionOut(BaseModel):
    """A version of the project's output: the video one successful render made. Never changed or deleted."""

    id: uuid.UUID
    project_id: uuid.UUID
    asset_id: uuid.UUID  # the project's output asset
    version_number: int
    render_id: uuid.UUID
    storyboard_id: uuid.UUID
    storyboard_version: int
    profile: str
    size_bytes: int
    duration_seconds: float | None
    display_width: int | None
    display_height: int | None
    has_audio: bool | None
    approved: bool = Field(description="This is the project's approved version.")
    latest: bool = Field(description="This is the newest version, the one a review decides on.")
    requested_by: UserRef = Field(description="Who requested the render that made this version.")
    created_at: datetime
    thumbnail: SignedUrlOut | None = None


class VersionInputOut(BaseModel):
    """An asset version the render used. ``rights_status`` is the asset's now: delivery needs CONFIRMED for
    every input. ``source`` and ``license_note`` are as they were when the version was rendered."""

    asset_id: uuid.UUID
    asset_title: str
    version_id: uuid.UUID
    version_number: int
    kind: MediaKindName
    source: UploadSourceName
    license_note: str | None
    rights_status: Literal["UNCONFIRMED", "CONFIRMED", "REVOKED"]
    archived: bool = Field(description="The asset is archived now; it stays an input of this version.")


class VersionDetailOut(VersionOut):
    qa_report: QaReportOut | None
    tool_versions: dict[str, str] = Field(description="The tools that made the video, e.g. ffmpeg.")
    scanner_engine: str | None
    scanner_signatures: str | None
    scanner_signature_date: datetime | None
    inputs: list[VersionInputOut] = Field(description="In the order the storyboard first uses them.")
    active_links_to_supersede: int = Field(
        description="Active delivery links to other versions of the project: approving this version revokes "
        "them."
    )


class VersionPageOut(BaseModel):
    items: list[VersionOut]
    next_cursor: str | None


class VersionMediaUrlIn(RequestModel):
    purpose: Literal["PLAY", "DOWNLOAD"]  # PLAY opens inline in the browser; DOWNLOAD saves the file


# ---------------------------------------------------------------------- review
class CommentIn(RequestModel):
    """A comment on a version, at a moment of it or, without ``at_seconds``, on the whole of it. The moment is
    kept in hundredths of a second, rounded down, and may not be later than the version's end."""

    body: Annotated[str, Field(max_length=8000), _required_multi_line(2000)]
    at_seconds: Annotated[float, Field(ge=0, le=600, allow_inf_nan=False)] | None = None


class CommentOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    at_seconds: float | None = Field(
        description="The moment of the version the comment is about, in seconds; null: the whole version."
    )
    body: str
    author: UserRef
    created_at: datetime


class CommentPageOut(BaseModel):
    items: list[CommentOut]
    next_cursor: str | None


DecisionName = Literal["APPROVE", "REQUEST_CHANGES"]


class DecisionIn(RequestModel):
    """Decide on the latest version of a project in review. APPROVE needs a fresh MFA step-up (401
    ``STEP_UP_REQUIRED`` otherwise) and revokes the project's active delivery links to other versions;
    REQUEST_CHANGES sends the project back to editing for the next revision round."""

    decision: DecisionName
    note: Annotated[str, Field(max_length=4000), _multi_line(1000)] | None = None
    client_requested: bool | None = Field(
        default=None,
        description="REQUEST_CHANGES of a studio project linked to a client video: whether the client asked "
        "for the round (required there; client rounds count against the video's revision allowance, 409 "
        "REVISION_ALLOWANCE_EXCEEDED beyond it). Ignored otherwise.",
    )


class DecisionOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    decision: DecisionName
    note: str | None
    revision_round: int = Field(description="The revision round the version was made in.")
    decided_by: UserRef
    created_at: datetime


class DecisionPageOut(BaseModel):
    items: list[DecisionOut]
    next_cursor: str | None


class DecisionResultOut(BaseModel):
    decision: DecisionOut
    project: CreativeProjectOut  # APPROVED, or EDITING in the next revision round
    superseded_links: int = Field(description="Active delivery links to other versions the approval revoked.")


class ReopeningOut(BaseModel):
    """An approved or delivered project reopened for another revision round, and why."""

    id: uuid.UUID
    project_id: uuid.UUID
    from_status: Literal["APPROVED", "DELIVERED"]
    approved_version_id: uuid.UUID = Field(description="The version approved when the project was reopened.")
    approved_version_number: int
    revision_round: int = Field(description="The revision round the reopening started.")
    reason: str
    reopened_by: UserRef
    created_at: datetime


class ReopeningPageOut(BaseModel):
    items: list[ReopeningOut]
    next_cursor: str | None


class ReopenedOut(BaseModel):
    project: CreativeProjectOut  # EDITING, still naming the version approved before
    reopening: ReopeningOut


# ---------------------------------------------------------------------- delivery (Task 15)
DeliveryLinkStateName = Literal["ACTIVE", "EXPIRED", "USED_UP", "LOCKED", "REVOKED"]
DeliveryLinkBlockName = Literal[
    "VERSION_NOT_APPROVED", "FILE_NOT_READY", "RIGHTS_NOT_CONFIRMED", "PAYMENT_REQUIRED", "PROJECT_CANCELLED"
]
RevokeReasonName = Literal["MANUAL", "SUPERSEDED", "PROJECT_CANCELLED"]


class DeliveryIn(RequestModel):
    """A link that delivers the project's approved version to a client. It needs ``deliveries.manage``, a
    fresh MFA step-up (401 ``STEP_UP_REQUIRED``), an approved or delivered project (409
    ``PROJECT_NOT_APPROVED``), confirmed rights for every input of the version (409 ``RIGHTS_NOT_CONFIRMED``)
    and fewer than 10 active links (409 ``DELIVERY_LINK_LIMIT``). The first link moves the project to
    ``DELIVERED``."""

    expires_in_hours: Annotated[int, Field(ge=1, le=720, strict=True)] = 72
    max_downloads: Annotated[int, Field(ge=1, le=20, strict=True)] = 5
    label: Annotated[str | None, Field(max_length=1000), _optional_single_line(80)] = Field(
        default=None, description="Who the link is for, for the team's eyes only; blank is no label."
    )


class DeliveryLinkOut(BaseModel):
    """A delivery link, never with its secret: that is shown once, in the URL returned when the link is
    made."""

    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    label: str | None
    state: DeliveryLinkStateName = Field(
        description="The first that applies: REVOKED, LOCKED (too many wrong secrets), USED_UP, EXPIRED, "
        "else ACTIVE."
    )
    blocked_reason: DeliveryLinkBlockName | None = Field(
        description="For an ACTIVE link, what refuses every redeem now beyond the link, the first that "
        "applies: the project no longer approves its version, the version has no clean file, or an input's "
        "rights are not confirmed. Null when nothing does, and for a link that is not active."
    )
    expires_at: datetime
    max_downloads: int
    download_count: int
    failed_attempts: int
    locked_at: datetime | None
    revoked_at: datetime | None
    revoke_reason: RevokeReasonName | None
    revoked_by: UserRef | None
    last_redeemed_at: datetime | None
    created_by: UserRef
    created_at: datetime


class DeliveryLinkPageOut(BaseModel):
    items: list[DeliveryLinkOut]
    next_cursor: str | None


class DeliveryCreatedOut(BaseModel):
    link: DeliveryLinkOut
    url: str = Field(
        description="The link to give the client, shown this once. Its secret is in the fragment (after "
        "'#'), which browsers do not send to servers. Share it over a channel you trust: it cannot be shown "
        "again."
    )
    project: CreativeProjectOut  # DELIVERED


class RedeemIn(RequestModel):
    """The secret from the fragment of a delivery link's URL (everything after '#')."""

    secret: Annotated[str, Field(min_length=1, max_length=128, strict=True)]


class RedeemOut(BaseModel):
    """A signed URL that saves the delivered file, for one download: use it at once (5 minutes). Every redeem
    takes one of the link's downloads."""

    url: str
    filename: str = Field(description="The name the file is saved as.")
    expires_at: datetime
    expires_in_seconds: int = Field(description="The URL's lifetime from when it was signed.")


# ---------------------------------------------------------------------- health
class HealthOut(BaseModel):
    status: Literal["ok"]


class ReadinessOut(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, bool]
