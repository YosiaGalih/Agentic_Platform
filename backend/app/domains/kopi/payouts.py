"""Marketplace payouts (docs/phase-5/DESIGN.md section 5.7; IMPLEMENTATION_PLAN.md Task 13).

Finance or the Owner (``kopi.payouts.record``) records what a marketplace channel paid into the bank for a
period of business dates: 1 to 62 days, ending no later than the unit's current business date. Periods of
one channel never overlap; the channel's advisory lock is held while that is checked.

What the channel should have paid is computed in SQL, never stored: the totals of its ``DIKONFIRMASI`` and
``SELESAI`` orders dated in the period less their platform fee snapshot, less the ``COMPLETED`` refunds paid
back through the marketplace for those orders. The difference is received less expected (the real
commission can differ from the channel's percent). ``MARKETPLACE`` payments of a covered date count as
verified (section 5.4).
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, Conflict, FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.channels import ChannelKind
from app.domains.kopi.costing import difference
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_note, clean_reference
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import KopiChannel, KopiMarketplacePayout

RESOURCE_TYPE = "kopi_marketplace_payout"
MAX_PAYOUT_DAYS = 62
LIST_LIMIT = 200


class PayoutPeriodInvalid(AppError):
    status_code, code, message = (
        400,
        "PAYOUT_PERIOD_INVALID",
        "A payout covers 1 to 62 business days and ends no later than today.",
    )


@dataclass(frozen=True, slots=True)
class PayoutInput:
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    period_start: date
    period_end: date
    amount: Decimal
    bank_reference: str
    note: str | None


@dataclass(frozen=True, slots=True)
class PayoutView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    channel_code: str
    channel_name: str
    period_start: date
    period_end: date
    amount: Decimal
    expected: Decimal
    difference: Decimal
    currency_code: str
    bank_reference: str
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime


# What a marketplace channel should have paid for its orders dated :start to :end (section 5.7).
EXPECTED_SQL = """
    WITH sold AS (
        SELECT o.id, o.total, o.platform_fee FROM app.kopi_orders o
        WHERE o.business_unit_id = :unit AND o.channel_id = :channel
          AND o.business_date BETWEEN :start AND :end AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    )
    SELECT coalesce((SELECT sum(total - platform_fee) FROM sold), 0)
         - coalesce((
             SELECT sum(r.amount) FROM app.kopi_refunds r JOIN sold ON sold.id = r.order_id
             WHERE r.status = 'COMPLETED' AND r.method = 'MARKETPLACE'
         ), 0) AS expected
"""
_EXPECTED = text(EXPECTED_SQL)
_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_OVERLAP = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM app.kopi_marketplace_payouts
        WHERE channel_id = :channel AND period_start <= :end AND period_end >= :start
    )
    """
)


async def expected_payout(
    session: AsyncSession, unit: uuid.UUID, channel: uuid.UUID, start: date, end: date
) -> Decimal:
    row = await session.execute(_EXPECTED, {"unit": unit, "channel": channel, "start": start, "end": end})
    return Decimal(row.scalar_one())


def check_payout_period(start: date, end: date, today: date) -> None:
    if end < start or end > today or end - start >= timedelta(days=MAX_PAYOUT_DAYS):
        raise PayoutPeriodInvalid()


def not_a_marketplace_channel() -> Conflict:
    return Conflict("Payouts are recorded for marketplace channels only.", code="NOT_A_MARKETPLACE_CHANNEL")


def period_overlap() -> Conflict:
    return Conflict(
        "This channel already has a payout for part of this period.", code="PAYOUT_PERIOD_OVERLAP"
    )


class PayoutService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self, uow: UnitOfWork, principal: Principal, data: PayoutInput, *, idempotency_key: str
    ) -> PayoutView:
        """Key (400) → permission (403) → unit (409) → text, period, channel (400) → replay → marketplace
        channel (409) → the channel's lock → no overlap (409)."""
        action = "kopi.payout.record"
        check_idempotency_key(idempotency_key)
        session = uow.session
        unit = data.business_unit_id
        await self._authorizer.units_for(principal, Permission.KOPI_PAYOUTS_RECORD, unit, action=action)
        await require_kopi_unit(session, unit)
        reference = clean_reference(data.bank_reference, field="bank_reference")
        note = clean_note(data.note)
        today = await current_business_date(session, unit, self._clock)
        check_payout_period(data.period_start, data.period_end, today)
        channel = (
            await session.execute(
                select(KopiChannel).where(
                    KopiChannel.id == data.channel_id, KopiChannel.business_unit_id == unit
                )
            )
        ).scalar_one_or_none()
        if channel is None:
            raise ValidationFailed(field_errors=[FieldError(field="channel_id", code="unknown")])
        fingerprint = payload_hash(
            {
                "business_unit_id": str(unit),
                "channel_id": str(channel.id),
                "period_start": data.period_start.isoformat(),
                "period_end": data.period_end.isoformat(),
                "amount": rupiah_text(data.amount),
                "bank_reference": reference,
                "note": note,
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return await self._view(session, replay, channel)
        if channel.kind != ChannelKind.MARKETPLACE:
            raise not_a_marketplace_channel()
        await session.execute(_LOCK, {"key": f"kopi-payout:{channel.id}"})
        overlap = {"channel": channel.id, "start": data.period_start, "end": data.period_end}
        if (await session.execute(_OVERLAP, overlap)).scalar_one():
            raise period_overlap()
        payout = KopiMarketplacePayout(
            id=uuid.uuid4(),
            business_unit_id=unit,
            channel_id=channel.id,
            period_start=data.period_start,
            period_end=data.period_end,
            amount=data.amount,
            currency_code="IDR",
            bank_reference=reference,
            note=note,
            recorded_by=principal.user_id,
            recorded_at=self._clock.now(),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(payout)
                await session.flush()
        except IntegrityError:
            # The same key, committed meanwhile by the same person (a double tap).
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return await self._view(session, replay, channel)
            raise
        view = await self._view(session, payout, channel)
        uow.record(
            event(
                principal,
                action="kopi.payout.recorded",
                resource_type=RESOURCE_TYPE,
                resource_id=payout.id,
                business_unit_id=unit,
                metadata={
                    "channel_id": str(channel.id),
                    "period_start": payout.period_start.isoformat(),
                    "period_end": payout.period_end.isoformat(),
                    "amount": rupiah_text(view.amount),
                    "expected": rupiah_text(view.expected),
                    "difference": rupiah_text(view.difference),
                },
            )
        )
        return view

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        channel_id: uuid.UUID | None = None,
    ) -> builtins.list[PayoutView]:
        """The unit's payouts (of one channel when asked), the latest period first, each with what was
        expected as of now."""
        await self._authorizer.units_for(
            principal, Permission.KOPI_PAYOUTS_RECORD, business_unit_id, action="kopi.payout.list"
        )
        return await payouts_of(uow.session, business_unit_id, channel_id=channel_id)

    async def _view(
        self, session: AsyncSession, payout: KopiMarketplacePayout, channel: KopiChannel
    ) -> PayoutView:
        expected = await expected_payout(
            session, payout.business_unit_id, payout.channel_id, payout.period_start, payout.period_end
        )
        return _view(payout, channel, expected)

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> KopiMarketplacePayout | None:
        existing = (
            await session.execute(
                select(KopiMarketplacePayout).where(
                    KopiMarketplacePayout.recorded_by == principal.user_id,
                    KopiMarketplacePayout.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise key_reused()
        return existing


async def payouts_of(
    session: AsyncSession,
    unit: uuid.UUID,
    *,
    channel_id: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
) -> list[PayoutView]:
    """Payouts of the unit (of one channel; overlapping ``start``..``end``), the latest period first, at
    most ``LIST_LIMIT``."""
    query = (
        select(KopiMarketplacePayout, KopiChannel)
        .join(KopiChannel, KopiChannel.id == KopiMarketplacePayout.channel_id)
        .where(KopiMarketplacePayout.business_unit_id == unit)
        .order_by(KopiMarketplacePayout.period_start.desc(), KopiChannel.code, KopiMarketplacePayout.id)
        .limit(LIST_LIMIT)
    )
    if channel_id is not None:
        query = query.where(KopiMarketplacePayout.channel_id == channel_id)
    if start is not None and end is not None:
        query = query.where(
            KopiMarketplacePayout.period_start <= end, KopiMarketplacePayout.period_end >= start
        )
    rows = (await session.execute(query)).all()
    views = []
    for payout, channel in rows:
        expected = await expected_payout(
            session, unit, payout.channel_id, payout.period_start, payout.period_end
        )
        views.append(_view(payout, channel, expected))
    return views


def _view(payout: KopiMarketplacePayout, channel: KopiChannel, expected: Decimal) -> PayoutView:
    return PayoutView(
        id=payout.id,
        business_unit_id=payout.business_unit_id,
        channel_id=payout.channel_id,
        channel_code=channel.code,
        channel_name=channel.name,
        period_start=payout.period_start,
        period_end=payout.period_end,
        amount=payout.amount,
        expected=expected,
        difference=difference(expected, payout.amount),
        currency_code=payout.currency_code,
        bank_reference=payout.bank_reference,
        note=payout.note,
        recorded_by=payout.recorded_by,
        recorded_at=payout.recorded_at,
    )
