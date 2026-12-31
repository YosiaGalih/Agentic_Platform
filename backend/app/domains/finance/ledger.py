"""What every writer of ``expenses`` shares: the kinds and states of a cost, which one waits, how one is taken
back (docs/phase-9/DESIGN.md section 4). The finance module and the campaigns of the coffee shop
(``app.domains.marketing.costs``) write the same table by these rules, so that no way leads around the
limit."""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import exists, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import Conflict
from app.domains.finance.limits import APPROVAL_ABOVE
from app.domains.finance.months import hold_open, is_locked
from app.domains.identity.principal import Principal
from app.domains.kopi.records import violated_constraint
from app.infrastructure.models import Expense, ExpenseEvent

RESOURCE_TYPE: Final = "expense"
CURRENCY: Final = "IDR"
_ONCE: Final = frozenset({"uq_expenses_idempotency", "uq_expenses_reverses"})
_ONE_PERSON_AT_A_TIME = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('expense_recorder:' || :person, 0))"
)


class ExpenseKind(enum.StrEnum):
    GAJI = "GAJI"
    SEWA = "SEWA"
    UTILITAS = "UTILITAS"
    LANGGANAN = "LANGGANAN"
    IKLAN = "IKLAN"
    PERALATAN = "PERALATAN"
    TRANSPORT = "TRANSPORT"
    JASA = "JASA"
    PAJAK_IZIN = "PAJAK_IZIN"
    BAHAN = (
        "BAHAN"  # only of a campaign; goods of the shop are receipts, and stand in the cost of what was sold
    )
    LAIN_LAIN = "LAIN_LAIN"


KIND_NAMES: Final = {
    ExpenseKind.GAJI: "Gaji",
    ExpenseKind.SEWA: "Sewa",
    ExpenseKind.UTILITAS: "Listrik, air, internet",
    ExpenseKind.LANGGANAN: "Langganan",
    ExpenseKind.IKLAN: "Iklan",
    ExpenseKind.PERALATAN: "Peralatan",
    ExpenseKind.TRANSPORT: "Transport",
    ExpenseKind.JASA: "Jasa",
    ExpenseKind.PAJAK_IZIN: "Pajak dan izin",
    ExpenseKind.BAHAN: "Bahan",
    ExpenseKind.LAIN_LAIN: "Lain-lain",
}


class PaymentMethod(enum.StrEnum):
    TUNAI = "TUNAI"
    TRANSFER = "TRANSFER"
    QRIS = "QRIS"
    KARTU = "KARTU"
    LAINNYA = "LAINNYA"


class ExpenseStatus(enum.StrEnum):
    WAITING = "WAITING"
    BOOKED = "BOOKED"  # the only one that counts
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"


class EventKind(enum.StrEnum):
    APPROVED = "APPROVED"
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"
    PAID = "PAID"


def invalid_transition() -> Conflict:
    return Conflict("This cost cannot make that move.", code="INVALID_EXPENSE_TRANSITION")


async def must_wait(session: AsyncSession, expense: Expense) -> bool:
    """More than the limit waits for somebody else, in one piece or in several: what one person booked without
    a decision for the same unit, campaign, day, kind and payee is added to it. One person's costs are judged
    one after the other."""
    if expense.amount > APPROVAL_ABOVE:
        return True
    await session.execute(_ONE_PERSON_AT_A_TIME, {"person": str(expense.recorded_by)})
    back = aliased(Expense)
    payee = None if expense.payee is None else expense.payee.lower()
    booked: Decimal | None = await session.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.recorded_by == expense.recorded_by,
            Expense.business_unit_id.is_not_distinct_from(expense.business_unit_id),
            Expense.campaign_id.is_not_distinct_from(expense.campaign_id),
            Expense.spent_on == expense.spent_on,
            Expense.kind == expense.kind,
            func.lower(Expense.payee).is_not_distinct_from(payee),
            Expense.status == ExpenseStatus.BOOKED.value,
            Expense.approval_required.is_(False),
            Expense.reverses_id.is_(None),
            ~exists(select(back.id).where(back.reverses_id == Expense.id)),
        )
    )
    return (booked or Decimal(0)) + expense.amount > APPROVAL_ABOVE


async def judge(session: AsyncSession, expense: Expense) -> None:
    waits = await must_wait(session, expense)
    expense.status = (ExpenseStatus.WAITING if waits else ExpenseStatus.BOOKED).value
    expense.approval_required = waits


async def add_once(session: AsyncSession, expense: Expense) -> bool:
    """False when the same key, or another row that takes back the same cost, was there first."""
    try:
        async with session.begin_nested():
            session.add(expense)
            await session.flush()
    except IntegrityError as error:
        if violated_constraint(error) in _ONCE:
            return False
        raise
    return True


async def is_taken_back(session: AsyncSession, expense: Expense) -> bool:
    return bool(await session.scalar(select(exists().where(Expense.reverses_id == expense.id))))


async def mirror_of(
    session: AsyncSession,
    original: Expense,
    *,
    reason: str,
    by: uuid.UUID,
    at: datetime,
    today: date,
    idempotency_key: str,
    request_fingerprint: str,
) -> Expense:
    """The row that takes ``original`` back: the same with the amount below zero, on the days of the original,
    or today where the month of such a day is locked."""

    async def day(of: date) -> date:
        return today if await is_locked(session, of) else of

    await hold_open(session, (original.spent_on, original.paid_on, today))
    return Expense(
        id=uuid.uuid4(),
        business_unit_id=original.business_unit_id,
        campaign_id=original.campaign_id,
        kind=original.kind,
        payee=original.payee,
        spent_on=await day(original.spent_on),
        due_on=original.due_on,
        paid_on=None if original.paid_on is None else await day(original.paid_on),
        payment_method=original.payment_method,
        status=ExpenseStatus.BOOKED.value,
        approval_required=original.approval_required,
        amount=-original.amount,
        currency_code=original.currency_code,
        note=reason,
        reverses_id=original.id,
        recorded_by=by,
        recorded_at=at,
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        version=1,
    )


async def happened(
    session: AsyncSession,
    expense: Expense,
    kind: EventKind,
    principal: Principal,
    at: datetime,
    *,
    note: str | None = None,
    own_request: bool | None = None,
) -> None:
    """What moved the cost, after the move itself is written: the database compares the two."""
    expense.version += 1
    await session.flush()
    session.add(
        ExpenseEvent(
            id=uuid.uuid4(),
            business_unit_id=expense.business_unit_id,
            expense_id=expense.id,
            kind=kind.value,
            note=note,
            own_request=own_request,
            step_up_at=None if own_request is None else principal.session.auth_time,
            actor_id=principal.user_id,
            created_at=at,
        )
    )
    await session.flush()


async def withdraw(session: AsyncSession, expense: Expense, principal: Principal, at: datetime) -> None:
    """``expense`` is locked and was written by ``principal``."""
    if expense.status != ExpenseStatus.WAITING:
        raise invalid_transition()
    expense.status = ExpenseStatus.WITHDRAWN.value
    await happened(session, expense, EventKind.WITHDRAWN, principal, at)
