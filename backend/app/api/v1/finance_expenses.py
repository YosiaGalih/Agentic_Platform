"""Costs and bills (docs/phase-9/DESIGN.md section 4). Nothing here pays anybody: it says what was or will be
paid.

Reading needs ``finance.read``, writing ``finance.expenses.record``, deciding ``finance.expenses.approve``
with step-up. Each holds for the units of the person's roles; costs of the whole company (``business_unit_id``
null) are for roles that hold for the whole company. Recording and taking back take an ``Idempotency-Key``. A
cost or a payment dated in a locked month is a 409 ``MONTH_LOCKED``."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import signed_url_out
from app.api.v1.client_files import FILE_BODY
from app.api.v1.kopi_schemas import PositiveMoney
from app.api.v1.publications import user_ref
from app.api.v1.schemas import RequestModel, SignedUrlOut, UserRef
from app.core.errors import UnsupportedMediaType
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.proofs import ScanStatus
from app.domains.finance.expenses import ExpenseInput
from app.domains.finance.ledger import EventKind, ExpenseKind, ExpenseStatus, PaymentMethod
from app.domains.finance.limits import NOTE_MAX, PAYEE_MAX
from app.domains.finance.views import ExpenseView
from app.domains.kopi.text import REASON_MAX

router = APIRouter(prefix="/finance", tags=["finance"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
Reason = Annotated[str, Field(min_length=1, max_length=2 * REASON_MAX)]


# ---------------------------------------------------------------------- requests
class ExpenseCreate(RequestModel):
    business_unit_id: uuid.UUID | None = Field(description="Null for a cost of the whole company.")
    kind: ExpenseKind = Field(description="BAHAN is only for campaigns: goods of the shop are receipts.")
    amount: PositiveMoney
    spent_on: date = Field(description="The day in WIB it belongs to: the month of the result.")
    due_on: date | None = Field(default=None, description="For a bill that is not paid yet.")
    paid_on: date | None = Field(default=None, description="The day in WIB it was paid; not after today.")
    payment_method: PaymentMethod | None = Field(default=None, description="With ``paid_on``.")
    payee: Annotated[str, Field(min_length=1, max_length=2 * PAYEE_MAX)] | None = None
    note: Annotated[str, Field(max_length=2 * NOTE_MAX)] | None = None


class ExpensePay(RequestModel):
    paid_on: date
    payment_method: PaymentMethod


class ExpenseReason(RequestModel):
    reason: Reason | None = None


class ExpenseReverse(RequestModel):
    reason: Reason


# ---------------------------------------------------------------------- answers
class CampaignRefOut(BaseModel):
    id: uuid.UUID
    name: str


class ExpenseReversalOut(BaseModel):
    by: UserRef
    at: datetime
    reason: str
    spent_on: date = Field(
        description="Where it is taken out of the result: today when the month was locked."
    )
    paid_on: date | None


class ExpenseEventOut(BaseModel):
    kind: EventKind
    by: UserRef
    at: datetime
    note: str | None
    own_request: bool | None = Field(description="The Owner decided a cost of their own.")


class ExpenseProofOut(BaseModel):
    id: uuid.UUID
    mime_type: str
    size_bytes: int
    scan_status: ScanStatus
    added_by: UserRef
    added_at: datetime


class ExpenseOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID | None = Field(description="Null for a cost of the whole company.")
    kind: ExpenseKind
    amount: str = Field(description="Rupiah.")
    currency_code: Literal["IDR"]
    spent_on: date
    due_on: date | None
    paid_on: date | None
    payment_method: PaymentMethod | None = Field(description="Null when it was not recorded.")
    payee: str | None
    note: str | None
    status: ExpenseStatus = Field(description="Only what is BOOKED counts.")
    approval_required: bool
    campaign: CampaignRefOut | None
    recorded_by: UserRef
    recorded_at: datetime
    reversal: ExpenseReversalOut | None = Field(description="It was taken back.")
    events: list[ExpenseEventOut]
    proofs: list[ExpenseProofOut]


class ExpenseListOut(BaseModel):
    items: list[ExpenseOut]
    truncated: bool
    booked: str = Field(description="Rupiah that count in this selection; what was taken back is subtracted.")
    waiting: str = Field(description="Rupiah that wait for a decision and do not count yet.")


class ExpenseProofAddedOut(BaseModel):
    id: uuid.UUID
    expense: ExpenseOut


def expense_out(view: ExpenseView) -> ExpenseOut:
    expense, back = view.expense, view.reversal
    same = (
        "id",
        "business_unit_id",
        "kind",
        "currency_code",
        "spent_on",
        "due_on",
        "paid_on",
        "payment_method",
        "payee",
        "note",
        "status",
        "approval_required",
        "recorded_at",
    )
    more: dict[str, Any] = {
        "amount": rupiah_text(expense.amount),
        "campaign": None
        if view.campaign is None
        else CampaignRefOut(id=view.campaign.id, name=view.campaign.name),
        "recorded_by": user_ref(view.recorded_by),
        "reversal": None
        if back is None
        else ExpenseReversalOut(
            by=user_ref(back.by), at=back.at, reason=back.reason, spent_on=back.spent_on, paid_on=back.paid_on
        ),
        "events": [
            ExpenseEventOut(
                kind=EventKind(event.kind),
                by=user_ref(event.by),
                at=event.at,
                note=event.note,
                own_request=event.own_request,
            )
            for event in view.events
        ],
        "proofs": [
            ExpenseProofOut(
                id=proof.id,
                mime_type=proof.mime_type,
                size_bytes=proof.size_bytes,
                scan_status=ScanStatus(proof.scan_status),
                added_by=user_ref(proof.added_by),
                added_at=proof.added_at,
            )
            for proof in view.proofs
        ],
    }
    return ExpenseOut.model_validate({name: getattr(expense, name) for name in same} | more)


def _replayed(response: Response, view: ExpenseView) -> None:
    if view.replayed:
        response.headers["Idempotent-Replayed"] = "true"


# ---------------------------------------------------------------------- costs
@router.get("/expenses", response_model=ExpenseListOut)
async def list_expenses(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    company: Annotated[bool, Query(description="Only costs of the whole company.")] = False,
    view: Annotated[Literal["ALL", "WAITING", "BILLS"], Query(description="BILLS: not paid yet.")] = "ALL",
    kind: ExpenseKind | None = None,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to", description="Included.")] = None,
    by: Annotated[
        Literal["SPENT", "PAID"], Query(description="Which day ``from`` and ``to`` are about.")
    ] = "SPENT",
) -> ExpenseListOut:
    """The newest day first, bills by the day they are due; at most 500. The sums are of the whole selection.
    What was taken back stays in the list."""
    found = await services.finance_expenses.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        company=company,
        view=view,
        kind=kind,
        start=start,
        end=end,
        by=by,
    )
    return ExpenseListOut(
        items=[expense_out(row) for row in found.items],
        truncated=found.truncated,
        booked=rupiah_text(found.booked),
        waiting=rupiah_text(found.waiting),
    )


@router.post("/expenses", response_model=ExpenseOut, status_code=201)
async def record_expense(
    body: ExpenseCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> ExpenseOut:
    """Paid (``paid_on`` and ``payment_method``) or a bill (``due_on``). Above Rp 2,000,000, in one piece or
    in several of the same day, kind and payee, it waits for the Owner."""
    view = await services.finance_expenses.record(
        uow,
        principal,
        ExpenseInput(
            business_unit_id=body.business_unit_id,
            kind=body.kind,
            amount=Decimal(body.amount),
            spent_on=body.spent_on,
            due_on=body.due_on,
            paid_on=body.paid_on,
            payment_method=body.payment_method,
            payee=body.payee,
            note=body.note,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    _replayed(response, view)
    return expense_out(view)


@router.get("/expenses/{expense_id}", response_model=ExpenseOut)
async def get_expense(
    expense_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ExpenseOut:
    return expense_out(await services.finance_expenses.get(uow, principal, expense_id))


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseOut)
async def approve_expense(
    expense_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ExpenseOut:
    """With step-up, by somebody else than its writer (409 ``SELF_APPROVAL``); the global Owner may decide
    their own, and that is recorded. 409 ``INVALID_EXPENSE_TRANSITION`` when it does not wait any more."""
    view = await services.finance_expenses.approve(uow, principal, expense_id)
    await uow.commit()
    return expense_out(view)


@router.post("/expenses/{expense_id}/decline", response_model=ExpenseOut)
async def decline_expense(
    expense_id: uuid.UUID, body: ExpenseReason, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ExpenseOut:
    """Like approving, with a reason. It never counts."""
    view = await services.finance_expenses.decline(uow, principal, expense_id, reason=body.reason or "")
    await uow.commit()
    return expense_out(view)


@router.post("/expenses/{expense_id}/withdraw", response_model=ExpenseOut)
async def withdraw_expense(
    expense_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ExpenseOut:
    """Whoever wrote it, while it waits."""
    view = await services.finance_expenses.withdraw(uow, principal, expense_id)
    await uow.commit()
    return expense_out(view)


@router.post("/expenses/{expense_id}/pay", response_model=ExpenseOut)
async def pay_expense(
    expense_id: uuid.UUID, body: ExpensePay, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ExpenseOut:
    """Says that a bill was paid, once. The application pays nothing."""
    view = await services.finance_expenses.pay(
        uow, principal, expense_id, paid_on=body.paid_on, payment_method=body.payment_method
    )
    await uow.commit()
    return expense_out(view)


@router.post("/expenses/{expense_id}/reverse", response_model=ExpenseOut)
async def reverse_expense(
    expense_id: uuid.UUID,
    body: ExpenseReverse,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> ExpenseOut:
    """Take a wrong cost back, once (409 ``EXPENSE_ALREADY_REVERSED``); it stays in the list with the reason.
    What the Owner had to approve needs ``finance.expenses.approve`` and step-up. In a locked month it counts
    from today."""
    view = await services.finance_expenses.reverse(
        uow, principal, expense_id, reason=body.reason, idempotency_key=idempotency_key
    )
    await uow.commit()
    _replayed(response, view)
    return expense_out(view)


# ---------------------------------------------------------------------- proofs
@router.post("/expense-proofs", response_model=ExpenseProofAddedOut, status_code=201, openapi_extra=FILE_BODY)
async def add_expense_proof(
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
    expense_id: uuid.UUID,
) -> ExpenseProofAddedOut:
    """A JPEG, PNG or PDF of at most 5 MiB (413, 415), at most five for a cost (409 ``TOO_MANY_PROOFS``). It
    is SCANNING until the media worker has looked at it."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/octet-stream":
        raise UnsupportedMediaType("Send the file as an application/octet-stream request body.")
    view, proof_id = await services.finance_proofs.add(
        uow, principal, expense_id, body=await request.body(), idempotency_key=idempotency_key
    )
    await uow.commit()
    return ExpenseProofAddedOut(id=proof_id, expense=expense_out(view))


@router.post("/expenses/{expense_id}/proofs/{proof_id}/download-url", response_model=SignedUrlOut)
async def expense_proof_url(
    expense_id: uuid.UUID, proof_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SignedUrlOut:
    """A 5-minute URL that saves a CLEAN proof, for whoever reads the cost. 409 ``PROOF_NOT_CLEAN``
    otherwise."""
    signed = await services.finance_proofs.download_url(uow, principal, expense_id, proof_id)
    await uow.commit()
    return signed_url_out(signed)
