"""Request/response models of the Client Video Services API (docs/phase-4/DESIGN.md section 11).

Request models forbid unknown fields and bound the raw size of every value; the text rules (no control,
invisible or bidi characters, the plan's length limits, phone/e-mail/NPWP shapes) are applied by the client
services, which answer 400 ``VALIDATION_FAILED`` with one field error per refused field. Money is a string of
whole rupiah (``^(0|[1-9][0-9]{0,10})$``), never a JSON number.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel, UserRef

MONEY_PATTERN = r"^(0|[1-9][0-9]{0,10})$"
Money = Annotated[str, Field(pattern=MONEY_PATTERN, description='Whole rupiah as a string, e.g. "1500000".')]
ClientStatusName = Literal["ACTIVE", "ARCHIVED"]
SettingsStatusName = Literal["DRAFT", "ACTIVE", "RETIRED"]
ItemKindName = Literal["PACKAGE", "ADDON"]
LineUnitName = Literal["PER_PACKAGE", "PER_ITEM", "PER_REVISION", "PER_10_SECONDS"]

_Line = Annotated[str, Field(max_length=1000)]
_Text = Annotated[str, Field(max_length=16_000)]
_Version = Annotated[int, Field(ge=1, strict=True)]


class VersionedCommand(RequestModel):
    expected_version: _Version


# ---------------------------------------------------------------------- clients
class ClientCreate(RequestModel):
    business_unit_id: uuid.UUID
    display_name: _Line = Field(description="1-120 characters, one line.")
    contact_name: _Line | None = Field(default=None, description="At most 120 characters.")
    phone: _Line | None = Field(default=None, description="6-30 of: digits, space, + ( ) -.")
    email: _Line | None = Field(default=None, description="At most 254 characters.")
    billing_address: _Text | None = Field(default=None, description="At most 500 characters, 10 lines.")
    npwp: _Line | None = Field(default=None, description="15 or 16 digits; dots and dashes are removed.")
    note: _Text | None = Field(default=None, description="At most 2000 characters.")


class ClientUpdate(RequestModel):
    """Only the fields present in the body change; every field but ``display_name`` may be set to null."""

    expected_version: _Version
    display_name: _Line | None = None
    contact_name: _Line | None = None
    phone: _Line | None = None
    email: _Line | None = None
    billing_address: _Text | None = None
    npwp: _Line | None = None
    note: _Text | None = None


class ClientDetailsOut(BaseModel):
    contact_name: str | None
    phone: str | None
    email: str | None
    billing_address: str | None
    npwp: str | None
    note: str | None


class ClientOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    display_name: str
    status: ClientStatusName
    erased: bool = Field(description="The personal data was erased for good; nothing can change any more.")
    details: ClientDetailsOut | None = Field(
        description="Null unless the reader holds clients.read in the client's unit (names-only readers)."
    )
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int


class ClientPageOut(BaseModel):
    items: list[ClientOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- rate cards
class RateCardItemIn(RequestModel):
    code: Annotated[str, Field(pattern=r"^[A-Z0-9_]{2,30}$")]
    kind: ItemKindName
    name: _Line = Field(description="1-120 characters, one line.")
    description: _Text | None = Field(default=None, description="At most 1000 characters.")
    unit_price: Money = Field(description="1 to 1000000000.")
    unit: LineUnitName = Field(description="PER_PACKAGE for a package; another unit for an add-on.")
    base_duration_s: Annotated[int, Field(ge=1, le=3600, strict=True)] | None = Field(
        default=None, description="Required for a package; not allowed for an add-on."
    )
    revision_allowance: Annotated[int, Field(ge=0, le=10, strict=True)] | None = Field(
        default=None,
        description="Required for a package; 1 by default for an add-on making a video; else not allowed.",
    )
    creates_video: bool | None = Field(
        default=None, description="Always true for a package; an add-on that creates a video is PER_ITEM."
    )


class RateCardContent(RequestModel):
    max_discount_percent: Annotated[int, Field(ge=0, le=50, strict=True)] = 20
    default_dp_percent: Annotated[int, Field(ge=0, le=100, multiple_of=5, strict=True)] = 50
    items: Annotated[list[RateCardItemIn], Field(min_length=1, max_length=50)]


class RateCardCreate(RateCardContent):
    business_unit_id: uuid.UUID


class RateCardUpdate(RateCardContent):
    """Replaces a draft's limits and items whole (409 ``RATE_CARD_LOCKED`` once activated)."""

    expected_version: _Version


class RateCardItemOut(BaseModel):
    id: uuid.UUID
    position: int
    code: str
    kind: ItemKindName
    name: str
    description: str | None
    unit_price: Money
    currency_code: Literal["IDR"]
    unit: LineUnitName
    base_duration_s: int | None
    revision_allowance: int | None
    creates_video: bool


class RateCardOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: SettingsStatusName
    max_discount_percent: int
    default_dp_percent: int
    items: list[RateCardItemOut]
    created_by: UserRef
    activated_by: UserRef | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class RateCardPageOut(BaseModel):
    items: list[RateCardOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- document profiles
class DocumentProfileCreate(RequestModel):
    business_unit_id: uuid.UUID
    business_name: _Line = Field(description="1-120 characters, one line.")
    address: _Text = Field(description="1-500 characters, 10 lines.")
    phone: _Line | None = None
    email: _Line | None = None
    npwp: _Line | None = Field(default=None, description="15 or 16 digits; dots and dashes are removed.")
    bank_name: _Line = Field(description="1-60 characters.")
    bank_account_number: _Line = Field(description="6-20 digits, nothing else.")
    bank_account_holder: _Line = Field(description="1-120 characters.")


class DocumentProfileOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: SettingsStatusName
    business_name: str
    address: str
    phone: str | None
    email: str | None
    npwp: str | None
    bank_name: str
    bank_account_number: str
    bank_account_holder: str
    created_by: UserRef
    activated_by: UserRef | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    version: int


class DocumentProfilePageOut(BaseModel):
    items: list[DocumentProfileOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- quotes
QuoteKindName = Literal["BASE", "ADDITIONAL"]
QuoteStatusName = Literal[
    "DRAFT", "PENDING_APPROVAL", "APPROVED", "SENT", "ACCEPTED", "DECLINED", "REJECTED", "WITHDRAWN"
]
QuoteDisplayStatus = Literal[
    "DRAFT",
    "PENDING_APPROVAL",
    "APPROVED",
    "SENT",
    "ACCEPTED",
    "DECLINED",
    "REJECTED",
    "WITHDRAWN",
    "EXPIRED",
]
ChannelName = Literal["WHATSAPP", "EMAIL", "LAINNYA"]
_Percent = Annotated[int, Field(ge=0, le=100, strict=True)]
_VersionNo = Annotated[int, Field(ge=1, le=1000, strict=True)]
_Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class QuoteLineIn(RequestModel):
    item_code: Annotated[str, Field(min_length=1, max_length=30)] = Field(
        description="The code of an item of the unit's active rate card; its price is copied, never typed."
    )
    quantity: Annotated[int, Field(ge=0, le=1000, strict=True)] = Field(description="1-100.")
    revision_allowance: Annotated[int, Field(ge=0, le=100, strict=True)] | None = Field(
        default=None, description="Per video, 0-10; only on lines that make videos (default: the item's)."
    )
    target_video_id: uuid.UUID | None = Field(
        default=None,
        description="Required on an extra-revision line of an additional quote: a project video.",
    )


class QuoteContent(RequestModel):
    title: _Line = Field(description="1-200 characters, one line.")
    scope: _Text | None = Field(default=None, description="At most 4000 characters, 80 lines.")
    exclusions: _Text | None = Field(default=None, description="At most 2000 characters, 40 lines.")
    client_note: _Text | None = Field(default=None, description="At most 1000 characters, 20 lines.")
    discount_percent: _Percent = Field(default=0, description="Up to the rate card's max_discount_percent.")
    dp_percent: _Percent | None = Field(
        default=None,
        description="A multiple of 5 (default: the rate card's); always 0 on an additional quote.",
    )
    delivery_due: date
    valid_until: date | None = Field(default=None, description="Default: Jakarta today + 14 days.")
    lines: Annotated[list[QuoteLineIn], Field(min_length=1, max_length=50)]


class QuoteCreate(QuoteContent):
    kind: QuoteKindName
    client_id: uuid.UUID | None = Field(default=None, description="Required for a BASE quote.")
    client_project_id: uuid.UUID | None = Field(default=None, description="Required for an ADDITIONAL quote.")


class QuoteVersionSave(QuoteContent):
    expected_version: _Version


class QuoteApprove(RequestModel):
    payload_hash: _Hash = Field(description="The current version's payload_hash, as reviewed.")


class QuoteReject(RequestModel):
    reason: _Line = Field(description="1-500 characters, one line.")


class QuoteSend(RequestModel):
    expected_version: _Version
    channel: ChannelName
    sent_on: date | None = Field(default=None, description="Default: Jakarta today; never in the future.")


class QuoteAccept(RequestModel):
    version_no: _VersionNo = Field(description="The sent version the client accepted (the current one).")
    accepted_on: date
    channel: ChannelName
    note: _Text | None = Field(default=None, description="At most 1000 characters.")
    proof_file_id: uuid.UUID | None = Field(default=None, description="An uploaded ACCEPTANCE_PROOF file.")


class QuoteDecline(RequestModel):
    version_no: _VersionNo
    declined_on: date
    channel: ChannelName
    note: _Text | None = Field(default=None, description="At most 1000 characters.")
    proof_file_id: uuid.UUID | None = None


class ClientRef(BaseModel):
    id: uuid.UUID
    display_name: str


class ProjectRefOut(BaseModel):
    id: uuid.UUID
    code: str


class VideoRefOut(BaseModel):
    id: uuid.UUID
    code: str


class QuoteLineOut(BaseModel):
    position: int
    item_code: str
    item_kind: ItemKindName
    item_name: str
    unit: LineUnitName
    unit_price: Money
    quantity: int
    line_total: Money
    creates_video: bool
    revision_allowance: int | None
    target_video: VideoRefOut | None


class BankOut(BaseModel):
    bank_name: str
    bank_account_number: str
    bank_account_holder: str


class QuoteVersionOut(BaseModel):
    id: uuid.UUID
    version_no: int
    state: Literal["CURRENT", "SUPERSEDED"]
    rate_card_id: uuid.UUID
    rate_card_version_number: int
    title: str
    scope: str | None
    exclusions: str | None
    client_note: str | None
    discount_percent: int
    dp_percent: int
    delivery_due: date
    valid_until: date
    subtotal: Money
    discount_amount: Money
    total: Money
    dp_amount: Money
    final_amount: Money
    tax_mode: Literal["NONE"]
    tax_amount: Money
    currency_code: Literal["IDR"]
    video_count: int
    payload_hash: str | None = Field(description="Set at submission; the Owner approves exactly this.")
    submitted_by: UserRef | None
    submitted_at: datetime | None
    approved_by: UserRef | None
    approved_at: datetime | None
    has_pdf: bool
    bank: BankOut | None = Field(description="The bank account bound at submission, printed on the PDF.")
    lines: list[QuoteLineOut]
    created_by: UserRef
    created_at: datetime


class QuoteVersionSummaryOut(BaseModel):
    version_no: int
    state: Literal["CURRENT", "SUPERSEDED"]
    total: Money
    submitted_at: datetime | None
    approved_at: datetime | None
    has_pdf: bool


class QuoteOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None = Field(description="PNW/YYYY/NNNN, given at the first submission.")
    kind: QuoteKindName
    status: QuoteStatusName
    display_status: QuoteDisplayStatus = Field(description="EXPIRED when an open quote is past valid_until.")
    client: ClientRef
    project: ProjectRefOut | None
    current_version: QuoteVersionOut
    versions: list[QuoteVersionSummaryOut] = Field(description="Newest first.")
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    version: int


class QuoteSummaryOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    kind: QuoteKindName
    status: QuoteStatusName
    display_status: QuoteDisplayStatus
    client: ClientRef
    project: ProjectRefOut | None
    version_no: int
    title: str
    total: Money
    valid_until: date
    created_at: datetime
    updated_at: datetime


class QuotePageOut(BaseModel):
    items: list[QuoteSummaryOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- client projects
ProjectLifecycleName = Literal["OPEN", "COMPLETED", "CANCELLED"]
ProjectStageName = Literal[
    "MENUNGGU_DP",
    "SIAP_PRODUKSI",
    "PRODUKSI",
    "REVIEW",
    "DISETUJUI",
    "MENUNGGU_PELUNASAN",
    "SIAP_KIRIM",
    "TERKIRIM",
    "SELESAI",
    "DIBATALKAN",
]
VideoStageName = Literal["MENUNGGU_DP", "SIAP_PRODUKSI", "PRODUKSI", "REVIEW", "DISETUJUI", "TERKIRIM"]


class VideoRename(RequestModel):
    expected_version: _Version
    title: _Line = Field(description="1-120 characters, one line.")


class MilestoneCreate(RequestModel):
    title: _Line = Field(description="1-120 characters, one line.")
    due_on: date


class MilestoneUpdate(RequestModel):
    """Only the fields present change; ``done`` true stamps ``done_at`` now, false clears it."""

    expected_version: _Version
    title: _Line | None = None
    due_on: date | None = None
    done: bool | None = None


class StudioProjectRefOut(BaseModel):
    id: uuid.UUID
    status: str


class RevisionUsageOut(BaseModel):
    allowance: int
    used: int = Field(description="Rounds the client asked for.")
    internal: int = Field(description="Rounds the team made on its own; they do not use the allowance.")


class StudioClientLinkOut(BaseModel):
    """Whether a studio project is linked to a client video. The client project, the video and its
    revisions are null without ``clients.summary.read`` in the unit."""

    linked: bool
    client_project_id: uuid.UUID | None
    video_id: uuid.UUID | None
    code: str | None
    revisions: RevisionUsageOut | None


class ProjectVideoOut(BaseModel):
    id: uuid.UUID
    sequence: int
    code: str
    title: str
    stage: VideoStageName
    studio_project: StudioProjectRefOut | None
    revisions: RevisionUsageOut
    version: int


class MilestoneOut(BaseModel):
    id: uuid.UUID
    title: str
    due_on: date
    done_at: datetime | None
    overdue: bool
    version: int


class TaskRefOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str


class ProjectClientOut(BaseModel):
    """``contact_name``, ``phone`` and ``email`` are null without ``clients.read``."""

    id: uuid.UUID
    display_name: str
    contact_name: str | None
    phone: str | None
    email: str | None


class ProjectMoneyOut(BaseModel):
    """``contract_total`` and ``outstanding`` are null without ``clients.invoices.read``."""

    contract_total: Money | None
    outstanding: Money | None
    dp_paid: bool
    all_paid: bool


class ProjectCardOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    title: str
    client: ClientRef
    delivery_due: date
    overdue: bool
    lifecycle: ProjectLifecycleName
    stage: ProjectStageName
    dp_paid: bool
    outstanding: Money | None = Field(description="Null without clients.invoices.read.")
    videos: list[ProjectVideoOut]
    video_stages: dict[str, int] = Field(description="How many videos are at each stage.")
    milestones_overdue: int
    created_at: datetime
    updated_at: datetime
    version: int


class ProjectPageOut(BaseModel):
    items: list[ProjectCardOut]
    next_cursor: str | None


class ProjectOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    title: str
    client: ProjectClientOut
    delivery_due: date
    overdue: bool
    lifecycle: ProjectLifecycleName
    stage: ProjectStageName
    contract_total: Money | None = Field(description="Null without clients.invoices.read.")
    money: ProjectMoneyOut
    videos: list[ProjectVideoOut]
    video_stages: dict[str, int]
    milestones: list[MilestoneOut]
    milestones_overdue: int
    tasks: list[TaskRefOut] = Field(description="Linked tasks; empty without tasks.read.")
    completed_at: datetime | None
    completed_by: UserRef | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


OverrideKindName = Literal[
    "START_PRODUCTION_BEFORE_DP", "REVISION_BEYOND_ALLOWANCE", "DELIVER_BEFORE_PAYMENT"
]


class StudioProjectLink(RequestModel):
    creative_project_id: uuid.UUID = Field(description="A studio project of the same unit no video has yet.")


class OverrideGrant(RequestModel):
    kind: OverrideKindName
    video_id: uuid.UUID
    reason: _Line = Field(description="1-500 characters, one line. Shown on the client project.")


class OverrideOut(BaseModel):
    id: uuid.UUID
    client_project_id: uuid.UUID
    video_id: uuid.UUID
    kind: OverrideKindName
    reason: str
    granted_by: UserRef
    granted_at: datetime
    consumed_at: datetime | None = Field(description="When the gate it opens used it up; null while unused.")


class OverrideListOut(BaseModel):
    items: list[OverrideOut]


# ---------------------------------------------------------------------- previews
PreviewStatusName = Literal["QUEUED", "READY", "FAILED"]


class PreviewOut(BaseModel):
    """A watermarked 720p copy of one version of the video, made by the media worker."""

    id: uuid.UUID
    video_id: uuid.UUID
    asset_version_id: uuid.UUID
    version_number: int = Field(description="The studio project's version it was made from.")
    status: PreviewStatusName
    error_code: str | None = Field(description="Why it could not be made; set when FAILED.")
    size_bytes: int | None = Field(description="Set when READY.")
    requested_by: UserRef | None = Field(description="Who asked again; null when queued by the system.")
    created_at: datetime
    updated_at: datetime


class PreviewListOut(BaseModel):
    items: list[PreviewOut]


class PreviewRetry(RequestModel):
    asset_version_id: uuid.UUID = Field(
        description="A rendered version of the linked studio project whose preview is not QUEUED or READY."
    )


# ---------------------------------------------------------------------- invoices
InvoiceKindName = Literal["DP", "FINAL", "ADDITIONAL"]
InvoiceStateName = Literal["ISSUED", "VOID", "CLOSED"]
PaymentStatusName = Literal["UNPAID", "PARTIALLY_PAID", "PAID"]


class InvoiceCreate(RequestModel):
    quote_id: uuid.UUID = Field(description="An ACCEPTED quote of an OPEN client project.")
    kind: InvoiceKindName = Field(
        description="DP or FINAL for a base quote, ADDITIONAL for an additional one."
    )
    due_in_days: Annotated[int, Field(strict=True, ge=-1000, le=1000)] | None = Field(
        default=None, description="0-30, default 7; ignored for a DP, which is due when issued."
    )


class InvoiceVoid(RequestModel):
    reason: _Line = Field(description="1-500 characters, one line.")


class InvoiceQuoteRef(BaseModel):
    id: uuid.UUID
    number: str
    version_no: int


class InvoiceOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str
    kind: InvoiceKindName
    state: InvoiceStateName
    payment_status: PaymentStatusName = Field(description="From the sum of VERIFIED payments.")
    amount: Money
    paid_amount: Money = Field(description="Cash received plus PPh 23 withheld, VERIFIED payments only.")
    outstanding: Money = Field(description="What the invoice still asks for; 0 unless ISSUED.")
    currency_code: Literal["IDR"]
    issued_on: date
    due_on: date
    quote: InvoiceQuoteRef
    project: ProjectRefOut
    client: ClientRef
    issued_by: UserRef
    issued_at: datetime
    voided_by: UserRef | None
    voided_at: datetime | None
    void_reason: str | None
    updated_at: datetime
    version: int


class InvoicePageOut(BaseModel):
    items: list[InvoiceOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- proofs
ProofPurposeName = Literal["PAYMENT_PROOF", "WITHHOLDING_PROOF", "ACCEPTANCE_PROOF"]
ScanStatusName = Literal["SCANNING", "CLEAN", "INFECTED", "REJECTED", "PURGED"]


class DocumentFileOut(BaseModel):
    """A proof sent in by a person: private, scanned by the media worker, never rendered."""

    id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: ProofPurposeName
    mime_type: Literal["image/jpeg", "image/png", "application/pdf"] = Field(
        description="From the file's magic bytes, never from what the client said."
    )
    size_bytes: int
    sha256: str
    scan_status: ScanStatusName = Field(
        description="SCANNING until the media worker has scanned it; only a CLEAN file is handed out."
    )
    scanned_at: datetime | None
    uploaded_by: UserRef
    created_at: datetime


# ---------------------------------------------------------------------- payments and receipts
PaymentMethodName = Literal["BANK_TRANSFER", "CASH", "LAINNYA"]
PaymentStateName = Literal["PENDING_VERIFICATION", "VERIFIED", "REJECTED", "REVERSED"]
ReceiptStatusName = Literal["ISSUED", "VOID"]


class PaymentCreate(RequestModel):
    invoice_id: uuid.UUID = Field(description="An ISSUED invoice.")
    cash_amount: Money = Field(description="The money received; 0 for an entry of withheld tax only.")
    withholding_amount: Money = Field(default="0", description="PPh 23 the client withheld.")
    withholding_ref: _Line | None = Field(
        default=None, description="The withholding slip number (1-100 characters); may be added later."
    )
    received_on: date = Field(description="The day the money came in (Jakarta); not after today.")
    method: PaymentMethodName
    note: _Text | None = Field(default=None, description="Up to 1,000 characters and 20 lines.")
    payment_proof_file_id: uuid.UUID | None = Field(
        default=None, description="A PAYMENT_PROOF file the person recording sent in."
    )
    withholding_proof_file_id: uuid.UUID | None = Field(
        default=None, description="A WITHHOLDING_PROOF file the person recording sent in."
    )


class PaymentVerify(RequestModel):
    bank_reference: _Line = Field(
        description="1-100 characters: the bank or cash statement entry "
        "(the slip number for withheld tax only)."
    )
    acknowledge_duplicate_reference: bool = Field(
        default=False,
        description="The same reference is on another verified payment and the verifier says it is not a "
        "duplicate (for example one transfer paying two invoices).",
    )


class PaymentReason(RequestModel):
    reason: _Line = Field(description="1-500 characters, one line.")


class WithholdingRefAdd(RequestModel):
    withholding_ref: _Line = Field(description="The withholding slip number, 1-100 characters.")
    withholding_proof_file_id: uuid.UUID | None = Field(
        default=None, description="A WITHHOLDING_PROOF file the verifier sent in."
    )


class PaymentInvoiceRef(BaseModel):
    id: uuid.UUID
    number: str
    kind: InvoiceKindName


class ProofRefOut(BaseModel):
    id: uuid.UUID
    purpose: ProofPurposeName
    mime_type: Literal["image/jpeg", "image/png", "application/pdf"]
    scan_status: ScanStatusName


class WithholdingReferenceOut(BaseModel):
    two_percent: Money = Field(description="PPh 23 at 2 % of the applied amount.")
    four_percent: Money = Field(description="PPh 23 at 4 % of the applied amount.")
    matches: bool | None = Field(
        description="Whether the withholding is within Rp 1 of either figure; null when nothing was "
        "withheld. A warning only: the client's slip decides."
    )


class ReceiptRefOut(BaseModel):
    id: uuid.UUID
    number: str
    status: ReceiptStatusName


class PaymentOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    invoice: PaymentInvoiceRef
    project: ProjectRefOut
    client: ClientRef
    cash_amount: Money
    withholding_amount: Money
    applied_amount: Money = Field(description="Cash plus withholding: what the payment pays off.")
    currency_code: Literal["IDR"]
    received_on: date
    method: PaymentMethodName
    note: str | None
    withholding_ref: str | None
    withholding_ref_added_by: UserRef | None
    withholding_ref_added_at: datetime | None
    withholding_reference: WithholdingReferenceOut
    payment_proof: ProofRefOut | None
    withholding_proof: ProofRefOut | None
    status: PaymentStateName
    recorded_by: UserRef
    recorded_at: datetime
    verified_by: UserRef | None
    verified_at: datetime | None
    bank_reference: str | None
    duplicate_reference_acknowledged: bool
    rejected_by: UserRef | None
    rejected_at: datetime | None
    reject_reason: str | None
    reversed_by: UserRef | None
    reversed_at: datetime | None
    reverse_reason: str | None
    receipt: ReceiptRefOut | None = Field(description="The receipt of a verified payment with cash.")
    updated_at: datetime
    version: int


class PaymentPageOut(BaseModel):
    items: list[PaymentOut]
    next_cursor: str | None


class ReceiptOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str
    payment_id: uuid.UUID
    invoice: PaymentInvoiceRef
    client: ClientRef
    amount: Money = Field(description="The cash received; withheld tax is printed on the receipt, not in it.")
    currency_code: Literal["IDR"]
    issued_on: date
    status: ReceiptStatusName = Field(description="VOID once its payment is reversed; the number stays used.")
    issued_by: UserRef
    issued_at: datetime
    voided_by: UserRef | None
    voided_at: datetime | None


class ReceiptPageOut(BaseModel):
    items: list[ReceiptOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- cancellation and refunds
RefundStatusName = Literal["REQUESTED", "APPROVED", "COMPLETED", "REJECTED", "CANCELLED"]


class ProjectCancel(RequestModel):
    reason: _Line = Field(description="1-500 characters, one line.")


class RefundCreate(RequestModel):
    client_project_id: uuid.UUID = Field(description="A CANCELLED client project.")
    amount: Money = Field(
        description="More than 0 and at most the cash verified on the project less its refunds REQUESTED, "
        "APPROVED or COMPLETED."
    )
    reason: _Line = Field(description="1-500 characters, one line.")


class RefundReason(RequestModel):
    reason: _Line = Field(description="1-500 characters, one line.")


class RefundComplete(RequestModel):
    paid_on: date = Field(
        description="The day the transfer was made (Jakarta); not after today nor before the approval."
    )
    bank_reference: _Line = Field(description="1-100 characters: the bank's reference of the transfer.")


class RefundOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    project: ProjectRefOut
    client: ClientRef
    amount: Money
    currency_code: Literal["IDR"]
    reason: str
    status: RefundStatusName
    requested_by: UserRef
    requested_at: datetime
    decided_by: UserRef | None = Field(description="Who approved or rejected it (the Owner, with a step-up).")
    decided_at: datetime | None
    reject_reason: str | None
    completed_by: UserRef | None
    completed_at: datetime | None
    paid_on: date | None
    bank_reference: str | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    updated_at: datetime
    version: int


class RefundPageOut(BaseModel):
    items: list[RefundOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- reports (Task 14)
SignedMoney = Annotated[
    str,
    Field(pattern=r"^(0|-?[1-9][0-9]{0,10})$", description='Whole rupiah, may be negative, e.g. "-200000".'),
]
AgeBucketName = Literal["NOT_DUE", "D1_30", "D31_60", "D61_90", "D90_PLUS"]
ReportMonth = Annotated[str, Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$", description="YYYY-MM")]


class ReceivableRowOut(BaseModel):
    invoice_id: uuid.UUID
    client: ClientRef
    number: str
    due_on: date
    days_overdue: int = Field(description="Days from the due date to as_of; 0 until the due day has passed.")
    bucket: AgeBucketName
    outstanding: Money = Field(description="The amount less cash and PPh 23 of the VERIFIED payments.")


class ReceivableTotalsOut(BaseModel):
    NOT_DUE: Money
    D1_30: Money
    D31_60: Money
    D61_90: Money
    D90_PLUS: Money
    ALL: Money


class ReceivableClientOut(BaseModel):
    id: uuid.UUID
    display_name: str
    outstanding: Money


class ReceivablesOut(BaseModel):
    business_unit_id: uuid.UUID
    as_of: date
    rows: list[ReceivableRowOut] = Field(description="By client name, then due date.")
    totals: ReceivableTotalsOut
    clients: list[ReceivableClientOut]


class CashFlowTotalsOut(BaseModel):
    cash_in: Money = Field(description="Cash of VERIFIED payments, by the day it was received.")
    withholding: Money = Field(description="PPh 23 the clients withheld on those payments.")
    withholding_without_ref: Money = Field(description="The part of it without a bukti potong number yet.")
    refunds: Money = Field(description="COMPLETED refunds, by the day they were paid.")
    net: SignedMoney = Field(description="cash_in less refunds; withheld tax is not cash.")


class CashFlowRowOut(CashFlowTotalsOut):
    month: ReportMonth


class CashFlowOut(BaseModel):
    business_unit_id: uuid.UUID
    from_month: ReportMonth
    to_month: ReportMonth
    rows: list[CashFlowRowOut] = Field(description="Every month of the range, in order.")
    totals: CashFlowTotalsOut


class PipelineRowOut(BaseModel):
    month: ReportMonth = Field(description="The month the quote was created, in Jakarta.")
    status: QuoteStatusName
    count: int
    total: Money = Field(description="The sum of the quotes' current version totals.")


class PipelineOut(BaseModel):
    business_unit_id: uuid.UUID
    from_month: ReportMonth
    to_month: ReportMonth
    rows: list[PipelineRowOut] = Field(description="Only months and statuses that have quotes.")
