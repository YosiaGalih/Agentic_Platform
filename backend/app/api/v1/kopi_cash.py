"""KOPI BUKA TUTUP cash drawer and day close (docs/phase-5/DESIGN.md sections 5.6 and 11).

Reading the drawer, the opening float and cash paid out need ``kopi.cash.record``; Owner deposits and
drawings need ``kopi.dayclose.manage``, to record and to reverse. Recording takes an ``Idempotency-Key``: the
same key with the same body returns the first entry, a different body is a 409 ``IDEMPOTENCY_KEY_REUSED``.
Previewing, closing and listing day closes need ``kopi.dayclose.manage``; closing takes step-up and an
``Idempotency-Key``. A closed business day takes no new or changed entry (409 ``DAY_CLOSED``).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_orders import IdempotencyKey
from app.api.v1.kopi_schemas import (
    MONEY_PATTERN,
    KopiAmountsOut,
    KopiCashIn,
    KopiCashMovementOut,
    KopiCashReverseIn,
    KopiDayCloseIn,
    KopiDayCloseListOut,
    KopiDayCloseOut,
    KopiDayClosePartsOut,
    KopiDayClosePreviewOut,
    KopiDrawerOut,
    KopiMaybeAmountsOut,
    KopiOrderRefOut,
    KopiUnpaidOrderOut,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.cash import CashInput, CashKind, CashMovementView
from app.domains.kopi.day_close import Amounts, DayCloseInput, DayCloseView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def movement_out(movement: CashMovementView) -> KopiCashMovementOut:
    return KopiCashMovementOut.model_validate(
        {
            "id": movement.id,
            "business_unit_id": movement.business_unit_id,
            "business_date": movement.business_date,
            "kind": movement.kind,
            "amount": rupiah_text(movement.amount),
            "reason": movement.reason,
            "status": movement.status,
            "source_type": movement.source_type,
            "source_id": movement.source_id,
            "recorded_by": movement.recorded_by,
            "recorded_at": movement.recorded_at,
            "reversed_by": movement.reversed_by,
            "reversed_at": movement.reversed_at,
            "reverse_reason": movement.reverse_reason,
            "version": movement.version,
        }
    )


# ---------------------------------------------------------------------- cash drawer
@router.get("/cash-movements", response_model=KopiDrawerOut)
async def list_cash_movements(
    business_unit_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_date: date | None = None,
) -> KopiDrawerOut:
    """The drawer of one business date (today by default), reversed entries included, oldest first."""
    drawer = await services.kopi_cash.list(
        uow, principal, business_unit_id=business_unit_id, business_date=business_date
    )
    return KopiDrawerOut(
        business_unit_id=drawer.business_unit_id,
        business_date=drawer.business_date,
        movements=[movement_out(movement) for movement in drawer.movements],
        truncated=drawer.truncated,
    )


@router.post("/cash-movements", status_code=201, response_model=KopiCashMovementOut)
async def record_cash_movement(
    body: KopiCashIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiCashMovementOut:
    """Record the opening float, cash paid from the drawer, or an Owner deposit or drawing, today."""
    movement = await services.kopi_cash.record(
        uow,
        principal,
        CashInput(
            business_unit_id=body.business_unit_id,
            kind=CashKind(body.kind),
            amount=Decimal(body.amount),
            reason=body.reason,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return movement_out(movement)


@router.post("/cash-movements/{movement_id}/reverse", response_model=KopiCashMovementOut)
async def reverse_cash_movement(
    movement_id: uuid.UUID,
    body: KopiCashReverseIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiCashMovementOut:
    """Reverse an entry recorded by mistake; it stays in the drawer as ``DIBALIK`` with its reason."""
    movement = await services.kopi_cash.reverse(uow, principal, movement_id, reason=body.reason)
    await uow.commit()
    return movement_out(movement)


# ---------------------------------------------------------------------- day close
def _amounts(amounts: Amounts) -> KopiAmountsOut:
    return KopiAmountsOut.model_validate(amounts.as_text())


def _maybe(values: dict[str, Decimal | None] | None) -> KopiMaybeAmountsOut | None:
    if values is None:
        return None
    return KopiMaybeAmountsOut.model_validate(
        {method: None if value is None else rupiah_text(value) for method, value in values.items()}
    )


def close_out(close: DayCloseView) -> KopiDayCloseOut:
    return KopiDayCloseOut(
        id=close.id,
        business_unit_id=close.business_unit_id,
        business_date=close.business_date,
        expected=_amounts(close.expected),
        counted=_amounts(close.counted),
        difference=_amounts(close.difference),
        note=close.note,
        closed_by=close.closed_by,
        closed_at=close.closed_at,
        closed_by_recorder=close.closed_by_recorder,
    )


@router.get("/day-closes", response_model=KopiDayCloseListOut)
async def list_day_closes(
    business_unit_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
) -> KopiDayCloseListOut:
    """The closes of the unit in a period of at most 366 days, newest first."""
    closes = await services.kopi_day_closes.list(
        uow, principal, business_unit_id=business_unit_id, start=start, end=end
    )
    return KopiDayCloseListOut(closes=[close_out(close) for close in closes])


@router.get("/day-closes/{business_date}/preview", response_model=KopiDayClosePreviewOut)
async def preview_day_close(
    business_date: date,
    business_unit_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    counted_cash: Annotated[str | None, Query(pattern=MONEY_PATTERN)] = None,
    counted_qris: Annotated[str | None, Query(pattern=MONEY_PATTERN)] = None,
    counted_transfer: Annotated[str | None, Query(pattern=MONEY_PATTERN)] = None,
) -> KopiDayClosePreviewOut:
    """What each method should hold on the date, what the close waits for, and the differences from the
    amounts counted so far; a closed date shows its close."""
    counted = {
        "cash": None if counted_cash is None else Decimal(counted_cash),
        "qris": None if counted_qris is None else Decimal(counted_qris),
        "transfer": None if counted_transfer is None else Decimal(counted_transfer),
    }
    view = await services.kopi_day_closes.preview(
        uow, principal, business_unit_id=business_unit_id, business_date=business_date, counted=counted
    )
    return KopiDayClosePreviewOut(
        business_unit_id=view.business_unit_id,
        business_date=view.business_date,
        closed=view.closed,
        close=None if view.close is None else close_out(view.close),
        expected=_amounts(view.expected),
        parts=KopiDayClosePartsOut.model_validate(
            {name: rupiah_text(getattr(view.parts, name)) for name in KopiDayClosePartsOut.model_fields}
        ),
        counted=_maybe(view.counted),
        differences=_maybe(view.differences),
        note_required=view.note_required,
        open_orders=[KopiOrderRefOut(id=order.id, number=order.number) for order in view.open_orders],
        unpaid_direct_orders=[
            KopiUnpaidOrderOut(id=order.id, number=order.number, remaining=rupiah_text(order.remaining))
            for order in view.unpaid_direct_orders
        ],
        closer_recorded=view.closer_recorded,
        unclosed_earlier_dates=list(view.unclosed_earlier_dates),
    )


@router.post("/day-closes", status_code=201, response_model=KopiDayCloseOut)
async def close_day(
    body: KopiDayCloseIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiDayCloseOut:
    """Close a business date with step-up; a difference on any method needs a note. A closed date never
    reopens: a correction is recorded on the current business date."""
    close = await services.kopi_day_closes.close(
        uow,
        principal,
        DayCloseInput(
            business_unit_id=body.business_unit_id,
            business_date=body.business_date,
            counted=Amounts(
                cash=Decimal(body.counted.cash),
                qris=Decimal(body.counted.qris),
                transfer=Decimal(body.counted.transfer),
            ),
            note=body.note,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return close_out(close)
