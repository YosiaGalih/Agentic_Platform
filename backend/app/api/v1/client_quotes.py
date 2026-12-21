"""Client quotes (docs/phase-4/DESIGN.md sections 5.3-5.5 and 11).

Sales/CS draft and answer them; the Owner approves with a step-up (401 ``STEP_UP_REQUIRED``) against the
payload hash they reviewed. The approved PDF is served by ``GET /client-quotes/{id}/pdf`` from the database,
never by an object-storage URL."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    BankOut,
    ClientRef,
    ProjectRefOut,
    QuoteAccept,
    QuoteApprove,
    QuoteContent,
    QuoteCreate,
    QuoteDecline,
    QuoteLineOut,
    QuoteOut,
    QuotePageOut,
    QuoteReject,
    QuoteSend,
    QuoteStatusName,
    QuoteSummaryOut,
    QuoteVersionOut,
    QuoteVersionSave,
    QuoteVersionSummaryOut,
    VersionedCommand,
    VideoRefOut,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.quote_status import QuoteStatus
from app.domains.clients.quotes import (
    Answer,
    Channel,
    ProjectRef,
    QuoteDetail,
    QuoteKind,
    QuoteLineIn,
    VersionInput,
)

router = APIRouter(prefix="/client-quotes", tags=["clients"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _person(user_id: uuid.UUID | None, name: str | None) -> UserRef | None:
    return None if user_id is None else UserRef(id=user_id, display_name=name or "")


def _project(ref: ProjectRef | None) -> ProjectRefOut | None:
    return None if ref is None else ProjectRefOut(id=ref.id, code=ref.code)


def quote_out(quote: QuoteDetail) -> QuoteOut:
    v = quote.current
    return QuoteOut(
        id=quote.id,
        business_unit_id=quote.business_unit_id,
        number=quote.number,
        kind=quote.kind,
        status=quote.status,
        display_status=quote.display_status,
        client=ClientRef(id=quote.client_id, display_name=quote.client_name),
        project=_project(quote.project),
        current_version=QuoteVersionOut(
            id=v.id,
            version_no=v.version_no,
            state=v.state,
            rate_card_id=v.rate_card_id,
            rate_card_version_number=v.rate_card_version_number,
            title=v.title,
            scope=v.scope,
            exclusions=v.exclusions,
            client_note=v.client_note,
            discount_percent=v.discount_percent,
            dp_percent=v.dp_percent,
            delivery_due=v.delivery_due,
            valid_until=v.valid_until,
            subtotal=rupiah_text(v.subtotal),
            discount_amount=rupiah_text(v.discount_amount),
            total=rupiah_text(v.total),
            dp_amount=rupiah_text(v.dp_amount),
            final_amount=rupiah_text(v.final_amount),
            tax_mode=v.tax_mode,
            tax_amount=rupiah_text(v.tax_amount),
            currency_code="IDR",
            video_count=v.video_count,
            payload_hash=v.payload_hash,
            submitted_by=_person(v.submitted_by_id, v.submitted_by_name),
            submitted_at=v.submitted_at,
            approved_by=_person(v.approved_by_id, v.approved_by_name),
            approved_at=v.approved_at,
            has_pdf=v.has_pdf,
            bank=(
                None
                if v.bank is None
                else BankOut(
                    bank_name=v.bank.bank_name,
                    bank_account_number=v.bank.bank_account_number,
                    bank_account_holder=v.bank.bank_account_holder,
                )
            ),
            lines=[
                QuoteLineOut(
                    position=line.position,
                    item_code=line.item_code,
                    item_kind=line.item_kind,
                    item_name=line.item_name,
                    unit=line.unit,
                    unit_price=rupiah_text(line.unit_price),
                    quantity=line.quantity,
                    line_total=rupiah_text(line.line_total),
                    creates_video=line.creates_video,
                    revision_allowance=line.revision_allowance,
                    target_video=(
                        None
                        if line.target_video_id is None
                        else VideoRefOut(id=line.target_video_id, code=line.target_video_code or "")
                    ),
                )
                for line in v.lines
            ],
            created_by=UserRef(id=v.created_by_id, display_name=v.created_by_name),
            created_at=v.created_at,
        ),
        versions=[
            QuoteVersionSummaryOut(
                version_no=summary.version_no,
                state=summary.state,
                total=rupiah_text(summary.total),
                submitted_at=summary.submitted_at,
                approved_at=summary.approved_at,
                has_pdf=summary.has_pdf,
            )
            for summary in quote.versions
        ],
        created_by=UserRef(id=quote.created_by_id, display_name=quote.created_by_name),
        created_at=quote.created_at,
        updated_at=quote.updated_at,
        version=quote.version,
    )


def _content(body: QuoteContent) -> VersionInput:
    return VersionInput(
        title=body.title,
        delivery_due=body.delivery_due,
        lines=[
            QuoteLineIn(
                item_code=line.item_code,
                quantity=line.quantity,
                revision_allowance=line.revision_allowance,
                target_video_id=line.target_video_id,
            )
            for line in body.lines
        ],
        scope=body.scope,
        exclusions=body.exclusions,
        client_note=body.client_note,
        discount_percent=body.discount_percent,
        dp_percent=body.dp_percent,
        valid_until=body.valid_until,
    )


@router.get("", response_model=QuotePageOut)
async def list_quotes(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    client_project_id: uuid.UUID | None = None,
    status: QuoteStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> QuotePageOut:
    """Newest first. ``status`` filters the stored status (an expired quote keeps its own)."""
    page = await services.client_quotes.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        client_id=client_id,
        client_project_id=client_project_id,
        status=None if status is None else QuoteStatus(status),
        limit=limit,
        cursor=cursor,
    )
    return QuotePageOut(
        items=[
            QuoteSummaryOut(
                id=item.id,
                business_unit_id=item.business_unit_id,
                number=item.number,
                kind=item.kind,
                status=item.status,
                display_status=item.display_status,
                client=ClientRef(id=item.client_id, display_name=item.client_name),
                project=_project(item.project),
                version_no=item.version_no,
                title=item.title,
                total=rupiah_text(item.total),
                valid_until=item.valid_until,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.post("", status_code=201, response_model=QuoteOut)
async def create_quote(
    body: QuoteCreate,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> QuoteOut:
    """A draft quote (version 1) for a client (``BASE``) or an open client project (``ADDITIONAL``). A retry
    with the same ``Idempotency-Key`` returns the same quote; another body with it is 409
    ``IDEMPOTENCY_KEY_REUSED``."""
    quote = await services.client_quotes.create(
        uow,
        principal,
        kind=QuoteKind(body.kind),
        client_id=body.client_id,
        client_project_id=body.client_project_id,
        content=_content(body),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return quote_out(quote)


@router.get("/{quote_id}", response_model=QuoteOut)
async def get_quote(
    quote_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    return quote_out(await services.client_quotes.get(uow, principal, quote_id))


@router.post("/{quote_id}/versions", response_model=QuoteOut)
async def save_quote_version(
    quote_id: uuid.UUID, body: QuoteVersionSave, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    """Replace the draft, or start the next version of a submitted, rejected, sent or declined quote."""
    quote = await services.client_quotes.save_draft(
        uow, principal, quote_id, _content(body), expected_version=body.expected_version
    )
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/submit", response_model=QuoteOut)
async def submit_quote(
    quote_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    quote = await services.client_quotes.submit(
        uow, principal, quote_id, expected_version=body.expected_version
    )
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/approve", response_model=QuoteOut)
async def approve_quote(
    quote_id: uuid.UUID, body: QuoteApprove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    """Owner only, with a step-up; the PDF is made and kept. 409 ``QUOTE_CHANGED`` when the content or the
    bank account to be printed is not what ``payload_hash`` covers."""
    quote = await services.client_quotes.approve(uow, principal, quote_id, payload_hash=body.payload_hash)
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/reject", response_model=QuoteOut)
async def reject_quote(
    quote_id: uuid.UUID, body: QuoteReject, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    quote = await services.client_quotes.reject(uow, principal, quote_id, reason=body.reason)
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/withdraw", response_model=QuoteOut)
async def withdraw_quote(
    quote_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    quote = await services.client_quotes.withdraw(
        uow, principal, quote_id, expected_version=body.expected_version
    )
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/mark-sent", response_model=QuoteOut)
async def mark_quote_sent(
    quote_id: uuid.UUID, body: QuoteSend, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    """Records that a person sent the approved PDF; the application sends nothing."""
    quote = await services.client_quotes.mark_sent(
        uow,
        principal,
        quote_id,
        expected_version=body.expected_version,
        channel=Channel(body.channel),
        sent_on=body.sent_on,
    )
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/accept", response_model=QuoteOut)
async def accept_quote(
    quote_id: uuid.UUID,
    body: QuoteAccept,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> QuoteOut:
    """The client accepted the sent version: a base quote makes its client project and videos, an additional
    quote adds its videos. A retry with the same ``Idempotency-Key`` returns the same result."""
    quote = await services.client_quotes.accept(
        uow,
        principal,
        quote_id,
        Answer(
            version_no=body.version_no,
            on=body.accepted_on,
            channel=Channel(body.channel),
            note=body.note,
            proof_file_id=body.proof_file_id,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return quote_out(quote)


@router.post("/{quote_id}/decline", response_model=QuoteOut)
async def decline_quote(
    quote_id: uuid.UUID, body: QuoteDecline, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> QuoteOut:
    quote = await services.client_quotes.decline(
        uow,
        principal,
        quote_id,
        Answer(
            version_no=body.version_no,
            on=body.declined_on,
            channel=Channel(body.channel),
            note=body.note,
            proof_file_id=body.proof_file_id,
        ),
    )
    await uow.commit()
    return quote_out(quote)


@router.get(
    "/{quote_id}/pdf",
    response_class=RawResponse,
    responses={200: {"content": {"application/pdf": {}}, "description": "The approved quote PDF."}},
)
async def quote_pdf(
    quote_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    version_no: Annotated[int | None, Query(ge=1, le=1000)] = None,
) -> RawResponse:
    """The approved PDF of the current version (or of ``version_no``), as an attachment."""
    pdf = await services.client_quotes.pdf(uow, principal, quote_id, version_no=version_no)
    return RawResponse(
        content=pdf.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
