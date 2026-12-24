"""KOPI BUKA TUTUP marketplace payouts (docs/phase-5/DESIGN.md sections 5.7 and 11).

Recording and listing need ``kopi.payouts.record`` (Finance, the Owner). Recording takes an
``Idempotency-Key``: the same key with the same body returns the first payout, a different body is a 409
``IDEMPOTENCY_KEY_REUSED``. A payout covers 1 to 62 business dates ending no later than today (400
``PAYOUT_PERIOD_INVALID``), of a marketplace channel (409 ``NOT_A_MARKETPLACE_CHANNEL``), and never overlaps
another payout of the channel (409 ``PAYOUT_PERIOD_OVERLAP``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_orders import IdempotencyKey
from app.api.v1.kopi_schemas import KopiPayoutIn, KopiPayoutListOut, KopiPayoutOut
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.payouts import PayoutInput, PayoutView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def payout_out(payout: PayoutView) -> KopiPayoutOut:
    return KopiPayoutOut(
        id=payout.id,
        business_unit_id=payout.business_unit_id,
        channel_id=payout.channel_id,
        channel_code=payout.channel_code,
        channel_name=payout.channel_name,
        period_start=payout.period_start,
        period_end=payout.period_end,
        amount=rupiah_text(payout.amount),
        expected=rupiah_text(payout.expected),
        difference=rupiah_text(payout.difference),
        currency_code=payout.currency_code,
        bank_reference=payout.bank_reference,
        note=payout.note,
        recorded_by=payout.recorded_by,
        recorded_at=payout.recorded_at,
    )


@router.get("/payouts", response_model=KopiPayoutListOut)
async def list_payouts(
    business_unit_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    channel_id: uuid.UUID | None = None,
) -> KopiPayoutListOut:
    """The unit's marketplace payouts, the latest period first, each with what was expected as of now."""
    payouts = await services.kopi_payouts.list(
        uow, principal, business_unit_id=business_unit_id, channel_id=channel_id
    )
    return KopiPayoutListOut(items=[payout_out(payout) for payout in payouts])


@router.post("/payouts", response_model=KopiPayoutOut, status_code=201)
async def record_payout(
    body: KopiPayoutIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiPayoutOut:
    """Record what a marketplace channel paid for a period of business dates."""
    payout = await services.kopi_payouts.record(
        uow,
        principal,
        PayoutInput(
            business_unit_id=body.business_unit_id,
            channel_id=body.channel_id,
            period_start=body.period_start,
            period_end=body.period_end,
            amount=Decimal(body.amount),
            bank_reference=body.bank_reference,
            note=body.note,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return payout_out(payout)
