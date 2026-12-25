"""Royalty mappings and imports (docs/phase-3/DESIGN.md section 5.8).

* A person with ``stock.royalties.import`` maps a marketplace report's columns (versioned by name: the same
  name saves a new version, older imports keep theirs), uploads a CSV with a mapping, or types up to 50
  lines by hand. Either becomes an import in ``PREVIEW`` with every line stored: ``OK``, ``ERROR`` (with its
  code), ``SKIPPED`` (a summary row) or ``DUPLICATE`` (already posted, see ``posting``). The file is kept
  with its import, never served back; the same file while another import of it is live is 409
  ``DUPLICATE_FILE``.
* The importer requests posting: no ``ERROR`` line (``IMPORT_HAS_ERRORS``) and at least one ``OK`` line
  (``NOTHING_TO_POST``); duplicates are re-checked, the counts and per-currency totals are computed in SQL
  and sealed by the approval hash.
* Someone else with ``stock.royalties.approve`` (the importer only when they are the global Owner:
  ``SELF_APPROVAL``) approves with a fresh MFA step-up and the hash their screen showed (``PAYLOAD_CHANGED``).
  Under the unit-and-marketplace posting lock the duplicates are checked again (``DUPLICATES_CHANGED``: the
  import stays ``PENDING_APPROVAL``; the approver rejects it to preview and the next posting request recounts
  them), then the import is ``POSTED`` and its lines matched.
  The approver may instead reject it back to ``PREVIEW`` with a note.
* ``PREVIEW`` and ``PENDING_APPROVAL`` imports can be discarded: the file is dropped at once, its SHA-256
  stays. A posted import is voided by someone else, as it was posted (approve permission, not the importer
  unless the global Owner: ``SELF_APPROVAL``, step-up, reason); its lines stay and leave the reports.
* A person with the import permission matches a posted ``OK`` line to an accepted (or removed) submission
  of the same marketplace by hand (``MANUAL``); every match is audited with the one it replaced.

Untrusted text (filenames, header names, notes, reasons, line text) is stored as written after the stock text
rules; audit events carry ids, statuses, counts and hashes, never that text.
"""

from __future__ import annotations

import builtins
import dataclasses
import hashlib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import insert, select, text, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, decode_number_cursor, encode_cursor, encode_number_cursor
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.stock.royalties.mapping import (
    DateFormat,
    MappingInvalid,
    MappingSpec,
    RoyaltyField,
    validate_mapping,
)
from app.domains.stock.royalties.parser import (
    AmountRejected,
    ParsedRow,
    RoyaltyFileRejected,
    parse_amount,
    parse_csv,
    read_header,
    with_line_hashes,
)
from app.domains.stock.royalties.posting import (
    MATCHABLE_SUBMISSIONS,
    DependentDuplicates,
    ImportKind,
    ImportStatus,
    MatchStatus,
    ParseStatus,
    approval_hash,
    dependent_duplicates,
    duplicates_changed,
    line_counts,
    line_totals,
    lock_postings,
    mark_duplicates,
    match_lines,
    overlapping_lines,
    require_import_transition,
)
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.submissions import Person
from app.domains.stock.text import TextRejected, clean_line, clean_note
from app.domains.stock.units import changeable_stock_row, require_stock_unit, visible_stock_row
from app.infrastructure.models import RoyaltyImport, RoyaltyLine, RoyaltyMapping, StockSubmission

log = get_logger(__name__)

MAPPING_RESOURCE = "royalty_mapping"
IMPORT_RESOURCE = "royalty_import"
LINE_RESOURCE = "royalty_line"
MAX_MANUAL_LINES = 50
MAX_PAGE_SIZE = 100
MAX_LINE_PAGE = 500
MAPPING_NAME_MAX = 100
COLUMN_NAME_MAX = 200
FILENAME_MAX = 100
MAX_MAPPING_VERSIONS = 10_000
REJECTION_NOTE_MAX = 1000
VOID_REASON_MAX = 500
# Lengths of the royalty_lines text columns (migration 0005), for lines typed by hand.
_MANUAL_TEXT = (
    ("external_asset_id", 200),
    ("filename", 255),
    ("transaction_ref", 200),
    ("license_type", 200),
    ("title", 2_000),
)
_MANUAL_AMOUNTS = ("gross_amount", "withholding_amount", "net_amount")


# ---------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class MappingIn:
    business_unit_id: uuid.UUID
    platform_key: PlatformKey
    name: str
    spec: MappingSpec


@dataclass(frozen=True)
class ManualLineIn:
    period_date: date
    currency: str
    external_asset_id: str | None = None
    filename: str | None = None
    gross_amount: str | None = None
    withholding_amount: str | None = None
    net_amount: str | None = None
    units: int | None = None
    transaction_ref: str | None = None
    license_type: str | None = None
    title: str | None = None


@dataclass(frozen=True)
class ManualIn:
    business_unit_id: uuid.UUID
    platform_key: PlatformKey
    lines: tuple[ManualLineIn, ...]

    def fingerprint(self) -> str:
        return payload_hash(
            {
                "kind": ImportKind.MANUAL.value,
                "business_unit_id": str(self.business_unit_id),
                "platform_key": self.platform_key.value,
                "lines": [
                    {**dataclasses.asdict(entry), "period_date": entry.period_date.isoformat()}
                    for entry in self.lines
                ],
            }
        )


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class MappingView:
    mapping: RoyaltyMapping
    created_by: Person


@dataclass(frozen=True)
class MappingRef:
    id: uuid.UUID
    name: str
    version_number: int


@dataclass(frozen=True)
class ImportView:
    royalty_import: RoyaltyImport
    mapping: MappingRef | None
    people: Mapping[uuid.UUID, Person] = field(default_factory=dict)
    replayed: bool = False
    # Only for one posted import read on its own: what a void would leave counted nowhere (None elsewhere).
    dependent_duplicates: tuple[DependentDuplicates, ...] | None = None
    # Only for one import in preview or waiting for approval, read on its own (None elsewhere).
    overlapping_lines: int | None = None

    def person(self, user_id: uuid.UUID | None) -> Person | None:
        return None if user_id is None else self.people.get(user_id)


@dataclass(frozen=True)
class ImportPage:
    items: list[ImportView]
    next_cursor: str | None


@dataclass(frozen=True)
class LinePage:
    items: list[RoyaltyLine]
    next_cursor: str | None


async def import_views(
    session: AsyncSession, rows: Sequence[RoyaltyImport], *, replayed: bool = False
) -> list[ImportView]:
    user_ids = {
        user_id
        for row in rows
        for user_id in (
            row.created_by,
            row.requested_by,
            row.approved_by,
            row.rejected_by,
            row.voided_by,
            row.discarded_by,
        )
        if user_id is not None
    }
    names = await user_names(session, user_ids)
    people = {user_id: Person(user_id, name) for user_id, name in names.items()}
    mapping_ids = {row.mapping_id for row in rows if row.mapping_id is not None}
    mappings: dict[uuid.UUID, MappingRef] = {}
    if mapping_ids:
        found = await session.execute(
            select(RoyaltyMapping.id, RoyaltyMapping.name, RoyaltyMapping.version_number).where(
                RoyaltyMapping.id.in_(mapping_ids)
            )
        )
        mappings = {row.id: MappingRef(row.id, row.name, row.version_number) for row in found}
    return [
        ImportView(
            royalty_import=row,
            mapping=None if row.mapping_id is None else mappings.get(row.mapping_id),
            people=people,
            replayed=replayed,
        )
        for row in rows
    ]


async def _mapping_views(session: AsyncSession, rows: Sequence[RoyaltyMapping]) -> list[MappingView]:
    names = await user_names(session, {row.created_by for row in rows})
    return [
        MappingView(mapping=row, created_by=Person(row.created_by, names.get(row.created_by, "")))
        for row in rows
    ]


def spec_of(mapping: RoyaltyMapping) -> MappingSpec:
    return MappingSpec(
        columns={RoyaltyField(name): column for name, column in mapping.columns.items()},
        fixed_currency=mapping.fixed_currency,
        date_format=DateFormat(mapping.date_format),
        decimal_separator=mapping.decimal_separator,  # type: ignore[arg-type]
        delimiter=mapping.delimiter,  # type: ignore[arg-type]
    )


def _mapping_field(name: str) -> str:
    return name if name == "fixed_currency" else f"columns.{name}"


def _note(value: str | None, field_name: str, max_length: int) -> str:
    try:
        cleaned = clean_note(value, max_length=max_length)
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code=exc.code)]) from None
    if cleaned is None:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code="EMPTY")])
    return cleaned


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _duplicate_file() -> Conflict:
    return Conflict(
        "This file is already imported for this marketplace: discard or void that import first.",
        code="DUPLICATE_FILE",
    )


def _event(
    principal: Principal,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    metadata: dict[str, Any],
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=business_unit_id,
        metadata=metadata,
    )


def _import_event(
    principal: Principal, royalty_import: RoyaltyImport, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return _event(
        principal,
        action,
        IMPORT_RESOURCE,
        royalty_import.id,
        royalty_import.business_unit_id,
        {"platform_key": royalty_import.platform_key, "kind": royalty_import.kind, **metadata},
    )


# ---------------------------------------------------------------------- service
class RoyaltyService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ mappings
    async def create_mapping(self, uow: UnitOfWork, principal: Principal, new: MappingIn) -> MappingView:
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_IMPORT, new.business_unit_id, action="stock.royalty.mapping"
        )
        await require_stock_unit(session, new.business_unit_id)
        errors: list[FieldError] = []
        name = ""
        try:
            name = clean_line(new.name, max_length=MAPPING_NAME_MAX)
        except TextRejected as exc:
            errors.append(FieldError(field="name", code=exc.code))
        columns: dict[RoyaltyField, str] = {}
        for royalty_field, column in new.spec.columns.items():
            try:
                columns[royalty_field] = clean_line(column, max_length=COLUMN_NAME_MAX)
            except TextRejected as exc:
                errors.append(FieldError(field=f"columns.{royalty_field.value}", code=exc.code))
        if errors:
            raise ValidationFailed(field_errors=errors)
        spec = dataclasses.replace(new.spec, columns=columns)
        try:
            validate_mapping(spec, sorted(set(columns.values())))
        except MappingInvalid as invalid:
            raise ValidationFailed(
                field_errors=[FieldError(field=_mapping_field(invalid.field), code=invalid.code)]
            ) from None
        # Versions of one name are numbered one at a time.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"royalty-mapping:{new.business_unit_id}:{new.platform_key.value}:{name}"},
        )
        latest = await session.scalar(
            select(RoyaltyMapping.version_number)
            .where(
                RoyaltyMapping.business_unit_id == new.business_unit_id,
                RoyaltyMapping.platform_key == new.platform_key.value,
                RoyaltyMapping.name == name,
            )
            .order_by(RoyaltyMapping.version_number.desc())
            .limit(1)
        )
        version_number = (latest or 0) + 1
        if version_number > MAX_MAPPING_VERSIONS:
            raise Conflict(
                "This mapping has too many versions: save it under a new name.", code="TOO_MANY_VERSIONS"
            )
        mapping = RoyaltyMapping(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            platform_key=new.platform_key.value,
            name=name,
            version_number=version_number,
            columns={royalty_field.value: column for royalty_field, column in columns.items()},
            fixed_currency=spec.fixed_currency,
            date_format=spec.date_format.value,
            decimal_separator=spec.decimal_separator,
            delimiter=spec.delimiter,
            created_by=principal.user_id,
            created_at=self._clock.now(),
        )
        session.add(mapping)
        await session.flush()
        uow.record(
            _event(
                principal,
                "stock.royalty.mapping_created",
                MAPPING_RESOURCE,
                mapping.id,
                mapping.business_unit_id,
                {
                    "platform_key": mapping.platform_key,
                    "version_number": version_number,
                    "fields": sorted(mapping.columns),
                },
            )
        )
        return (await _mapping_views(session, [mapping]))[0]

    async def list_mappings(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        platform_key: PlatformKey | None,
    ) -> list[MappingView]:
        """Every version, by name then newest version first."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_READ, business_unit_id, action="stock.royalty.mapping_list"
        )
        statement = select(RoyaltyMapping).where(RoyaltyMapping.business_unit_id.in_(units))
        if platform_key is not None:
            statement = statement.where(RoyaltyMapping.platform_key == platform_key.value)
        statement = statement.order_by(
            RoyaltyMapping.platform_key, RoyaltyMapping.name, RoyaltyMapping.version_number.desc()
        )
        rows = builtins.list((await uow.session.execute(statement.limit(1000))).scalars())
        return await _mapping_views(uow.session, rows)

    async def header(self, principal: Principal, data: bytes, delimiter: str) -> list[str]:
        """The header row of a report, for the mapping editor. Nothing is stored."""
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_IMPORT, None, action="stock.royalty.header"
        )
        try:
            return read_header(data, delimiter)
        except RoyaltyFileRejected as rejected:
            raise ValidationFailed(field_errors=[FieldError(field="file", code=rejected.code)]) from None

    # ------------------------------------------------------------------ imports
    async def import_csv(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        platform_key: PlatformKey,
        mapping_id: uuid.UUID,
        data: bytes,
        filename: str | None,
        idempotency_key: str,
    ) -> ImportView:
        self._check_key(idempotency_key)
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_IMPORT, business_unit_id, action="stock.royalty.import"
        )
        await require_stock_unit(session, business_unit_id)
        name = None
        if filename is not None and filename.strip():
            try:
                name = clean_line(filename, max_length=FILENAME_MAX)
            except TextRejected as exc:
                raise ValidationFailed(field_errors=[FieldError(field="filename", code=exc.code)]) from None
        file_sha256 = hashlib.sha256(data).hexdigest()
        fingerprint = payload_hash(
            {
                "kind": ImportKind.CSV.value,
                "business_unit_id": str(business_unit_id),
                "platform_key": platform_key.value,
                "mapping_id": str(mapping_id),
                "filename": name,
                "file_sha256": file_sha256,
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        mapping = await session.scalar(
            select(RoyaltyMapping).where(
                RoyaltyMapping.id == mapping_id, RoyaltyMapping.business_unit_id == business_unit_id
            )
        )
        if mapping is None:
            raise NotFound()
        if mapping.platform_key != platform_key.value:
            raise Conflict("This mapping is for another marketplace.", code="PLATFORM_MISMATCH")
        if await self._live_file(session, business_unit_id, platform_key, file_sha256):
            raise _duplicate_file()
        try:
            parsed = parse_csv(data, spec_of(mapping))
        except RoyaltyFileRejected as rejected:
            raise ValidationFailed(field_errors=[FieldError(field="file", code=rejected.code)]) from None
        except MappingInvalid as invalid:
            raise Conflict(
                "The mapping does not fit this file's header: choose or save another mapping.",
                code="MAPPING_MISMATCH",
                field_errors=[FieldError(field=_mapping_field(invalid.field), code=invalid.code)],
            ) from None
        royalty_import = self._new_import(
            principal,
            business_unit_id=business_unit_id,
            platform_key=platform_key,
            kind=ImportKind.CSV,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        royalty_import.mapping_id = mapping.id
        royalty_import.file_sha256 = file_sha256
        royalty_import.file_bytes = data
        royalty_import.original_filename = name
        stored = await self._store(session, principal, royalty_import, idempotency_key, fingerprint)
        if stored is not None:
            return stored
        await self._preview(uow, principal, royalty_import, parsed.rows, {"mapping_id": str(mapping.id)})
        return (await import_views(session, [royalty_import]))[0]

    async def import_manual(
        self, uow: UnitOfWork, principal: Principal, new: ManualIn, *, idempotency_key: str
    ) -> ImportView:
        self._check_key(idempotency_key)
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_IMPORT, new.business_unit_id, action="stock.royalty.import"
        )
        await require_stock_unit(session, new.business_unit_id)
        fingerprint = new.fingerprint()
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        rows = _manual_rows(new.lines)
        royalty_import = self._new_import(
            principal,
            business_unit_id=new.business_unit_id,
            platform_key=new.platform_key,
            kind=ImportKind.MANUAL,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        stored = await self._store(session, principal, royalty_import, idempotency_key, fingerprint)
        if stored is not None:
            return stored
        await self._preview(uow, principal, royalty_import, rows, {})
        return (await import_views(session, [royalty_import]))[0]

    # ------------------------------------------------------------------ posting
    async def request_posting(
        self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID
    ) -> ImportView:
        session = uow.session
        royalty_import = await self._changeable(
            session, principal, import_id, Permission.STOCK_ROYALTIES_IMPORT, "stock.royalty.request_posting"
        )
        current = ImportStatus(royalty_import.status)
        require_import_transition(current, ImportStatus.PENDING_APPROVAL)
        await mark_duplicates(session, royalty_import)
        counts = await line_counts(session, royalty_import.id)
        if counts[ParseStatus.ERROR.value]:
            raise Conflict(
                "Some lines have errors: fix the file and import it again, or discard this import.",
                code="IMPORT_HAS_ERRORS",
            )
        if not counts[ParseStatus.OK.value]:
            raise Conflict("No line is left to post.", code="NOTHING_TO_POST")
        totals = await line_totals(session, royalty_import.id)
        now = self._clock.now()
        royalty_import.status = ImportStatus.PENDING_APPROVAL.value
        royalty_import.line_counts = counts
        royalty_import.totals = totals
        royalty_import.approval_hash = approval_hash(
            royalty_import.id, royalty_import.file_sha256, counts, totals
        )
        royalty_import.requested_by = principal.user_id
        royalty_import.requested_at = now
        self._bump(royalty_import, now)
        await session.flush()
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.posting_requested",
                {
                    "status_from": current.value,
                    "status_to": royalty_import.status,
                    "approval_hash": royalty_import.approval_hash,
                    "line_counts": counts,
                    "currencies": sorted(totals),
                },
            )
        )
        return (await import_views(session, [royalty_import]))[0]

    async def approve_posting(
        self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID, *, approval_hash_seen: str
    ) -> ImportView:
        action = "stock.royalty.approve"
        session = uow.session
        royalty_import = await self._changeable(
            session, principal, import_id, Permission.STOCK_ROYALTIES_APPROVE, action
        )
        # Refusals no step-up can change come first: nobody signs in again only to be refused.
        current = ImportStatus(royalty_import.status)
        require_import_transition(current, ImportStatus.POSTED)
        own = principal.user_id in (royalty_import.created_by, royalty_import.requested_by)
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict(
                    "Someone other than the importer approves this posting.", code="SELF_APPROVAL"
                ),
                business_unit_id=royalty_import.business_unit_id,
                resource_type=IMPORT_RESOURCE,
                resource_id=str(royalty_import.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        counts = await line_counts(session, royalty_import.id)
        totals = await line_totals(session, royalty_import.id)
        recomputed = approval_hash(royalty_import.id, royalty_import.file_sha256, counts, totals)
        if approval_hash_seen != recomputed or recomputed != royalty_import.approval_hash:
            raise Conflict(
                "What you reviewed is not what is stored. Reload the import.", code="PAYLOAD_CHANGED"
            )
        await lock_postings(session, royalty_import.business_unit_id, royalty_import.platform_key)
        if await duplicates_changed(session, royalty_import):
            raise Conflict(
                "Another import of this marketplace was posted or voided since this request: reject it "
                "back to preview and request posting again.",
                code="DUPLICATES_CHANGED",
            )
        now = self._clock.now()
        royalty_import.status = ImportStatus.POSTED.value
        royalty_import.approved_by = principal.user_id
        royalty_import.approved_at = now
        # When the session last proved MFA: within the step-up window (checked above).
        royalty_import.step_up_at = principal.session.auth_time
        self._bump(royalty_import, now)
        await session.flush()
        matches = await match_lines(session, royalty_import)
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.posting_approved",
                {
                    "status_from": current.value,
                    "status_to": royalty_import.status,
                    "approval_hash": royalty_import.approval_hash,
                    "step_up": True,
                    "own_import": own,
                    "matches": matches,
                },
            )
        )
        return (await import_views(session, [royalty_import]))[0]

    async def reject_posting(
        self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID, *, note: str
    ) -> ImportView:
        text_note = _note(note, "note", REJECTION_NOTE_MAX)
        session = uow.session
        royalty_import = await self._changeable(
            session, principal, import_id, Permission.STOCK_ROYALTIES_APPROVE, "stock.royalty.reject"
        )
        current = ImportStatus(royalty_import.status)
        require_import_transition(current, ImportStatus.PREVIEW)
        now = self._clock.now()
        royalty_import.status = ImportStatus.PREVIEW.value
        royalty_import.rejected_by = principal.user_id
        royalty_import.rejected_at = now
        royalty_import.rejection_note = text_note
        royalty_import.approval_hash = None
        royalty_import.totals = None
        self._bump(royalty_import, now)
        await session.flush()
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.posting_rejected",
                {"status_from": current.value, "status_to": royalty_import.status},
            )
        )
        return (await import_views(session, [royalty_import]))[0]

    async def discard(self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID) -> ImportView:
        session = uow.session
        royalty_import = await self._changeable(
            session, principal, import_id, Permission.STOCK_ROYALTIES_IMPORT, "stock.royalty.discard"
        )
        current = ImportStatus(royalty_import.status)
        require_import_transition(current, ImportStatus.DISCARDED)
        now = self._clock.now()
        royalty_import.status = ImportStatus.DISCARDED.value
        royalty_import.file_bytes = None
        royalty_import.discarded_by = principal.user_id
        royalty_import.discarded_at = now
        self._bump(royalty_import, now)
        await session.flush()
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.import_discarded",
                {"status_from": current.value, "status_to": royalty_import.status},
            )
        )
        return (await import_views(session, [royalty_import]))[0]

    async def void(
        self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID, *, reason: str
    ) -> ImportView:
        action = "stock.royalty.void"
        text_reason = _note(reason, "reason", VOID_REASON_MAX)
        session = uow.session
        royalty_import = await self._changeable(
            session, principal, import_id, Permission.STOCK_ROYALTIES_APPROVE, action
        )
        current = ImportStatus(royalty_import.status)
        require_import_transition(current, ImportStatus.VOIDED)
        # Another person voids, as another person posts (DESIGN 5.8, 9): refused before any step-up.
        own = principal.user_id in (royalty_import.created_by, royalty_import.requested_by)
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Someone other than the importer voids this import.", code="SELF_APPROVAL"),
                business_unit_id=royalty_import.business_unit_id,
                resource_type=IMPORT_RESOURCE,
                resource_id=str(royalty_import.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        # Postings of this marketplace wait: one that counted on these lines being posted sees the void.
        await lock_postings(session, royalty_import.business_unit_id, royalty_import.platform_key)
        # Lines of later posted imports flagged DUPLICATE only because of these count nowhere after the void.
        dependents = await dependent_duplicates(session, royalty_import)
        now = self._clock.now()
        royalty_import.status = ImportStatus.VOIDED.value
        royalty_import.voided_by = principal.user_id
        royalty_import.voided_at = now
        royalty_import.void_step_up_at = principal.session.auth_time
        royalty_import.void_reason = text_reason
        self._bump(royalty_import, now)
        await session.flush()
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.import_voided",
                {
                    "status_from": current.value,
                    "status_to": royalty_import.status,
                    "step_up": True,
                    "own_import": own,
                    "dependent_duplicate_lines": sum(dependent.lines for dependent in dependents),
                    "dependent_imports": len(dependents),
                },
            )
        )
        return (await import_views(session, [royalty_import]))[0]

    # ------------------------------------------------------------------ matching
    async def match_line(
        self, uow: UnitOfWork, principal: Principal, line_id: uuid.UUID, submission_id: uuid.UUID
    ) -> RoyaltyLine:
        session = uow.session
        line = await changeable_stock_row(
            session,
            principal,
            RoyaltyLine,
            line_id,
            Permission.STOCK_ROYALTIES_IMPORT,
            read=Permission.STOCK_ROYALTIES_READ,
            resource_type=LINE_RESOURCE,
            authorizer=self._authorizer,
            action="stock.royalty.match_line",
        )
        # A void waits for the match (and the match for a void): a voided import's lines keep their match.
        royalty_import = await session.scalar(
            select(RoyaltyImport).where(RoyaltyImport.id == line.import_id).with_for_update(read=True)
        )
        if royalty_import is None:  # pragma: no cover - the line's foreign key keeps its import
            raise NotFound()
        if royalty_import.status != ImportStatus.POSTED.value or line.parse_status != ParseStatus.OK.value:
            raise Conflict("Only the OK lines of a posted import are matched.", code="LINE_NOT_MATCHABLE")
        submission = None
        if principal.can_in_business_unit(Permission.STOCK_READ, line.business_unit_id):
            submission = await session.scalar(
                select(StockSubmission).where(
                    StockSubmission.id == submission_id,
                    StockSubmission.business_unit_id == line.business_unit_id,
                )
            )
        if submission is None:
            raise NotFound()
        if submission.platform_key != royalty_import.platform_key:
            raise Conflict("This submission is for another marketplace.", code="PLATFORM_MISMATCH")
        if submission.status not in MATCHABLE_SUBMISSIONS:
            raise Conflict(
                "Only an accepted (or later removed) submission earns royalties.",
                code="SUBMISSION_NOT_ACCEPTED",
            )
        previous_submission = line.submission_id
        previous_status = line.match_status
        line.submission_id = submission.id
        line.match_status = MatchStatus.MANUAL.value
        await session.flush()
        uow.record(
            _event(
                principal,
                "stock.royalty.line_matched",
                LINE_RESOURCE,
                line.id,
                line.business_unit_id,
                {
                    "import_id": str(royalty_import.id),
                    "platform_key": royalty_import.platform_key,
                    "submission_id": str(submission.id),
                    "previous_submission_id": None
                    if previous_submission is None
                    else str(previous_submission),
                    "previous_match_status": previous_status,
                },
            )
        )
        return line

    # ------------------------------------------------------------------ reading
    async def list_imports(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        platform_key: PlatformKey | None,
        status: ImportStatus | None,
        limit: int,
        cursor: str | None,
    ) -> ImportPage:
        """Newest import first (``created_at``, then id), ``limit`` at a time."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_READ, business_unit_id, action="stock.royalty.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(RoyaltyImport).where(RoyaltyImport.business_unit_id.in_(units))
        if platform_key is not None:
            statement = statement.where(RoyaltyImport.platform_key == platform_key.value)
        if status is not None:
            statement = statement.where(RoyaltyImport.status == status.value)
        if cursor:
            created_at, import_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(RoyaltyImport.created_at, RoyaltyImport.id) < tuple_(created_at, import_id)
            )
        statement = statement.order_by(RoyaltyImport.created_at.desc(), RoyaltyImport.id.desc())
        rows = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
        return ImportPage(items=await import_views(uow.session, page), next_cursor=next_cursor)

    async def get_import(self, uow: UnitOfWork, principal: Principal, import_id: uuid.UUID) -> ImportView:
        royalty_import = await self._visible(uow.session, principal, import_id, "stock.royalty.get")
        view = (await import_views(uow.session, [royalty_import]))[0]
        if royalty_import.status in (ImportStatus.PREVIEW.value, ImportStatus.PENDING_APPROVAL.value):
            return dataclasses.replace(
                view, overlapping_lines=await overlapping_lines(uow.session, royalty_import)
            )
        if royalty_import.status != ImportStatus.POSTED.value:
            return view
        dependents = await dependent_duplicates(uow.session, royalty_import)
        return dataclasses.replace(view, dependent_duplicates=tuple(dependents))

    async def list_lines(
        self,
        uow: UnitOfWork,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        parse_status: ParseStatus | None,
        match_status: MatchStatus | None,
        limit: int,
        cursor: str | None,
    ) -> LinePage:
        """The import's lines in row order, ``limit`` at a time."""
        royalty_import = await self._visible(uow.session, principal, import_id, "stock.royalty.lines")
        limit = max(1, min(limit, MAX_LINE_PAGE))
        statement = select(RoyaltyLine).where(RoyaltyLine.import_id == royalty_import.id)
        if parse_status is not None:
            statement = statement.where(RoyaltyLine.parse_status == parse_status.value)
        if match_status is not None:
            statement = statement.where(RoyaltyLine.match_status == match_status.value)
        if cursor:
            statement = statement.where(RoyaltyLine.row_number > decode_number_cursor(cursor))
        statement = statement.order_by(RoyaltyLine.row_number)
        rows = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = rows[:limit]
        next_cursor = encode_number_cursor(page[-1].row_number) if len(rows) > limit else None
        return LinePage(items=page, next_cursor=next_cursor)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _check_key(idempotency_key: str) -> None:
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])

    def _new_import(
        self,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        platform_key: PlatformKey,
        kind: ImportKind,
        idempotency_key: str,
        fingerprint: str,
    ) -> RoyaltyImport:
        now = self._clock.now()
        return RoyaltyImport(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            platform_key=platform_key.value,
            kind=kind.value,
            mapping_id=None,
            file_sha256=None,
            file_bytes=None,
            original_filename=None,
            status=ImportStatus.PREVIEW.value,
            line_counts={},
            totals=None,
            approval_hash=None,
            created_by=principal.user_id,
            requested_by=None,
            requested_at=None,
            approved_by=None,
            approved_at=None,
            step_up_at=None,
            rejected_by=None,
            rejected_at=None,
            rejection_note=None,
            voided_by=None,
            voided_at=None,
            void_step_up_at=None,
            void_reason=None,
            discarded_by=None,
            discarded_at=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
            version=1,
        )

    async def _store(
        self,
        session: AsyncSession,
        principal: Principal,
        royalty_import: RoyaltyImport,
        idempotency_key: str,
        fingerprint: str,
    ) -> ImportView | None:
        """Inserts the import; a concurrent request with the same key (its import) or file (409) wins."""
        try:
            async with session.begin_nested():
                session.add(royalty_import)
        except IntegrityError:
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            if royalty_import.file_sha256 is not None and await self._live_file(
                session,
                royalty_import.business_unit_id,
                PlatformKey(royalty_import.platform_key),
                royalty_import.file_sha256,
            ):
                raise _duplicate_file() from None
            raise
        return None

    async def _preview(
        self,
        uow: UnitOfWork,
        principal: Principal,
        royalty_import: RoyaltyImport,
        rows: Sequence[ParsedRow],
        metadata: dict[str, Any],
    ) -> None:
        session = uow.session
        if rows:
            await session.execute(
                insert(RoyaltyLine),
                [
                    {
                        "id": uuid.uuid4(),
                        "business_unit_id": royalty_import.business_unit_id,
                        "import_id": royalty_import.id,
                        "row_number": row.row_number,
                        "period_date": row.period_date,
                        "external_asset_id": row.external_asset_id,
                        "filename": row.filename,
                        "gross_amount": row.gross,
                        "withholding_amount": row.withholding,
                        "net_amount": row.net,
                        "currency": row.currency,
                        "units": row.units,
                        "transaction_ref": row.transaction_ref,
                        "license_type": row.license_type,
                        "title_text": row.title_text,
                        "parse_status": row.status,
                        "error_code": row.error_code,
                        "line_hash": row.line_hash,
                        "submission_id": None,
                        "match_status": None,
                    }
                    for row in rows
                ],
            )
        await mark_duplicates(session, royalty_import)
        counts = await line_counts(session, royalty_import.id)
        royalty_import.line_counts = counts
        await session.flush()
        uow.record(
            _import_event(
                principal,
                royalty_import,
                "stock.royalty.import_previewed",
                {
                    "status_to": royalty_import.status,
                    "file_sha256": royalty_import.file_sha256,
                    "line_counts": counts,
                    **metadata,
                },
            )
        )

    async def _replay(
        self, session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> ImportView | None:
        existing = (
            await session.execute(
                select(RoyaltyImport)
                .where(
                    RoyaltyImport.created_by == principal.user_id,
                    RoyaltyImport.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return (await import_views(session, [existing], replayed=True))[0]

    @staticmethod
    async def _live_file(
        session: AsyncSession, business_unit_id: uuid.UUID, platform_key: PlatformKey, file_sha256: str
    ) -> bool:
        found = await session.scalar(
            select(RoyaltyImport.id).where(
                RoyaltyImport.business_unit_id == business_unit_id,
                RoyaltyImport.platform_key == platform_key.value,
                RoyaltyImport.file_sha256 == file_sha256,
                RoyaltyImport.status.in_(
                    (
                        ImportStatus.PREVIEW.value,
                        ImportStatus.PENDING_APPROVAL.value,
                        ImportStatus.POSTED.value,
                    )
                ),
            )
        )
        return found is not None

    async def _visible(
        self, session: AsyncSession, principal: Principal, import_id: uuid.UUID, action: str
    ) -> RoyaltyImport:
        return await visible_stock_row(
            session,
            principal,
            RoyaltyImport,
            import_id,
            read=Permission.STOCK_ROYALTIES_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        import_id: uuid.UUID,
        permission: Permission,
        action: str,
    ) -> RoyaltyImport:
        return await changeable_stock_row(
            session,
            principal,
            RoyaltyImport,
            import_id,
            permission,
            read=Permission.STOCK_ROYALTIES_READ,
            resource_type=IMPORT_RESOURCE,
            authorizer=self._authorizer,
            action=action,
        )

    @staticmethod
    def _bump(royalty_import: RoyaltyImport, now: datetime) -> None:
        royalty_import.version += 1
        royalty_import.updated_at = now


def _manual_rows(lines: Sequence[ManualLineIn]) -> list[ParsedRow]:
    """Lines typed by hand, checked like a file's but refused as a whole (400, one field error per problem)
    instead of stored as ``ERROR`` lines: the person fixes them in the form. Rows are numbered from 1."""
    errors: list[FieldError] = []
    rows: list[ParsedRow] = []
    for index, entry in enumerate(lines):
        prefix = f"lines.{index}"
        values: dict[str, Any] = {}
        failed = False
        for name, max_length in _MANUAL_TEXT:
            raw = getattr(entry, name)
            values[name] = None
            if raw is None or not raw.strip():
                continue
            try:
                values[name] = clean_line(raw, max_length=max_length)
            except TextRejected as exc:
                errors.append(FieldError(field=f"{prefix}.{name}", code=exc.code))
                failed = True
        amounts: dict[str, Decimal | None] = {}
        for name in _MANUAL_AMOUNTS:
            raw = getattr(entry, name)
            amounts[name] = None
            if raw is None or not raw.strip():
                continue
            try:
                amounts[name] = parse_amount(raw.strip(), ".")
            except AmountRejected as exc:
                errors.append(FieldError(field=f"{prefix}.{name}", code=exc.code))
                failed = True
        if failed:
            continue
        if values["external_asset_id"] is None and values["filename"] is None:
            errors.append(FieldError(field=f"{prefix}.external_asset_id", code="MISSING_ASSET_REF"))
            continue
        if amounts["gross_amount"] is None and amounts["net_amount"] is None:
            errors.append(FieldError(field=f"{prefix}.net_amount", code="MISSING_AMOUNT"))
            continue
        row = ParsedRow(
            row_number=index + 1,
            status="OK",
            error_code=None,
            period_date=entry.period_date,
            external_asset_id=values["external_asset_id"],
            filename=values["filename"],
            gross=amounts["gross_amount"],
            withholding=amounts["withholding_amount"],
            net=amounts["net_amount"],
            currency=entry.currency,
            units=entry.units,
            transaction_ref=values["transaction_ref"],
            license_type=values["license_type"],
            title_text=values["title"],
        )
        rows.append(row)
    if errors:
        raise ValidationFailed(field_errors=errors[:50])
    return with_line_hashes(rows)
