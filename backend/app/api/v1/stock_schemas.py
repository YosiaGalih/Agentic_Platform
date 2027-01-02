"""Request/response models of the Stock Video Business API (``/api/v1/stock``, docs/phase-3/DESIGN.md
section 11).

Request models forbid unknown fields and bound the raw size of every value; the text rules (NFC, no invisible
or bidi characters, no CSV formula prefix, the section 5.3 limits) are applied by the stock services, which
answer 400 ``VALIDATION_FAILED`` with one field error per refused field.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.api.v1.schemas import RequestModel, SignedUrlOut, UserRef

PlatformKeyName = Literal["adobe_stock", "shutterstock"]
PriorityName = Literal["LOW", "MEDIUM", "HIGH"]
IdeaStatusName = Literal["PROPOSED", "ACCEPTED", "IN_PRODUCTION", "DONE", "DISCARDED"]

_Line = Annotated[str, Field(max_length=1000)]
_Text = Annotated[str, Field(max_length=16_000)]
_Seeds = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=100)]
_Platforms = Annotated[list[PlatformKeyName], Field(max_length=10)]


# ---------------------------------------------------------------------- ideas
class StockIdeaCreate(RequestModel):
    business_unit_id: uuid.UUID
    title: _Line = Field(description="1-120 characters, one line.")
    concept: _Text = Field(description="1-2000 characters.")
    shot_notes: _Text | None = Field(default=None, description="At most 2000 characters.")
    keywords_seed: _Seeds = Field(
        default_factory=list, description="At most 20 keywords: lowercase, unique, no commas."
    )
    target_platforms: _Platforms = Field(default_factory=list)
    priority: PriorityName = "MEDIUM"
    task_id: uuid.UUID | None = Field(default=None, description="A task of the same unit.")


class StockIdeaUpdate(RequestModel):
    """Only the fields present in the body change; ``shot_notes`` and ``task_id`` may be set to null, the
    others may be left out but not set to null (400 ``null_not_allowed``)."""

    expected_version: Annotated[int, Field(ge=1, strict=True)]
    title: _Line | None = None
    concept: _Text | None = None
    shot_notes: _Text | None = None
    keywords_seed: _Seeds | None = None
    target_platforms: _Platforms | None = None
    priority: PriorityName | None = None
    task_id: uuid.UUID | None = None


class StockIdeaMove(RequestModel):
    expected_version: Annotated[int, Field(ge=1, strict=True)]


class StockIdeaOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    concept: str
    shot_notes: str | None
    keywords_seed: list[str]
    target_platforms: list[str]
    priority: str
    status: str
    source: str = Field(description="HUMAN, or AGENT for a proposal an agent drafted from general knowledge.")
    rationale: str | None
    task_id: uuid.UUID | None
    created_by: UserRef | None
    created_by_run_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


class StockIdeaPageOut(BaseModel):
    items: list[StockIdeaOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- items
ItemStatusName = Literal["ACTIVE", "ARCHIVED"]
_Bool = Annotated[bool, Field(strict=True)]
_Version = Annotated[int, Field(ge=1, strict=True)]


class StockItemCreate(RequestModel):
    asset_version_id: uuid.UUID = Field(
        description="A clean video version of a STOCK_VIDEO unit: an upload's current version, or an "
        "approved render's."
    )
    idea_id: uuid.UUID | None = Field(
        default=None, description="An ACCEPTED or IN_PRODUCTION idea of the unit."
    )
    task_id: uuid.UUID | None = Field(default=None, description="A task of the same unit.")


class StockItemFactsUpdate(RequestModel):
    """Every content fact at once: the attestation replaces the previous one."""

    expected_version: _Version
    has_identifiable_people: _Bool
    has_identifiable_property: _Bool = Field(
        description="Logos and brands count, KOPI BUKA TUTUP's included."
    )
    release_names: Annotated[list[Annotated[str, Field(max_length=500)]], Field(max_length=50)] = Field(
        default_factory=list,
        description="At most 10 names (1-100 characters, no commas) of releases uploaded to the "
        "marketplaces.",
    )
    content_note: _Text | None = Field(
        default=None, description="What the clip shows, at most 1000 characters."
    )
    ai_generated: _Bool = Field(description="Stays true when the system derived it from the material.")
    ai_tool: _Line | None = Field(
        default=None, description="Required for an AI clip (1-60 characters), absent otherwise."
    )


class StockItemArchive(RequestModel):
    expected_version: _Version


class StockItemTaskLink(RequestModel):
    """The task an agent run may draft this item's metadata for; ``null`` unlinks it."""

    expected_version: _Version
    task_id: uuid.UUID | None = Field(description="A task of the item's unit, or null.")


class StockTechnicalFactsOut(BaseModel):
    duration_seconds: float | None
    width: int | None = Field(description="Display width, after rotation.")
    height: int | None
    fps: float | None
    video_codec: str | None
    has_audio: bool | None
    hdr: bool | None
    size_bytes: int
    extension: str


class StockContentFactsOut(BaseModel):
    """NULL until a person attests them; until then the checklist fails."""

    has_identifiable_people: bool | None
    has_identifiable_property: bool | None
    release_names: list[str]
    content_note: str | None
    ai_generated: bool
    ai_generated_derived: bool
    ai_tool: str | None
    updated_by: UserRef | None
    updated_at: datetime | None


class StockItemOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID
    asset_title: str
    asset_version_number: int
    origin: str = Field(description="UPLOAD, RENDER or GENERATED (a final video of Video Otomatis).")
    project_id: uuid.UUID | None
    idea_id: uuid.UUID | None
    task_id: uuid.UUID | None
    status: str
    technical: StockTechnicalFactsOut
    content: StockContentFactsOut
    current_metadata_version_id: uuid.UUID | None = Field(description="Always a person's version.")
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    archived_by: UserRef | None
    archived_at: datetime | None
    version: int


class StockTimelineEntryOut(BaseModel):
    at: datetime
    event: str
    by: UserRef | None = Field(description="The person; null for an agent run.")
    ref_id: uuid.UUID | None
    params: dict[str, str | int | bool | None]


class StockItemRoyaltyOut(BaseModel):
    currency: str
    gross: str | None = Field(description="Decimal string with 4 places; null when no line carries it.")
    withholding: str | None
    net: str | None
    units: int
    lines: int


class StockItemDetailOut(StockItemOut):
    rights_blocks: list[str] = Field(
        description="What the rights gate refuses now (section 5.5), in a fixed order; empty when it passes."
    )
    timeline: list[StockTimelineEntryOut]
    royalties: list[StockItemRoyaltyOut] | None = Field(
        description="Posted royalties per currency, all months; null without stock.royalties.read."
    )


class StockItemPageOut(BaseModel):
    items: list[StockItemOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- metadata and checklist
_Category = Annotated[str, Field(max_length=500)]
_Categories = dict[str, _Category | Annotated[list[_Category], Field(max_length=20)]]


class StockMetadataCreate(RequestModel):
    title: _Line = Field(description="1-200 characters, one line, no commas.")
    description: _Line = Field(description="1-200 characters, one line.")
    keywords: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=200)] = Field(
        description="1-50 keywords of 1-50 characters: stored lowercase and unique, no commas."
    )
    categories: Annotated[_Categories, Field(max_length=10)] = Field(
        default_factory=dict,
        description="Per marketplace key, a category or a list of at most 5 (1-100 characters, no commas); "
        "checked against the marketplace's list by the checklist.",
    )


class StockMetadataVersionOut(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    title: str
    description: str
    keywords: list[str]
    categories: dict[str, str | list[str]]
    content_hash: str
    author: str = Field(description="PERSON, or AGENT for a draft an agent run wrote (never current).")
    created_by: UserRef | None
    created_by_run_id: uuid.UUID | None
    adopted_from_id: uuid.UUID | None
    created_at: datetime
    current: bool


class StockMetadataVersionPageOut(BaseModel):
    items: list[StockMetadataVersionOut]
    next_cursor: str | None


class StockChecklistItemOut(BaseModel):
    code: str
    kind: str = Field(description="AUTO, ATTEST or INFO.")
    result: str = Field(description="PASS, FAIL, ATTEST_REQUIRED or INFO.")
    message_id: str
    message: str = Field(description="Fixed Indonesian text for message_id, filled only with params.")
    params: dict[str, bool | int | str]


class StockChecklistOut(BaseModel):
    platform_key: str
    rule_set_version: str
    verified_at: date
    rules_stale: bool = Field(description="Rules checked more than 180 days ago: verify them again.")
    metadata_version_id: uuid.UUID | None = Field(description="The current version it read; null if none.")
    passed: bool = Field(description="Metadata present and no FAIL; attestations are asked at the request.")
    attestations_required: list[str]
    disclaimer: str
    items: list[StockChecklistItemOut]


# ---------------------------------------------------------------------- marketplaces
class StockPlatformSet(RequestModel):
    business_unit_id: uuid.UUID
    enabled: _Bool


class StockPlatformOut(BaseModel):
    platform_key: str
    enabled: bool
    enableable: bool = Field(
        description="False while the marketplace's official category list is unverified."
    )
    rule_set_version: str
    verified_at: date = Field(description="When the rule values were checked against the official pages.")
    stale: bool = Field(description="Checked more than 180 days ago: verify the rules again.")
    updated_by: UserRef | None
    updated_at: datetime | None


class StockPlatformListOut(BaseModel):
    items: list[StockPlatformOut]


# ---------------------------------------------------------------------- submissions
SubmissionStatusName = Literal[
    "READY_FOR_APPROVAL",
    "APPROVED_TO_SUBMIT",
    "DECLINED",
    "WITHDRAWN",
    "SUBMITTED",
    "UNDER_REVIEW",
    "ACCEPTED",
    "REJECTED",
    "REMOVED",
]
RejectionCodeName = Literal[
    "TECHNICAL_QUALITY",
    "METADATA",
    "SIMILAR_CONTENT",
    "RELEASE_MISSING",
    "IP_TRADEMARK",
    "AI_POLICY",
    "OTHER",
]
_Note = Annotated[str, Field(max_length=4000)]


class StockSubmissionCreate(RequestModel):
    """What the requester reviewed: the item's current metadata version, the marketplace's current rules and
    each ATTEST check, checked."""

    item_id: uuid.UUID
    platform_key: PlatformKeyName
    metadata_version_id: uuid.UUID = Field(description="The current metadata version the requester reviewed.")
    rule_set_version: Annotated[str, Field(max_length=100)] = Field(
        description="The rule set version of the checklist the requester reviewed."
    )
    attestations: Annotated[dict[Annotated[str, Field(max_length=50)], _Bool], Field(max_length=20)] = Field(
        default_factory=dict, description="Every ATTEST code of the checklist, true."
    )


class StockSubmissionApprove(RequestModel):
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] = Field(
        description="The payload hash the approver's screen showed."
    )


class StockSubmissionDecline(RequestModel):
    reason: _Note = Field(description="1-500 characters, kept as written.")


class StockSubmissionWithdraw(RequestModel):
    reason: _Note | None = Field(default=None, description="At most 500 characters.")


class StockSubmissionMarkSubmitted(RequestModel):
    submitted_at: AwareDatetime | None = Field(
        default=None, description="When the clip was uploaded: between the approval and now; default now."
    )


class StockSubmissionMarkUnderReview(RequestModel):
    pass


class StockSubmissionMarkAccepted(RequestModel):
    external_asset_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")] = Field(
        description="The marketplace's id of the clip; unique per unit and marketplace."
    )


class StockSubmissionMarkRejected(RequestModel):
    rejection_code: RejectionCodeName
    note: _Note | None = Field(default=None, description="At most 1000 characters, kept as written.")


class StockSubmissionMarkRemoved(RequestModel):
    note: _Note | None = Field(default=None, description="At most 500 characters.")


class StockSubmissionChecklistOut(BaseModel):
    platform_key: str
    rule_set_version: str
    passed: bool
    items: list[StockChecklistItemOut]


class StockSubmittedMetadataOut(BaseModel):
    version_number: int
    title: str
    description: str
    keywords: list[str]
    categories: list[str] = Field(description="The categories for this marketplace.")


class StockSubmissionTransitionOut(BaseModel):
    from_status: str | None
    to_status: str
    by: UserRef
    note: str | None
    at: datetime


class StockSubmissionOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    item_title: str
    platform_key: str
    status: str
    metadata_version_id: uuid.UUID
    rule_set_version: str
    package_filename: str
    release_names: list[str] = Field(
        description="The item's release names at the request: what the package CSV carries."
    )
    file_sha256: str
    payload_hash: str = Field(description="What the approver confirms (section 5.6).")
    requested_by: UserRef
    requested_at: datetime
    approved_by: UserRef | None
    approved_at: datetime | None
    decline_reason: str | None
    submitted_at: datetime | None
    external_asset_id: str | None
    rejection_code: str | None
    status_note: str | None
    needs_takedown: bool = Field(
        description="Sent to, under review at or accepted by the marketplace, and the rights gate refuses "
        "the clip now."
    )
    created_at: datetime
    updated_at: datetime
    version: int


class StockSubmissionDetailOut(StockSubmissionOut):
    attestations: dict[str, bool]
    checklist: StockSubmissionChecklistOut = Field(description="The checklist as it was at the request.")
    rights_blocks: list[str] = Field(description="What the rights gate refuses now; empty when it passes.")
    metadata: StockSubmittedMetadataOut = Field(description="The metadata version this submission carries.")
    transitions: list[StockSubmissionTransitionOut]


class StockSubmissionPageOut(BaseModel):
    items: list[StockSubmissionOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- package
class StockPackageFileOut(SignedUrlOut):
    filename: str = Field(description="The package name the browser saves the file as.")


class StockPackageCsvRequest(RequestModel):
    platform_key: PlatformKeyName
    submission_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=500)] = Field(
        description="1-500 APPROVED_TO_SUBMIT submissions of one unit for this marketplace, in CSV row order."
    )


# ---------------------------------------------------------------------- royalties
RoyaltyFieldName = Literal[
    "period_date",
    "external_asset_id",
    "filename",
    "gross_amount",
    "withholding_amount",
    "net_amount",
    "currency",
    "units",
    "transaction_ref",
    "license_type",
    "title",
]
CurrencyCode = Literal["USD", "EUR", "GBP", "IDR", "AUD", "CAD", "JPY", "SGD"]
DateFormatName = Literal["YYYY-MM-DD", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM"]
DecimalSeparatorName = Literal[".", ","]
DelimiterName = Literal[",", ";", "\t"]
ImportStatusName = Literal["PREVIEW", "PENDING_APPROVAL", "POSTED", "VOIDED", "DISCARDED"]
ImportKindName = Literal["CSV", "MANUAL"]
ParseStatusName = Literal["OK", "ERROR", "DUPLICATE", "SKIPPED"]
MatchStatusName = Literal["MATCHED", "UNMATCHED", "MANUAL"]
_Amount = Annotated[str, Field(max_length=40)]
_Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class RoyaltyMappingCreate(RequestModel):
    business_unit_id: uuid.UUID
    platform_key: PlatformKeyName
    name: _Line = Field(description="1-100 characters; the same name saves a new version.")
    columns: Annotated[dict[RoyaltyFieldName, _Line], Field(max_length=11)] = Field(
        description="Report column name per royalty field (1-200 characters each). A date, an asset id or a "
        "filename, a gross or net amount and a currency (or fixed_currency) are required."
    )
    fixed_currency: CurrencyCode | None = Field(
        default=None, description="The currency of lines whose currency cell is blank or not mapped."
    )
    date_format: DateFormatName
    decimal_separator: DecimalSeparatorName
    delimiter: DelimiterName


class RoyaltyMappingOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    platform_key: str
    name: str
    version_number: int
    columns: dict[str, str]
    fixed_currency: str | None
    date_format: str
    decimal_separator: str
    delimiter: str
    created_by: UserRef
    created_at: datetime


class RoyaltyMappingListOut(BaseModel):
    items: list[RoyaltyMappingOut]


class RoyaltyHeaderOut(BaseModel):
    header: list[str] = Field(description="The report's column names, as written (untrusted text).")


class RoyaltyManualLine(RequestModel):
    period_date: date
    currency: CurrencyCode
    external_asset_id: _Line | None = Field(default=None, description="At most 200 characters.")
    filename: _Line | None = Field(default=None, description="At most 255 characters.")
    gross_amount: _Amount | None = Field(
        default=None, description="A decimal with at most 4 places, e.g. 12.50."
    )
    withholding_amount: _Amount | None = None
    net_amount: _Amount | None = None
    units: Annotated[int, Field(ge=-1_000_000, le=1_000_000, strict=True)] | None = None
    transaction_ref: _Line | None = Field(default=None, description="At most 200 characters.")
    license_type: _Line | None = Field(default=None, description="At most 200 characters.")
    title: _Text | None = Field(default=None, description="At most 2000 characters.")


class RoyaltyManualImportCreate(RequestModel):
    business_unit_id: uuid.UUID
    platform_key: PlatformKeyName
    lines: Annotated[list[RoyaltyManualLine], Field(min_length=1, max_length=50)]


class RoyaltyMappingRefOut(BaseModel):
    id: uuid.UUID
    name: str
    version_number: int


class RoyaltyLineCountsOut(BaseModel):
    OK: int = 0
    ERROR: int = 0
    DUPLICATE: int = 0
    SKIPPED: int = 0


class RoyaltyTotalOut(BaseModel):
    currency: str
    gross: str | None = Field(description="Sum of the OK lines' gross amounts, 4 decimals; null when none.")
    withholding: str | None
    net: str | None


class RoyaltyDependentDuplicatesOut(BaseModel):
    import_id: uuid.UUID
    original_filename: str | None
    lines: int


class RoyaltyImportOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    platform_key: str
    kind: ImportKindName
    mapping: RoyaltyMappingRefOut | None
    file_sha256: str | None
    original_filename: str | None
    status: ImportStatusName
    line_counts: RoyaltyLineCountsOut
    totals: list[RoyaltyTotalOut] | None = Field(
        description="Per currency, set when posting is requested; what the approval hash seals."
    )
    approval_hash: str | None
    created_by: UserRef
    created_at: datetime
    requested_by: UserRef | None
    requested_at: datetime | None
    approved_by: UserRef | None
    approved_at: datetime | None
    rejected_by: UserRef | None
    rejected_at: datetime | None
    rejection_note: str | None
    voided_by: UserRef | None
    voided_at: datetime | None
    void_reason: str | None
    discarded_by: UserRef | None
    discarded_at: datetime | None
    updated_at: datetime
    version: int
    dependent_duplicates: list[RoyaltyDependentDuplicatesOut] | None = Field(
        default=None,
        description="Only on GET of one POSTED import: per later posted import, its lines flagged DUPLICATE "
        "only because of this import's lines. A void leaves them counted nowhere until that import is voided "
        "and imported again. Null in lists and for other statuses.",
    )
    overlapping_lines: int | None = Field(
        default=None,
        description="Only on GET of one PREVIEW or PENDING_APPROVAL import: its OK lines whose clip, day "
        "and currency already have a posted OK line with other money facts (maybe the same sales reported "
        "twice). A warning; null in lists and for other statuses.",
    )


class RoyaltyImportPageOut(BaseModel):
    items: list[RoyaltyImportOut]
    next_cursor: str | None


class RoyaltyPostingApprove(RequestModel):
    approval_hash: _Sha256 = Field(description="The approval hash the approver's screen showed.")


class RoyaltyPostingReject(RequestModel):
    note: _Note = Field(description="1-1000 characters, kept as written.")


class RoyaltyImportVoid(RequestModel):
    reason: _Note = Field(description="1-500 characters, kept as written.")


class RoyaltyLineOut(BaseModel):
    id: uuid.UUID
    import_id: uuid.UUID
    row_number: int
    period_date: date | None
    external_asset_id: str | None
    filename: str | None
    gross_amount: str | None
    withholding_amount: str | None
    net_amount: str | None
    currency: str | None
    units: int | None
    transaction_ref: str | None
    license_type: str | None
    title: str | None
    parse_status: ParseStatusName
    error_code: str | None
    match_status: MatchStatusName | None
    submission_id: uuid.UUID | None


class RoyaltyLinePageOut(BaseModel):
    items: list[RoyaltyLineOut]
    next_cursor: str | None


class RoyaltyLineMatch(RequestModel):
    submission_id: uuid.UUID


# ---------------------------------------------------------------------- reports
ReportGroupName = Literal["item", "platform", "category", "month"]


class StockReportRowOut(BaseModel):
    key: str | None = Field(
        description='Item id, marketplace key, category or YYYY-MM; "" for an item without a category; null '
        "for unmatched lines."
    )
    label: str
    currency: str
    gross: str | None = Field(description="Decimal string with 4 places; null when no line carries it.")
    withholding: str | None
    net: str | None
    units: int
    lines: int


class StockReportOut(BaseModel):
    business_unit_id: uuid.UUID
    group_by: ReportGroupName
    from_month: str = Field(serialization_alias="from")
    to_month: str = Field(serialization_alias="to")
    rows: list[StockReportRowOut]
