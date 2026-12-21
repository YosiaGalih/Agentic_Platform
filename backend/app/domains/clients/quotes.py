"""Client quotes (docs/phase-4/DESIGN.md sections 5.3, 5.4, 6 and 11).

* ``clients.quotes.edit`` (Sales/CS, Owner) drafts, submits, withdraws, marks sent and records the client's
  answer; ``clients.quotes.approve`` (the Owner) approves or rejects, both with a step-up; ``clients.read``
  reads. Everything in the record's unit (``clients/units.py``).
* The backend prices every version from the unit's active rate card (``pricing.py``): lines name a rate
  card item by code and a quantity, never a price. A draft is replaced in place; a submitted version never
  changes (the database guards hold it too). A change after submission is a new version: the old one is
  SUPERSEDED and the quote returns to DRAFT (``quote_status.py``).
* Submission numbers the quote (``PNW/2026/0001``, once), binds the active document profile and stores the
  payload hash. Approval needs that profile to be still active (409 ``DOCUMENT_PROFILE_CHANGED``, before the
  step-up: only a new version or a rejection helps) and recomputes the hash: different content is 409
  ``QUOTE_CHANGED``. An expired quote is not approved (409 ``QUOTE_EXPIRED``, also before the step-up). The
  approved PDF is rendered once and kept in PostgreSQL with its SHA-256 (``client_document_contents``): the
  API is not on the storage network (ADR-012).
* Sending and the client's answer are recorded by people; the application sends nothing. Accepting a base
  quote makes its client project and videos (``projects.py``) in the same transaction; accepting an
  additional quote adds its videos to the open project. ``Idempotency-Key`` on create and accept.
* An expired quote (Jakarta today past ``valid_until``, not accepted) is shown ``EXPIRED``, is neither sent
  nor accepted (409 ``QUOTE_EXPIRED``) and takes a new version.
"""

from __future__ import annotations

import asyncio
import builtins
import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.clients import ClientStatus
from app.domains.clients.documents import (
    BankAccount,
    DocumentLine,
    DocumentTooLong,
    Issuer,
    QuoteDocument,
    render_quote,
)
from app.domains.clients.numbering import DocumentKind, jakarta_today, next_number
from app.domains.clients.pricing import MAX_QUANTITY, PricingRejected, QuoteTotals, price_quote, rupiah_text
from app.domains.clients.profile import active_profile
from app.domains.clients.projects import (
    PROJECT_RESOURCE_TYPE,
    ProjectLifecycle,
    apply_additional_quote,
    create_from_base_quote,
)
from app.domains.clients.quote_status import (
    QuoteStatus,
    is_expired,
    require_new_version,
    require_quote_transition,
    shown_status,
)
from app.domains.clients.rate_card import LineUnit, active_rate_card
from app.domains.clients.settings import SettingsStatus
from app.domains.clients.text import clean_note, clean_quote_text, clean_reason
from app.domains.clients.units import changeable, require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Client,
    ClientDocumentContent,
    ClientDocumentFile,
    ClientDocumentProfile,
    ClientProject,
    ClientProjectVideo,
    ClientQuote,
    ClientQuoteLine,
    ClientQuoteTransition,
    ClientQuoteVersion,
    ClientRateCard,
    ClientRateCardItem,
)

log = get_logger(__name__)

RESOURCE_TYPE = "client_quote"
MAX_PAGE_SIZE = 50
MAX_LINES = 50
MAX_QUOTE_VIDEOS = 20
MAX_REVISION_ALLOWANCE = 10
VALIDITY_DAYS = 14
MAX_VALIDITY_DAYS = 365
REJECT_REASON_MAX = 500
ANSWER_NOTE_MAX = 1000


class QuoteKind(StrEnum):
    BASE = "BASE"
    ADDITIONAL = "ADDITIONAL"


class Channel(StrEnum):
    WHATSAPP = "WHATSAPP"
    EMAIL = "EMAIL"
    LAINNYA = "LAINNYA"


class VersionState(StrEnum):
    CURRENT = "CURRENT"
    SUPERSEDED = "SUPERSEDED"


# ---------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class QuoteLineIn:
    item_code: str
    quantity: int
    revision_allowance: int | None = None
    target_video_id: uuid.UUID | None = None


@dataclass(frozen=True)
class VersionInput:
    title: str
    delivery_due: date
    lines: Sequence[QuoteLineIn]
    scope: str | None = None
    exclusions: str | None = None
    client_note: str | None = None
    discount_percent: int = 0
    dp_percent: int | None = None
    valid_until: date | None = None

    def canonical(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "delivery_due": self.delivery_due.isoformat(),
            "lines": [
                {
                    "item_code": line.item_code,
                    "quantity": line.quantity,
                    "revision_allowance": line.revision_allowance,
                    "target_video_id": None if line.target_video_id is None else str(line.target_video_id),
                }
                for line in self.lines
            ],
            "scope": self.scope,
            "exclusions": self.exclusions,
            "client_note": self.client_note,
            "discount_percent": self.discount_percent,
            "dp_percent": self.dp_percent,
            "valid_until": None if self.valid_until is None else self.valid_until.isoformat(),
        }


@dataclass(frozen=True)
class Answer:
    """The client's answer to a sent version, as a person records it."""

    version_no: int
    on: date
    channel: Channel
    note: str | None = None
    proof_file_id: uuid.UUID | None = None


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class QuoteLineView:
    position: int
    item_code: str
    item_kind: str
    item_name: str
    unit: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    creates_video: bool
    revision_allowance: int | None
    target_video_id: uuid.UUID | None
    target_video_code: str | None


@dataclass(frozen=True)
class BankView:
    bank_name: str
    bank_account_number: str
    bank_account_holder: str


@dataclass(frozen=True)
class QuoteVersionView:
    id: uuid.UUID
    version_no: int
    state: str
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
    subtotal: Decimal
    discount_amount: Decimal
    total: Decimal
    dp_amount: Decimal
    final_amount: Decimal
    tax_mode: str
    tax_amount: Decimal
    video_count: int
    payload_hash: str | None
    submitted_by_id: uuid.UUID | None
    submitted_by_name: str | None
    submitted_at: datetime | None
    approved_by_id: uuid.UUID | None
    approved_by_name: str | None
    approved_at: datetime | None
    has_pdf: bool
    bank: BankView | None
    lines: tuple[QuoteLineView, ...]
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime


@dataclass(frozen=True)
class VersionSummary:
    version_no: int
    state: str
    total: Decimal
    submitted_at: datetime | None
    approved_at: datetime | None
    has_pdf: bool


@dataclass(frozen=True)
class ProjectRef:
    id: uuid.UUID
    code: str


@dataclass(frozen=True)
class QuoteDetail:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    kind: str
    status: str
    display_status: str
    client_id: uuid.UUID
    client_name: str
    project: ProjectRef | None
    current: QuoteVersionView
    versions: tuple[VersionSummary, ...]
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class QuoteSummary:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    kind: str
    status: str
    display_status: str
    client_id: uuid.UUID
    client_name: str
    project: ProjectRef | None
    version_no: int
    title: str
    total: Decimal
    valid_until: date
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class QuotePage:
    items: list[QuoteSummary]
    next_cursor: str | None


@dataclass(frozen=True)
class QuotePdf:
    filename: str
    content: bytes


@dataclass(frozen=True)
class _PricedLine:
    item: ClientRateCardItem
    quantity: int
    revision_allowance: int | None
    target_video_id: uuid.UUID | None


@dataclass(frozen=True)
class _Priced:
    card: ClientRateCard
    title: str
    scope: str | None
    exclusions: str | None
    client_note: str | None
    discount_percent: int
    dp_percent: int
    delivery_due: date
    valid_until: date
    lines: tuple[_PricedLine, ...]
    totals: QuoteTotals


# ---------------------------------------------------------------------- payload hash
def quote_payload_hash(
    quote: ClientQuote,
    version: ClientQuoteVersion,
    lines: Sequence[ClientQuoteLine],
    profile: ClientDocumentProfile,
) -> str:
    """What the Owner approves: the version's lines, money and terms, and the bank account to be printed."""
    return payload_hash(
        {
            "quote_id": str(quote.id),
            "version_no": version.version_no,
            "kind": quote.kind,
            "client_id": str(quote.client_id),
            "client_project_id": None if quote.client_project_id is None else str(quote.client_project_id),
            "rate_card_version_id": str(version.rate_card_id),
            "lines": [
                {
                    "item_code": line.item_code,
                    "item_kind": line.item_kind,
                    "unit": line.unit,
                    "unit_price": rupiah_text(line.unit_price),
                    "quantity": line.quantity,
                    "line_total": rupiah_text(line.line_total),
                    "creates_video": line.creates_video,
                    "revision_allowance": line.revision_allowance,
                    "target_video_id": None if line.target_video_id is None else str(line.target_video_id),
                }
                for line in sorted(lines, key=lambda row: row.position)
            ],
            "discount_percent": version.discount_percent,
            "subtotal": rupiah_text(version.subtotal),
            "discount": rupiah_text(version.discount_amount),
            "total": rupiah_text(version.total),
            "dp_percent": version.dp_percent,
            "dp_amount": rupiah_text(version.dp_amount),
            "final_amount": rupiah_text(version.final_amount),
            "tax_mode": version.tax_mode,
            "title": version.title,
            "scope": version.scope,
            "exclusions": version.exclusions,
            "client_note": version.client_note,
            "delivery_due": version.delivery_due.isoformat(),
            "valid_until": version.valid_until.isoformat(),
            "profile_version_id": str(profile.id),
            "bank_name": profile.bank_name,
            "bank_account_number": profile.bank_account_number,
            "bank_account_holder": profile.bank_account_holder,
        }
    )


# ---------------------------------------------------------------------- reading helpers
async def _lines_of(
    session: AsyncSession, version_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[ClientQuoteLine]]:
    rows = (
        await session.execute(
            select(ClientQuoteLine)
            .where(ClientQuoteLine.version_id.in_(version_ids))
            .order_by(ClientQuoteLine.version_id, ClientQuoteLine.position)
        )
    ).scalars()
    grouped: dict[uuid.UUID, list[ClientQuoteLine]] = {version_id: [] for version_id in version_ids}
    for row in rows:
        grouped[row.version_id].append(row)
    return grouped


async def _project_refs(session: AsyncSession, quotes: Sequence[ClientQuote]) -> dict[uuid.UUID, ProjectRef]:
    """The project of each quote: an additional quote's own, a base quote's once it is accepted."""
    ids = {quote.client_project_id for quote in quotes if quote.client_project_id is not None}
    bases = [quote.id for quote in quotes if quote.kind == QuoteKind.BASE]
    rows = (
        await session.execute(
            select(ClientProject.id, ClientProject.code, ClientProject.base_quote_id).where(
                ClientProject.id.in_(ids) | ClientProject.base_quote_id.in_(bases)
            )
        )
    ).all()
    by_id = {row.id: ProjectRef(id=row.id, code=row.code) for row in rows}
    by_base = {row.base_quote_id: ProjectRef(id=row.id, code=row.code) for row in rows}
    refs: dict[uuid.UUID, ProjectRef] = {}
    for quote in quotes:
        ref = by_id.get(quote.client_project_id) if quote.client_project_id else by_base.get(quote.id)
        if ref is not None:
            refs[quote.id] = ref
    return refs


async def _client_names(session: AsyncSession, quotes: Sequence[ClientQuote]) -> dict[uuid.UUID, str]:
    rows = (
        await session.execute(
            select(Client.id, Client.display_name).where(Client.id.in_({quote.client_id for quote in quotes}))
        )
    ).all()
    return {row.id: row.display_name for row in rows}


def _video_count(lines: Sequence[ClientQuoteLine]) -> int:
    return sum(line.quantity for line in lines if line.creates_video)


async def quote_detail(session: AsyncSession, quote: ClientQuote, today: date) -> QuoteDetail:
    versions = builtins.list(
        (
            await session.execute(
                select(ClientQuoteVersion)
                .where(ClientQuoteVersion.quote_id == quote.id)
                .order_by(ClientQuoteVersion.version_no.desc())
            )
        ).scalars()
    )
    current = next(version for version in versions if version.id == quote.current_version_id)
    lines = (await _lines_of(session, [current.id]))[current.id]
    targets = {line.target_video_id for line in lines if line.target_video_id is not None}
    video_rows = await session.execute(
        select(ClientProjectVideo.id, ClientProjectVideo.code).where(ClientProjectVideo.id.in_(targets))
    )
    video_codes: dict[uuid.UUID, str] = {row.id: row.code for row in video_rows}
    card_number = (
        await session.execute(
            select(ClientRateCard.version_number).where(ClientRateCard.id == current.rate_card_id)
        )
    ).scalar_one()
    profile = (
        None if current.profile_id is None else await session.get(ClientDocumentProfile, current.profile_id)
    )
    people = {quote.created_by, current.created_by}
    people |= {user for user in (current.submitted_by, current.approved_by) if user is not None}
    names = await user_names(session, people)
    projects = await _project_refs(session, [quote])
    client_name = (await _client_names(session, [quote]))[quote.client_id]
    view = QuoteVersionView(
        id=current.id,
        version_no=current.version_no,
        state=current.state,
        rate_card_id=current.rate_card_id,
        rate_card_version_number=card_number,
        title=current.title,
        scope=current.scope,
        exclusions=current.exclusions,
        client_note=current.client_note,
        discount_percent=current.discount_percent,
        dp_percent=current.dp_percent,
        delivery_due=current.delivery_due,
        valid_until=current.valid_until,
        subtotal=current.subtotal,
        discount_amount=current.discount_amount,
        total=current.total,
        dp_amount=current.dp_amount,
        final_amount=current.final_amount,
        tax_mode=current.tax_mode,
        tax_amount=current.tax_amount,
        video_count=_video_count(lines),
        payload_hash=current.payload_hash,
        submitted_by_id=current.submitted_by,
        submitted_by_name=None if current.submitted_by is None else names.get(current.submitted_by, ""),
        submitted_at=current.submitted_at,
        approved_by_id=current.approved_by,
        approved_by_name=None if current.approved_by is None else names.get(current.approved_by, ""),
        approved_at=current.approved_at,
        has_pdf=current.pdf_file_id is not None,
        bank=(
            None
            if profile is None
            else BankView(
                bank_name=profile.bank_name,
                bank_account_number=profile.bank_account_number,
                bank_account_holder=profile.bank_account_holder,
            )
        ),
        lines=tuple(
            QuoteLineView(
                position=line.position,
                item_code=line.item_code,
                item_kind=line.item_kind,
                item_name=line.item_name,
                unit=line.unit,
                unit_price=line.unit_price,
                quantity=line.quantity,
                line_total=line.line_total,
                creates_video=line.creates_video,
                revision_allowance=line.revision_allowance,
                target_video_id=line.target_video_id,
                target_video_code=None
                if line.target_video_id is None
                else video_codes.get(line.target_video_id),
            )
            for line in lines
        ),
        created_by_id=current.created_by,
        created_by_name=names.get(current.created_by, ""),
        created_at=current.created_at,
    )
    return QuoteDetail(
        id=quote.id,
        business_unit_id=quote.business_unit_id,
        number=quote.number,
        kind=quote.kind,
        status=quote.status,
        display_status=shown_status(QuoteStatus(quote.status), current.valid_until, today),
        client_id=quote.client_id,
        client_name=client_name,
        project=projects.get(quote.id),
        current=view,
        versions=tuple(
            VersionSummary(
                version_no=version.version_no,
                state=version.state,
                total=version.total,
                submitted_at=version.submitted_at,
                approved_at=version.approved_at,
                has_pdf=version.pdf_file_id is not None,
            )
            for version in versions
        ),
        created_by_id=quote.created_by,
        created_by_name=names.get(quote.created_by, ""),
        created_at=quote.created_at,
        updated_at=quote.updated_at,
        version=quote.version,
    )


def quote_event(
    principal: Principal, quote: ClientQuote, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(quote.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=quote.business_unit_id,
        metadata=metadata,
    )


def _version_conflict() -> Conflict:
    return Conflict("The quote was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _expired() -> Conflict:
    return Conflict("The quote is past its validity: make a new version.", code="QUOTE_EXPIRED")


def _require_key(idempotency_key: str) -> None:
    if not IDEMPOTENCY_KEY.match(idempotency_key):
        raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])


def _not_in_future(on: date, today: date, field_name: str) -> None:
    if on > today:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code="in_the_future")])


# ---------------------------------------------------------------------- service
class QuoteService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ drafts
    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        kind: QuoteKind,
        client_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
        content: VersionInput,
        idempotency_key: str,
    ) -> QuoteDetail:
        _require_key(idempotency_key)
        session = uow.session
        action = "client.quote.create"
        project: ClientProject | None = None
        if kind is QuoteKind.ADDITIONAL:
            if client_project_id is None or client_id is not None:
                raise ValidationFailed(field_errors=[FieldError(field="client_project_id", code="required")])
            project = await self._editable(session, principal, ClientProject, client_project_id, action)
            client = await session.get(Client, project.client_id)
        else:
            if client_id is None or client_project_id is not None:
                raise ValidationFailed(field_errors=[FieldError(field="client_id", code="required")])
            client = await self._editable(session, principal, Client, client_id, action)
        if client is None:  # pragma: no cover - the project's foreign key keeps its client
            raise NotFound()
        fingerprint = payload_hash(
            {
                "kind": kind.value,
                "client_id": None if client_id is None else str(client_id),
                "client_project_id": None if client_project_id is None else str(client_project_id),
                "content": content.canonical(),
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        self._require_open(client, project)
        today = jakarta_today(self._clock)
        priced = await self._priced(session, client.business_unit_id, kind, project, content, today)
        now = self._clock.now()
        quote = ClientQuote(
            id=uuid.uuid4(),
            business_unit_id=client.business_unit_id,
            number=None,
            kind=kind.value,
            client_id=client.id,
            client_project_id=None if project is None else project.id,
            status=QuoteStatus.DRAFT.value,
            current_version_id=None,
            created_by=principal.user_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
            version=1,
        )
        try:
            async with session.begin_nested():
                session.add(quote)
                await session.flush()
        except IntegrityError:
            # A concurrent request with the same key committed first.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        version = await self._insert_version(session, principal, quote, 1, priced, now)
        quote.current_version_id = version.id
        await session.flush()
        self._transition(session, principal, quote, version, None, now)
        await session.flush()
        uow.record(quote_event(principal, quote, "client.quote.created", {"kind": quote.kind}))
        return await quote_detail(session, quote, today)

    async def save_draft(
        self,
        uow: UnitOfWork,
        principal: Principal,
        quote_id: uuid.UUID,
        content: VersionInput,
        *,
        expected_version: int,
    ) -> QuoteDetail:
        """Replace the draft version, or start the next version of a submitted quote."""
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.save")
        if quote.version != expected_version:
            raise _version_conflict()
        current_status = QuoteStatus(quote.status)
        if current_status is not QuoteStatus.DRAFT:
            require_new_version(current_status)
        client, project = await self._parties(session, quote)
        self._require_open(client, project)
        today = jakarta_today(self._clock)
        priced = await self._priced(
            session, quote.business_unit_id, QuoteKind(quote.kind), project, content, today
        )
        now = self._clock.now()
        current = await self._current(session, quote)
        if current_status is QuoteStatus.DRAFT:
            await session.execute(delete(ClientQuoteLine).where(ClientQuoteLine.version_id == current.id))
            self._fill(current, priced, now)
            await session.flush()
            self._insert_lines(session, current, priced)
            await session.flush()
        else:
            current.state = VersionState.SUPERSEDED.value
            current.updated_at = now
            await session.flush()  # one CURRENT version per quote: the old one steps down first
            version = await self._insert_version(
                session, principal, quote, current.version_no + 1, priced, now
            )
            quote.current_version_id = version.id
            quote.status = QuoteStatus.DRAFT.value
            self._transition(session, principal, quote, version, current_status, now)
            uow.record(
                quote_event(
                    principal,
                    quote,
                    "client.quote.revised",
                    {"version_no": version.version_no, "status_from": current_status.value},
                )
            )
        self._bump(quote, now)
        await session.flush()
        return await quote_detail(session, quote, today)

    # ------------------------------------------------------------------ submission and approval
    async def submit(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, *, expected_version: int
    ) -> QuoteDetail:
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.submit")
        if quote.version != expected_version:
            raise _version_conflict()
        current_status = QuoteStatus(quote.status)
        require_quote_transition(current_status, QuoteStatus.PENDING_APPROVAL)
        client, project = await self._parties(session, quote)
        self._require_open(client, project)
        version = await self._current(session, quote)
        card = await session.get(ClientRateCard, version.rate_card_id)
        if card is None or card.status != SettingsStatus.ACTIVE:
            raise Conflict(
                "The rate card of this draft is no longer active: save the draft again.",
                code="RATE_CARD_INACTIVE",
            )
        today = jakarta_today(self._clock)
        if version.valid_until < today:
            raise _expired()
        profile = await active_profile(session, quote.business_unit_id)
        if profile is None:
            raise Conflict("The unit has no active document profile.", code="DOCUMENT_PROFILE_MISSING")
        if quote.number is None:
            quote.number = await next_number(session, quote.business_unit_id, DocumentKind.PNW, today)
        lines = (await _lines_of(session, [version.id]))[version.id]
        now = self._clock.now()
        version.profile_id = profile.id
        version.payload_hash = quote_payload_hash(quote, version, lines, profile)
        version.submitted_by = principal.user_id
        version.submitted_at = now
        version.updated_at = now
        quote.status = QuoteStatus.PENDING_APPROVAL.value
        self._bump(quote, now)
        self._transition(session, principal, quote, version, current_status, now)
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.submitted",
                {
                    "number": quote.number,
                    "version_no": version.version_no,
                    "payload_hash": version.payload_hash,
                    "total": rupiah_text(version.total),
                },
            )
        )
        return await quote_detail(session, quote, today)

    async def approve(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, *, payload_hash: str
    ) -> QuoteDetail:
        """Permission (403) → status, validity (409) → another person (409 SELF_APPROVAL) → document profile
        (409) → step-up (401) → hash. Every refusal that a reload cannot cure comes before the MFA prompt."""
        action = "client.quote.approve"
        session = uow.session
        quote = await self._approvable(session, principal, quote_id, action)
        current_status = QuoteStatus(quote.status)
        require_quote_transition(current_status, QuoteStatus.APPROVED)
        version = await self._current(session, quote)
        today = jakarta_today(self._clock)
        if is_expired(current_status, version.valid_until, today):
            raise _expired()
        own = version.submitted_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Another approver approves your quote.", code="SELF_APPROVAL"),
                business_unit_id=quote.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(quote.id),
            )
        profile = await active_profile(session, quote.business_unit_id)
        if profile is None:
            raise Conflict("The unit has no active document profile.", code="DOCUMENT_PROFILE_MISSING")
        if profile.id != version.profile_id:
            raise Conflict(
                "The document profile (bank account) changed after submission: "
                "reject the quote or make a new version.",
                code="DOCUMENT_PROFILE_CHANGED",
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        lines = (await _lines_of(session, [version.id]))[version.id]
        recomputed = quote_payload_hash(quote, version, lines, profile)
        if payload_hash != recomputed or recomputed != version.payload_hash:
            raise Conflict(
                "What you reviewed is not what would be printed. Reload the quote.", code="QUOTE_CHANGED"
            )
        client = await session.get(Client, quote.client_id)
        if client is None or quote.number is None:  # pragma: no cover - foreign key and numbered check
            raise NotFound()
        document = _quote_document(quote.number, version, lines, profile, client, today)
        try:
            pdf = await asyncio.to_thread(render_quote, document)
        except DocumentTooLong:
            raise Conflict("The quote does not fit the PDF page limit.", code="DOCUMENT_TOO_LONG") from None
        now = self._clock.now()
        file = await self._store_pdf(session, principal, quote.business_unit_id, "QUOTE_PDF", pdf, now)
        version.approved_by = principal.user_id
        version.approved_at = now
        # When the session last proved MFA: within the step-up window (checked above).
        version.step_up_at = principal.session.auth_time
        version.pdf_file_id = file.id
        version.updated_at = now
        quote.status = QuoteStatus.APPROVED.value
        self._bump(quote, now)
        self._transition(session, principal, quote, version, current_status, now)
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.approved",
                {
                    "number": quote.number,
                    "version_no": version.version_no,
                    "payload_hash": version.payload_hash,
                    "pdf_sha256": file.sha256,
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        return await quote_detail(session, quote, today)

    async def reject(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, *, reason: str
    ) -> QuoteDetail:
        text = clean_reason(reason, max_length=REJECT_REASON_MAX)
        action = "client.quote.reject"
        session = uow.session
        quote = await self._approvable(session, principal, quote_id, action)
        current_status = QuoteStatus(quote.status)
        require_quote_transition(current_status, QuoteStatus.REJECTED)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        version = await self._current(session, quote)
        now = self._clock.now()
        quote.status = QuoteStatus.REJECTED.value
        self._bump(quote, now)
        self._transition(session, principal, quote, version, current_status, now, note=text)
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.rejected",
                {"number": quote.number, "version_no": version.version_no, "step_up": True},
            )
        )
        return await quote_detail(session, quote, jakarta_today(self._clock))

    async def withdraw(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, *, expected_version: int
    ) -> QuoteDetail:
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.withdraw")
        if quote.version != expected_version:
            raise _version_conflict()
        current_status = QuoteStatus(quote.status)
        require_quote_transition(current_status, QuoteStatus.WITHDRAWN)
        version = await self._current(session, quote)
        now = self._clock.now()
        quote.status = QuoteStatus.WITHDRAWN.value
        self._bump(quote, now)
        self._transition(session, principal, quote, version, current_status, now)
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.withdrawn",
                {
                    "number": quote.number,
                    "version_no": version.version_no,
                    "status_from": current_status.value,
                },
            )
        )
        return await quote_detail(session, quote, jakarta_today(self._clock))

    # ------------------------------------------------------------------ sending and the client's answer
    async def mark_sent(
        self,
        uow: UnitOfWork,
        principal: Principal,
        quote_id: uuid.UUID,
        *,
        expected_version: int,
        channel: Channel,
        sent_on: date | None = None,
    ) -> QuoteDetail:
        today = jakarta_today(self._clock)
        on = sent_on or today
        _not_in_future(on, today, "sent_on")
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.mark_sent")
        if quote.version != expected_version:
            raise _version_conflict()
        current_status = QuoteStatus(quote.status)
        require_quote_transition(current_status, QuoteStatus.SENT)
        version = await self._current(session, quote)
        if is_expired(current_status, version.valid_until, today):
            raise _expired()
        now = self._clock.now()
        quote.status = QuoteStatus.SENT.value
        self._bump(quote, now)
        self._transition(session, principal, quote, version, current_status, now, channel=channel, on=on)
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.sent",
                {"number": quote.number, "version_no": version.version_no, "channel": channel.value},
            )
        )
        return await quote_detail(session, quote, today)

    async def accept(
        self,
        uow: UnitOfWork,
        principal: Principal,
        quote_id: uuid.UUID,
        answer: Answer,
        *,
        idempotency_key: str,
    ) -> QuoteDetail:
        _require_key(idempotency_key)
        today = jakarta_today(self._clock)
        _not_in_future(answer.on, today, "accepted_on")
        note = clean_note(answer.note, max_length=ANSWER_NOTE_MAX)
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.accept")
        fingerprint = payload_hash(
            {
                "quote_id": str(quote.id),
                "action": "accept",
                "version_no": answer.version_no,
                "on": answer.on.isoformat(),
                "channel": answer.channel.value,
                "note": note,
                "proof_file_id": None if answer.proof_file_id is None else str(answer.proof_file_id),
            }
        )
        done = (
            await session.execute(
                select(ClientQuoteTransition).where(
                    ClientQuoteTransition.actor_id == principal.user_id,
                    ClientQuoteTransition.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if done is not None:
            if done.request_fingerprint != fingerprint or done.quote_id != quote.id:
                raise _key_reused()
            return await quote_detail(session, quote, today)
        current_status = QuoteStatus(quote.status)
        version = await self._answered_version(session, quote, answer, QuoteStatus.ACCEPTED)
        if is_expired(current_status, version.valid_until, today):
            raise _expired()
        await self._require_proof(session, quote, answer.proof_file_id)
        _, project = await self._parties(session, quote, lock_project=True)
        lines = (await _lines_of(session, [version.id]))[version.id]
        now = self._clock.now()
        created: ClientProject | None = None
        if project is None:
            created, videos = await create_from_base_quote(
                session, quote, version, lines, actor_id=principal.user_id, now=now
            )
        else:
            if project.lifecycle != ProjectLifecycle.OPEN:
                raise _project_not_open()
            videos = await apply_additional_quote(session, project, lines, now=now)
        quote.status = QuoteStatus.ACCEPTED.value
        self._bump(quote, now)
        self._transition(
            session,
            principal,
            quote,
            version,
            current_status,
            now,
            channel=answer.channel,
            on=answer.on,
            note=note,
            proof_file_id=answer.proof_file_id,
            key=idempotency_key,
            fingerprint=fingerprint,
        )
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.accepted",
                {
                    "number": quote.number,
                    "version_no": version.version_no,
                    "channel": answer.channel.value,
                    "proof": answer.proof_file_id is not None,
                    "videos_added": len(videos),
                },
            )
        )
        if created is not None:
            uow.record(
                AuditEvent(
                    action="client.project.created",
                    resource_type=PROJECT_RESOURCE_TYPE,
                    resource_id=str(created.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session.id,
                    business_unit_id=created.business_unit_id,
                    metadata={
                        "code": created.code,
                        "base_quote_id": str(quote.id),
                        "videos": len(videos),
                        "contract_total": rupiah_text(created.contract_total),
                    },
                )
            )
        return await quote_detail(session, quote, today)

    async def decline(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, answer: Answer
    ) -> QuoteDetail:
        today = jakarta_today(self._clock)
        _not_in_future(answer.on, today, "declined_on")
        note = clean_note(answer.note, max_length=ANSWER_NOTE_MAX)
        session = uow.session
        quote = await self._editable(session, principal, ClientQuote, quote_id, "client.quote.decline")
        current_status = QuoteStatus(quote.status)
        version = await self._answered_version(session, quote, answer, QuoteStatus.DECLINED)
        await self._require_proof(session, quote, answer.proof_file_id)
        now = self._clock.now()
        quote.status = QuoteStatus.DECLINED.value
        self._bump(quote, now)
        self._transition(
            session,
            principal,
            quote,
            version,
            current_status,
            now,
            channel=answer.channel,
            on=answer.on,
            note=note,
            proof_file_id=answer.proof_file_id,
        )
        await session.flush()
        uow.record(
            quote_event(
                principal,
                quote,
                "client.quote.declined",
                {"number": quote.number, "version_no": version.version_no, "channel": answer.channel.value},
            )
        )
        return await quote_detail(session, quote, today)

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        client_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
        status: QuoteStatus | None,
        limit: int,
        cursor: str | None,
    ) -> QuotePage:
        """Newest first (``created_at``, then id)."""
        session = uow.session
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_READ, business_unit_id, action="client.quote.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientQuote).where(ClientQuote.business_unit_id.in_(units))
        if client_id is not None:
            statement = statement.where(ClientQuote.client_id == client_id)
        if client_project_id is not None:
            statement = statement.where(ClientQuote.client_project_id == client_project_id)
        if status is not None:
            statement = statement.where(ClientQuote.status == status.value)
        if cursor:
            created_at, quote_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientQuote.created_at, ClientQuote.id) < tuple_(created_at, quote_id)
            )
        statement = statement.order_by(ClientQuote.created_at.desc(), ClientQuote.id.desc())
        quotes = builtins.list((await session.execute(statement.limit(limit + 1))).scalars())
        page = quotes[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(quotes) > limit else None
        current_ids = [quote.current_version_id for quote in page if quote.current_version_id is not None]
        versions = {
            version.id: version
            for version in (
                await session.execute(
                    select(ClientQuoteVersion).where(ClientQuoteVersion.id.in_(current_ids))
                )
            ).scalars()
        }
        projects = await _project_refs(session, page)
        names = await _client_names(session, page)
        today = jakarta_today(self._clock)
        items = []
        for quote in page:
            current = versions[quote.current_version_id] if quote.current_version_id else None
            if current is None:  # pragma: no cover - a quote is created with its first version
                continue
            items.append(
                QuoteSummary(
                    id=quote.id,
                    business_unit_id=quote.business_unit_id,
                    number=quote.number,
                    kind=quote.kind,
                    status=quote.status,
                    display_status=shown_status(QuoteStatus(quote.status), current.valid_until, today),
                    client_id=quote.client_id,
                    client_name=names.get(quote.client_id, ""),
                    project=projects.get(quote.id),
                    version_no=current.version_no,
                    title=current.title,
                    total=current.total,
                    valid_until=current.valid_until,
                    created_at=quote.created_at,
                    updated_at=quote.updated_at,
                )
            )
        return QuotePage(items=items, next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID) -> QuoteDetail:
        quote = await self._visible(uow.session, principal, quote_id, "client.quote.get")
        return await quote_detail(uow.session, quote, jakarta_today(self._clock))

    async def pdf(
        self, uow: UnitOfWork, principal: Principal, quote_id: uuid.UUID, *, version_no: int | None = None
    ) -> QuotePdf:
        """The approved PDF of the current version (or of ``version_no``); 404 when that version has none."""
        session = uow.session
        quote = await self._visible(session, principal, quote_id, "client.quote.pdf")
        statement = select(ClientQuoteVersion).where(ClientQuoteVersion.quote_id == quote.id)
        if version_no is None:
            statement = statement.where(ClientQuoteVersion.id == quote.current_version_id)
        else:
            statement = statement.where(ClientQuoteVersion.version_no == version_no)
        version = (await session.execute(statement)).scalar_one_or_none()
        if version is None or version.pdf_file_id is None or quote.number is None:
            raise NotFound()
        content = (
            await session.execute(
                select(ClientDocumentContent.content).where(
                    ClientDocumentContent.file_id == version.pdf_file_id,
                    ClientDocumentContent.business_unit_id == quote.business_unit_id,
                )
            )
        ).scalar_one_or_none()
        if content is None:  # pragma: no cover - written with the version's approval
            raise NotFound()
        return QuotePdf(
            filename=f"{quote.number.replace('/', '-')}-v{version.version_no}.pdf", content=content
        )

    # ------------------------------------------------------------------ helpers
    async def _visible(
        self, session: AsyncSession, principal: Principal, quote_id: uuid.UUID, action: str
    ) -> ClientQuote:
        return await visible(
            session,
            principal,
            ClientQuote,
            quote_id,
            Permission.CLIENTS_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _editable[Row: (Client, ClientProject, ClientQuote)](
        self, session: AsyncSession, principal: Principal, model: type[Row], record_id: uuid.UUID, action: str
    ) -> Row:
        return await changeable(
            session,
            principal,
            model,
            record_id,
            Permission.CLIENTS_QUOTES_EDIT,
            resource_type=_RESOURCE_TYPES[model],
            authorizer=self._authorizer,
            action=action,
        )

    async def _approvable(
        self, session: AsyncSession, principal: Principal, quote_id: uuid.UUID, action: str
    ) -> ClientQuote:
        quote = await visible(
            session,
            principal,
            ClientQuote,
            quote_id,
            Permission.CLIENTS_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            quote,
            Permission.CLIENTS_QUOTES_APPROVE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        return quote

    async def _replay(
        self, session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> QuoteDetail | None:
        existing = (
            await session.execute(
                select(ClientQuote)
                .where(
                    ClientQuote.created_by == principal.user_id,
                    ClientQuote.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return await quote_detail(session, existing, jakarta_today(self._clock))

    @staticmethod
    async def _parties(
        session: AsyncSession, quote: ClientQuote, *, lock_project: bool = False
    ) -> tuple[Client, ClientProject | None]:
        client = await session.get(Client, quote.client_id)
        if client is None:  # pragma: no cover - the quote's foreign key keeps its client
            raise NotFound()
        if quote.client_project_id is None:
            return client, None
        statement = select(ClientProject).where(ClientProject.id == quote.client_project_id)
        if lock_project:
            # One accepted additional quote at a time per project: the video sequence is read, then extended.
            statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
        project = (await session.execute(statement)).scalar_one()
        return client, project

    @staticmethod
    def _require_open(client: Client, project: ClientProject | None) -> None:
        if project is not None:
            if project.lifecycle != ProjectLifecycle.OPEN:
                raise _project_not_open()
        elif client.status != ClientStatus.ACTIVE:
            raise Conflict("The client is archived.", code="CLIENT_ARCHIVED")

    @staticmethod
    async def _current(session: AsyncSession, quote: ClientQuote) -> ClientQuoteVersion:
        version = (
            await session.execute(
                select(ClientQuoteVersion)
                .where(ClientQuoteVersion.id == quote.current_version_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return version

    async def _answered_version(
        self, session: AsyncSession, quote: ClientQuote, answer: Answer, target: QuoteStatus
    ) -> ClientQuoteVersion:
        """The current version when it is the one the client answered and it was sent."""
        require_quote_transition(QuoteStatus(quote.status), target)
        version = await self._current(session, quote)
        if version.version_no != answer.version_no:
            raise Conflict(
                f"Version {answer.version_no} is not the version that was sent.",
                code="INVALID_QUOTE_TRANSITION",
            )
        return version

    @staticmethod
    async def _require_proof(
        session: AsyncSession, quote: ClientQuote, proof_file_id: uuid.UUID | None
    ) -> None:
        """A proof of the quote's unit uploaded as an acceptance proof; it may still be scanned."""
        if proof_file_id is None:
            return
        proof = (
            await session.execute(
                select(ClientDocumentFile).where(
                    ClientDocumentFile.id == proof_file_id,
                    ClientDocumentFile.business_unit_id == quote.business_unit_id,
                    ClientDocumentFile.purpose == "ACCEPTANCE_PROOF",
                )
            )
        ).scalar_one_or_none()
        if proof is None:
            raise NotFound()
        if proof.scan_status == "INFECTED":
            raise Conflict("The proof failed the malware scan.", code="PROOF_NOT_CLEAN")

    async def _priced(
        self,
        session: AsyncSession,
        business_unit_id: uuid.UUID,
        kind: QuoteKind,
        project: ClientProject | None,
        content: VersionInput,
        today: date,
    ) -> _Priced:
        """The version as the backend prices it from the active rate card: 400 for bad input (every field
        named at once), 404 for a target video outside the project, 409 for a discount above the policy."""
        text = clean_quote_text(
            title=content.title,
            scope=content.scope,
            exclusions=content.exclusions,
            client_note=content.client_note,
        )
        if not content.lines:
            raise ValidationFailed(field_errors=[FieldError(field="lines", code="empty")])
        if len(content.lines) > MAX_LINES:
            raise ValidationFailed(field_errors=[FieldError(field="lines", code="too_many_lines")])
        card = await active_rate_card(session, business_unit_id)
        if card is None:
            raise Conflict("The unit has no active rate card.", code="RATE_CARD_INACTIVE")
        items = {
            item.code: item
            for item in (
                await session.execute(
                    select(ClientRateCardItem).where(ClientRateCardItem.rate_card_id == card.id)
                )
            ).scalars()
        }
        errors: list[FieldError] = []
        lines: list[_PricedLine] = []
        for index, line in enumerate(content.lines):
            prefix = f"lines[{index}]"
            item = items.get(line.item_code)
            if item is None:
                errors.append(FieldError(field=f"{prefix}.item_code", code="unknown"))
                continue
            if not 1 <= line.quantity <= MAX_QUANTITY:
                errors.append(FieldError(field=f"{prefix}.quantity", code="out_of_range"))
            allowance: int | None = None
            if item.creates_video:
                allowance = (
                    item.revision_allowance if line.revision_allowance is None else line.revision_allowance
                )
                if allowance is None or not 0 <= allowance <= MAX_REVISION_ALLOWANCE:
                    errors.append(FieldError(field=f"{prefix}.revision_allowance", code="out_of_range"))
            elif line.revision_allowance is not None:
                errors.append(FieldError(field=f"{prefix}.revision_allowance", code="not_allowed"))
            if item.unit == LineUnit.PER_REVISION:
                if kind is QuoteKind.BASE:
                    # Extra revisions of a base quote go on its video lines' allowance.
                    errors.append(FieldError(field=f"{prefix}.item_code", code="needs_project"))
                elif line.target_video_id is None:
                    errors.append(FieldError(field=f"{prefix}.target_video_id", code="required"))
            elif line.target_video_id is not None:
                errors.append(FieldError(field=f"{prefix}.target_video_id", code="not_allowed"))
            lines.append(_PricedLine(item, line.quantity, allowance, line.target_video_id))
        videos = sum(line.quantity for line in lines if line.item.creates_video)
        if not errors:
            if kind is QuoteKind.BASE and videos == 0:
                errors.append(FieldError(field="lines", code="no_video"))
            elif videos > MAX_QUOTE_VIDEOS:
                errors.append(FieldError(field="lines", code="too_many_videos"))
        if kind is QuoteKind.ADDITIONAL:
            # An additional quote is paid by one invoice of its total (section 5.4): no DP.
            if content.dp_percent not in (None, 0):
                errors.append(FieldError(field="dp_percent", code="not_allowed"))
            dp_percent = 0
        else:
            dp_percent = card.default_dp_percent if content.dp_percent is None else content.dp_percent
            if not 0 <= dp_percent <= 100 or dp_percent % 5:
                errors.append(FieldError(field="dp_percent", code="bad_percent"))
        if content.discount_percent < 0:
            errors.append(FieldError(field="discount_percent", code="out_of_range"))
        valid_until = content.valid_until or today + timedelta(days=VALIDITY_DAYS)
        if valid_until < today:
            errors.append(FieldError(field="valid_until", code="in_the_past"))
        elif valid_until > today + timedelta(days=MAX_VALIDITY_DAYS):
            errors.append(FieldError(field="valid_until", code="too_far"))
        if content.delivery_due < today:
            errors.append(FieldError(field="delivery_due", code="in_the_past"))
        if errors:
            raise ValidationFailed(field_errors=errors)
        targets = {line.target_video_id for line in lines if line.target_video_id is not None}
        if targets and project is not None:
            found = (
                await session.execute(
                    select(func.count()).where(
                        ClientProjectVideo.id.in_(targets), ClientProjectVideo.client_project_id == project.id
                    )
                )
            ).scalar_one()
            if found != len(targets):
                raise NotFound()
        if content.discount_percent > card.max_discount_percent:
            raise Conflict(
                f"The discount is above the rate card's {card.max_discount_percent} %.",
                code="DISCOUNT_ABOVE_POLICY",
            )
        try:
            totals = price_quote(
                [(line.item.unit_price, line.quantity) for line in lines],
                discount_percent=content.discount_percent,
                dp_percent=dp_percent,
                max_discount_percent=card.max_discount_percent,
            )
        except PricingRejected as rejected:
            raise ValidationFailed(
                field_errors=[FieldError(field="lines", code=rejected.code.lower())]
            ) from None
        return _Priced(
            card=card,
            title=text.title,
            scope=text.scope,
            exclusions=text.exclusions,
            client_note=text.client_note,
            discount_percent=content.discount_percent,
            dp_percent=dp_percent,
            delivery_due=content.delivery_due,
            valid_until=valid_until,
            lines=tuple(lines),
            totals=totals,
        )

    @staticmethod
    def _fill(version: ClientQuoteVersion, priced: _Priced, now: datetime) -> None:
        totals = priced.totals
        version.rate_card_id = priced.card.id
        version.title = priced.title
        version.scope = priced.scope
        version.exclusions = priced.exclusions
        version.client_note = priced.client_note
        version.discount_percent = priced.discount_percent
        version.dp_percent = priced.dp_percent
        version.delivery_due = priced.delivery_due
        version.valid_until = priced.valid_until
        version.subtotal = totals.subtotal
        version.discount_amount = totals.discount
        version.total = totals.total
        version.dp_amount = totals.dp_amount
        version.final_amount = totals.final_amount
        version.tax_mode = totals.tax_mode
        version.tax_amount = totals.tax_amount
        version.updated_at = now

    async def _insert_version(
        self,
        session: AsyncSession,
        principal: Principal,
        quote: ClientQuote,
        version_no: int,
        priced: _Priced,
        now: datetime,
    ) -> ClientQuoteVersion:
        version = ClientQuoteVersion(
            id=uuid.uuid4(),
            business_unit_id=quote.business_unit_id,
            quote_id=quote.id,
            version_no=version_no,
            state=VersionState.CURRENT.value,
            profile_id=None,
            currency_code="IDR",
            payload_hash=None,
            submitted_by=None,
            submitted_at=None,
            approved_by=None,
            approved_at=None,
            step_up_at=None,
            pdf_file_id=None,
            created_by=principal.user_id,
            created_at=now,
        )
        self._fill(version, priced, now)
        session.add(version)
        await session.flush()
        self._insert_lines(session, version, priced)
        await session.flush()
        return version

    @staticmethod
    def _insert_lines(session: AsyncSession, version: ClientQuoteVersion, priced: _Priced) -> None:
        session.add_all(
            ClientQuoteLine(
                id=uuid.uuid4(),
                business_unit_id=version.business_unit_id,
                version_id=version.id,
                position=position,
                rate_card_item_id=line.item.id,
                item_code=line.item.code,
                item_kind=line.item.kind,
                item_name=line.item.name,
                unit=line.item.unit,
                unit_price=line.item.unit_price,
                quantity=line.quantity,
                line_total=line.item.unit_price * line.quantity,
                currency_code="IDR",
                creates_video=line.item.creates_video,
                revision_allowance=line.revision_allowance,
                target_video_id=line.target_video_id,
            )
            for position, line in enumerate(priced.lines, start=1)
        )

    async def _store_pdf(
        self,
        session: AsyncSession,
        principal: Principal,
        business_unit_id: uuid.UUID,
        purpose: str,
        content: bytes,
        now: datetime,
    ) -> ClientDocumentFile:
        file = ClientDocumentFile(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            purpose=purpose,
            storage_key=None,
            mime_type="application/pdf",
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            scan_status="CLEAN",  # made here from stored data, never uploaded
            scanned_at=now,
            uploaded_by=principal.user_id,
            idempotency_key=None,
            request_fingerprint=None,
            created_at=now,
            updated_at=now,
        )
        session.add(file)
        await session.flush()
        session.add(
            ClientDocumentContent(
                file_id=file.id, business_unit_id=business_unit_id, content=content, created_at=now
            )
        )
        await session.flush()
        return file

    @staticmethod
    def _bump(quote: ClientQuote, now: datetime) -> None:
        quote.version += 1
        quote.updated_at = now

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        quote: ClientQuote,
        version: ClientQuoteVersion,
        current: QuoteStatus | None,
        now: datetime,
        *,
        channel: Channel | None = None,
        on: date | None = None,
        note: str | None = None,
        proof_file_id: uuid.UUID | None = None,
        key: str | None = None,
        fingerprint: str | None = None,
    ) -> None:
        session.add(
            ClientQuoteTransition(
                id=uuid.uuid4(),
                business_unit_id=quote.business_unit_id,
                quote_id=quote.id,
                version_id=version.id,
                from_status=None if current is None else current.value,
                to_status=quote.status,
                actor_id=principal.user_id,
                channel=None if channel is None else channel.value,
                occurred_on=on,
                note=note,
                proof_file_id=proof_file_id,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                created_at=now,
            )
        )


_RESOURCE_TYPES: dict[type[Any], str] = {
    Client: "client",
    ClientProject: PROJECT_RESOURCE_TYPE,
    ClientQuote: RESOURCE_TYPE,
}


def _project_not_open() -> Conflict:
    return Conflict("The client project is no longer open.", code="PROJECT_NOT_OPEN")


def _quote_document(
    number: str,
    version: ClientQuoteVersion,
    lines: Sequence[ClientQuoteLine],
    profile: ClientDocumentProfile,
    client: Client,
    today: date,
) -> QuoteDocument:
    return QuoteDocument(
        number=number,
        version_number=version.version_no,
        issued_on=today,
        valid_until=version.valid_until,
        delivery_due=version.delivery_due,
        issuer=Issuer(
            business_name=profile.business_name,
            address=profile.address,
            phone=profile.phone,
            email=profile.email,
            npwp=profile.npwp,
        ),
        bank=BankAccount(
            bank_name=profile.bank_name,
            account_number=profile.bank_account_number,
            account_holder=profile.bank_account_holder,
        ),
        client_name=client.display_name,
        client_contact=client.contact_name,
        title=version.title,
        scope=version.scope,
        exclusions=version.exclusions,
        client_note=version.client_note,
        lines=tuple(
            DocumentLine(
                name=line.item_name,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.line_total,
                revision_allowance=line.revision_allowance,
            )
            for line in sorted(lines, key=lambda row: row.position)
        ),
        subtotal=version.subtotal,
        discount_percent=version.discount_percent,
        discount=version.discount_amount,
        total=version.total,
        dp_percent=version.dp_percent,
        dp_amount=version.dp_amount,
        final_amount=version.final_amount,
    )
