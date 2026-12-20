"""Royalty mappings, imports (CSV or typed by hand), posting approved by someone else with a step-up, void and
line matching (docs/phase-3/DESIGN.md sections 5.8 and 11). Reports are uploaded as ``text/csv`` request
bodies (at most 1,000,000 bytes); nothing here talks to a marketplace."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import UserRef
from app.api.v1.stock_schemas import (
    DelimiterName,
    ImportStatusName,
    MatchStatusName,
    ParseStatusName,
    PlatformKeyName,
    RoyaltyDependentDuplicatesOut,
    RoyaltyHeaderOut,
    RoyaltyImportOut,
    RoyaltyImportPageOut,
    RoyaltyImportVoid,
    RoyaltyLineCountsOut,
    RoyaltyLineMatch,
    RoyaltyLineOut,
    RoyaltyLinePageOut,
    RoyaltyManualImportCreate,
    RoyaltyMappingCreate,
    RoyaltyMappingListOut,
    RoyaltyMappingOut,
    RoyaltyMappingRefOut,
    RoyaltyPostingApprove,
    RoyaltyPostingReject,
    RoyaltyTotalOut,
)
from app.core.errors import UnsupportedMediaType
from app.domains.stock.royalties.mapping import DateFormat, MappingSpec, RoyaltyField
from app.domains.stock.royalties.posting import ImportStatus, MatchStatus, ParseStatus, amount_text
from app.domains.stock.royalties.service import (
    ImportView,
    ManualIn,
    ManualLineIn,
    MappingIn,
    MappingView,
)
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.submissions import Person
from app.infrastructure.models import RoyaltyLine

router = APIRouter(prefix="/stock/royalties", tags=["stock"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
CSV_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "description": "The marketplace report as UTF-8 CSV, at most 1,000,000 bytes.",
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}


async def _csv(request: Request) -> bytes:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "text/csv":
        raise UnsupportedMediaType("Send the report as a text/csv request body.")
    return await request.body()


def _user(person: Person | None) -> UserRef | None:
    return None if person is None else UserRef(id=person.id, display_name=person.display_name)


def mapping_out(view: MappingView) -> RoyaltyMappingOut:
    m = view.mapping
    return RoyaltyMappingOut(
        id=m.id,
        business_unit_id=m.business_unit_id,
        platform_key=m.platform_key,
        name=m.name,
        version_number=m.version_number,
        columns=dict(m.columns),
        fixed_currency=m.fixed_currency,
        date_format=m.date_format,
        decimal_separator=m.decimal_separator,
        delimiter=m.delimiter,
        created_by=UserRef(id=view.created_by.id, display_name=view.created_by.display_name),
        created_at=m.created_at,
    )


def import_out(view: ImportView) -> RoyaltyImportOut:
    i = view.royalty_import
    creator = view.person(i.created_by) or Person(i.created_by, "")
    totals = None
    if i.totals is not None:
        totals = [RoyaltyTotalOut(currency=currency, **sums) for currency, sums in sorted(i.totals.items())]
    return RoyaltyImportOut(
        id=i.id,
        business_unit_id=i.business_unit_id,
        platform_key=i.platform_key,
        kind=i.kind,
        mapping=None
        if view.mapping is None
        else RoyaltyMappingRefOut(
            id=view.mapping.id, name=view.mapping.name, version_number=view.mapping.version_number
        ),
        file_sha256=i.file_sha256,
        original_filename=i.original_filename,
        status=i.status,
        line_counts=RoyaltyLineCountsOut(**i.line_counts),
        totals=totals,
        approval_hash=i.approval_hash,
        created_by=UserRef(id=creator.id, display_name=creator.display_name),
        created_at=i.created_at,
        requested_by=_user(view.person(i.requested_by)),
        requested_at=i.requested_at,
        approved_by=_user(view.person(i.approved_by)),
        approved_at=i.approved_at,
        rejected_by=_user(view.person(i.rejected_by)),
        rejected_at=i.rejected_at,
        rejection_note=i.rejection_note,
        voided_by=_user(view.person(i.voided_by)),
        voided_at=i.voided_at,
        void_reason=i.void_reason,
        discarded_by=_user(view.person(i.discarded_by)),
        discarded_at=i.discarded_at,
        updated_at=i.updated_at,
        version=i.version,
        dependent_duplicates=None
        if view.dependent_duplicates is None
        else [
            RoyaltyDependentDuplicatesOut(
                import_id=dependent.import_id,
                original_filename=dependent.original_filename,
                lines=dependent.lines,
            )
            for dependent in view.dependent_duplicates
        ],
        overlapping_lines=view.overlapping_lines,
    )


def line_out(line: RoyaltyLine) -> RoyaltyLineOut:
    return RoyaltyLineOut(
        id=line.id,
        import_id=line.import_id,
        row_number=line.row_number,
        period_date=line.period_date,
        external_asset_id=line.external_asset_id,
        filename=line.filename,
        gross_amount=amount_text(line.gross_amount),
        withholding_amount=amount_text(line.withholding_amount),
        net_amount=amount_text(line.net_amount),
        currency=line.currency,
        units=line.units,
        transaction_ref=line.transaction_ref,
        license_type=line.license_type,
        title=line.title_text,
        parse_status=line.parse_status,
        error_code=line.error_code,
        match_status=line.match_status,
        submission_id=line.submission_id,
    )


def _replayed(response: Response, view: ImportView) -> RoyaltyImportOut:
    if view.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return import_out(view)


# ---------------------------------------------------------------------- mappings
@router.get("/mappings", response_model=RoyaltyMappingListOut)
async def list_mappings(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    platform_key: PlatformKeyName | None = None,
) -> RoyaltyMappingListOut:
    """Every mapping version of the units the caller reads royalties in, by marketplace and name, newest
    version first."""
    views = await services.stock_royalties.list_mappings(
        uow,
        principal,
        business_unit_id=business_unit_id,
        platform_key=None if platform_key is None else PlatformKey(platform_key),
    )
    return RoyaltyMappingListOut(items=[mapping_out(view) for view in views])


@router.post("/mappings", response_model=RoyaltyMappingOut, status_code=201)
async def create_mapping(
    body: RoyaltyMappingCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RoyaltyMappingOut:
    """Saves a column mapping (``stock.royalties.import``); the same name saves the next version. 400 field
    errors: text codes on ``name`` and ``columns.<field>``, ``MAPPING_REQUIRED_FIELD``,
    ``CURRENCY_NOT_ALLOWED``. 409: ``NOT_A_STOCK_UNIT``, ``TOO_MANY_VERSIONS``."""
    view = await services.stock_royalties.create_mapping(
        uow,
        principal,
        MappingIn(
            business_unit_id=body.business_unit_id,
            platform_key=PlatformKey(body.platform_key),
            name=body.name,
            spec=MappingSpec(
                columns={RoyaltyField(name): column for name, column in body.columns.items()},
                fixed_currency=body.fixed_currency,
                date_format=DateFormat(body.date_format),
                decimal_separator=body.decimal_separator,
                delimiter=body.delimiter,
            ),
        ),
    )
    await uow.commit()
    return mapping_out(view)


@router.post("/header", response_model=RoyaltyHeaderOut, openapi_extra=CSV_BODY)
async def read_report_header(
    request: Request, principal: PrincipalDep, services: ServicesDep, delimiter: DelimiterName = ","
) -> RoyaltyHeaderOut:
    """The header row of a ``text/csv`` report, for the mapping editor (``stock.royalties.import``); nothing
    is stored. 400 field ``file``: ``ENCODING``, ``TOO_LARGE``, ``NO_HEADER``, ``TOO_MANY_COLUMNS``,
    ``CELL_TOO_LONG``, ``MALFORMED_CSV``. 415 ``UNSUPPORTED_MEDIA_TYPE``."""
    data = await _csv(request)
    return RoyaltyHeaderOut(header=await services.stock_royalties.header(principal, data, delimiter))


# ---------------------------------------------------------------------- imports
@router.get("/imports", response_model=RoyaltyImportPageOut)
async def list_imports(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    platform_key: PlatformKeyName | None = None,
    status: ImportStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> RoyaltyImportPageOut:
    """Newest import first, ``limit`` at a time (``stock.royalties.read``)."""
    page = await services.stock_royalties.list_imports(
        uow,
        principal,
        business_unit_id=business_unit_id,
        platform_key=None if platform_key is None else PlatformKey(platform_key),
        status=None if status is None else ImportStatus(status),
        limit=limit,
        cursor=cursor,
    )
    return RoyaltyImportPageOut(items=[import_out(view) for view in page.items], next_cursor=page.next_cursor)


@router.post("/imports", response_model=RoyaltyImportOut, status_code=201, openapi_extra=CSV_BODY)
async def import_csv(
    request: Request,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
    business_unit_id: uuid.UUID,
    platform_key: PlatformKeyName,
    mapping_id: uuid.UUID,
    filename: Annotated[str | None, Query(max_length=1000)] = None,
) -> RoyaltyImportOut:
    """Imports a ``text/csv`` report with a mapping into ``PREVIEW`` (``stock.royalties.import``,
    Idempotency-Key). 400 field ``file`` (as for the header) or ``filename``; 404 a mapping of another unit;
    409: ``PLATFORM_MISMATCH``, ``MAPPING_MISMATCH`` (field errors ``columns.<field>``), ``DUPLICATE_FILE``,
    ``IDEMPOTENCY_KEY_REUSED``, ``NOT_A_STOCK_UNIT``; 415 ``UNSUPPORTED_MEDIA_TYPE``."""
    data = await _csv(request)
    view = await services.stock_royalties.import_csv(
        uow,
        principal,
        business_unit_id=business_unit_id,
        platform_key=PlatformKey(platform_key),
        mapping_id=mapping_id,
        data=data,
        filename=filename,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return _replayed(response, view)


@router.post("/imports/manual", response_model=RoyaltyImportOut, status_code=201)
async def import_manual(
    body: RoyaltyManualImportCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> RoyaltyImportOut:
    """Up to 50 lines typed by hand into ``PREVIEW`` (``stock.royalties.import``, Idempotency-Key). 400 field
    errors ``lines.<n>.<field>``: amount codes (``BAD_AMOUNT``, ``SCALE_TOO_LARGE``, ``AMOUNT_OUT_OF_RANGE``),
    text codes, ``MISSING_ASSET_REF``, ``MISSING_AMOUNT``. 409: ``IDEMPOTENCY_KEY_REUSED``,
    ``NOT_A_STOCK_UNIT``."""
    view = await services.stock_royalties.import_manual(
        uow,
        principal,
        ManualIn(
            business_unit_id=body.business_unit_id,
            platform_key=PlatformKey(body.platform_key),
            lines=tuple(ManualLineIn(**entry.model_dump()) for entry in body.lines),
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return _replayed(response, view)


@router.get("/imports/{import_id}", response_model=RoyaltyImportOut)
async def get_import(
    import_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RoyaltyImportOut:
    """One import (``stock.royalties.read``); another unit's is 404."""
    return import_out(await services.stock_royalties.get_import(uow, principal, import_id))


@router.get("/imports/{import_id}/lines", response_model=RoyaltyLinePageOut)
async def list_lines(
    import_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    parse_status: ParseStatusName | None = None,
    match_status: MatchStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> RoyaltyLinePageOut:
    """The import's lines in row order, ``limit`` at a time (``stock.royalties.read``)."""
    page = await services.stock_royalties.list_lines(
        uow,
        principal,
        import_id,
        parse_status=None if parse_status is None else ParseStatus(parse_status),
        match_status=None if match_status is None else MatchStatus(match_status),
        limit=limit,
        cursor=cursor,
    )
    return RoyaltyLinePageOut(items=[line_out(line) for line in page.items], next_cursor=page.next_cursor)


@router.post("/imports/{import_id}/request-posting", response_model=RoyaltyImportOut)
async def request_posting(
    import_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RoyaltyImportOut:
    """PREVIEW -> PENDING_APPROVAL (``stock.royalties.import``): duplicates re-checked, counts and
    per-currency totals computed and sealed by ``approval_hash``. 409: ``IMPORT_HAS_ERRORS``,
    ``NOTHING_TO_POST``, ``INVALID_IMPORT_TRANSITION``."""
    view = await services.stock_royalties.request_posting(uow, principal, import_id)
    await uow.commit()
    return import_out(view)


@router.post("/imports/{import_id}/approve", response_model=RoyaltyImportOut)
async def approve_posting(
    import_id: uuid.UUID,
    body: RoyaltyPostingApprove,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> RoyaltyImportOut:
    """PENDING_APPROVAL -> POSTED (``stock.royalties.approve``, MFA within 15 minutes: 401
    ``STEP_UP_REQUIRED``), then the lines are matched. 409: ``SELF_APPROVAL`` (the importer, unless the global
    Owner), ``PAYLOAD_CHANGED``, ``DUPLICATES_CHANGED``, ``INVALID_IMPORT_TRANSITION``."""
    view = await services.stock_royalties.approve_posting(
        uow, principal, import_id, approval_hash_seen=body.approval_hash
    )
    await uow.commit()
    return import_out(view)


@router.post("/imports/{import_id}/reject", response_model=RoyaltyImportOut)
async def reject_posting(
    import_id: uuid.UUID,
    body: RoyaltyPostingReject,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> RoyaltyImportOut:
    """PENDING_APPROVAL -> PREVIEW with a note (``stock.royalties.approve``). 409
    ``INVALID_IMPORT_TRANSITION``."""
    view = await services.stock_royalties.reject_posting(uow, principal, import_id, note=body.note)
    await uow.commit()
    return import_out(view)


@router.post("/imports/{import_id}/discard", response_model=RoyaltyImportOut)
async def discard_import(
    import_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RoyaltyImportOut:
    """PREVIEW or PENDING_APPROVAL -> DISCARDED (``stock.royalties.import``): the file is dropped at once,
    its SHA-256 stays. 409 ``INVALID_IMPORT_TRANSITION``."""
    view = await services.stock_royalties.discard(uow, principal, import_id)
    await uow.commit()
    return import_out(view)


@router.post("/imports/{import_id}/void", response_model=RoyaltyImportOut)
async def void_import(
    import_id: uuid.UUID,
    body: RoyaltyImportVoid,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> RoyaltyImportOut:
    """POSTED -> VOIDED with a reason (``stock.royalties.approve``, MFA within 15 minutes: 401
    ``STEP_UP_REQUIRED``); the lines stay and leave the reports. 409 ``INVALID_IMPORT_TRANSITION``."""
    view = await services.stock_royalties.void(uow, principal, import_id, reason=body.reason)
    await uow.commit()
    return import_out(view)


# ---------------------------------------------------------------------- lines
@router.post("/lines/{line_id}/match", response_model=RoyaltyLineOut)
async def match_line(
    line_id: uuid.UUID,
    body: RoyaltyLineMatch,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> RoyaltyLineOut:
    """Matches an OK line of a posted import to an ACCEPTED or REMOVED submission by hand (``MANUAL``,
    ``stock.royalties.import``); 404 a submission the caller cannot see. 409: ``LINE_NOT_MATCHABLE``,
    ``PLATFORM_MISMATCH``, ``SUBMISSION_NOT_ACCEPTED``."""
    line = await services.stock_royalties.match_line(uow, principal, line_id, body.submission_id)
    await uow.commit()
    return line_out(line)
