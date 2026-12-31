"""What a campaign cost (docs/phase-8/DESIGN.md section 4). A cost is recorded once and never changed; a
wrong one is taken back once, on the day it was booked on, so that the total of every month is right. Nobody
pays anything here: it says what was paid.

The costs of the finance module (Phase 9) are rows of the same table."""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.records import check_idempotency_key, event, key_reused, violated_constraint
from app.domains.kopi.text import clean_name, clean_reason
from app.domains.marketing.campaigns import (
    COST_MAX,
    FIRST_DAY,
    campaign_units,
    spent_of,
    visible_campaign,
)
from app.domains.publishing.units import require_in_unit
from app.domains.publishing.views import Person
from app.infrastructure.models import Campaign, Expense

RESOURCE_TYPE: Final = "expense"
NOTE_MAX: Final = 300
LIST_LIMIT: Final = 500
_ONCE: Final = frozenset({"uq_expenses_idempotency", "uq_expenses_reverses"})


class CostKind(enum.StrEnum):
    IKLAN = "IKLAN"
    JASA = "JASA"
    BAHAN = "BAHAN"
    LAIN_LAIN = "LAIN_LAIN"


@dataclass(frozen=True)
class CostInput:
    kind: CostKind
    spent_on: date
    amount: Decimal
    note: str | None


@dataclass(frozen=True)
class Reversal:
    by: Person
    at: datetime
    reason: str


@dataclass(frozen=True)
class CostView:
    expense: Expense
    recorded_by: Person
    reversal: Reversal | None
    replayed: bool = False


@dataclass(frozen=True)
class CostList:
    items: list[CostView]
    truncated: bool
    spent: Decimal
    planned_cost: Decimal | None


async def _views(session: AsyncSession, expenses: list[Expense], *, replayed: bool = False) -> list[CostView]:
    backs = {
        back.reverses_id: back
        for back in await session.scalars(
            select(Expense).where(Expense.reverses_id.in_([expense.id for expense in expenses]))
        )
    }
    people = {row.recorded_by for row in [*expenses, *backs.values()]}
    names = await user_names(session, people)

    def reversal(back: Expense | None) -> Reversal | None:
        if back is None:
            return None
        by = Person(back.recorded_by, names.get(back.recorded_by, ""))
        return Reversal(by, back.recorded_at, back.note or "")

    return [
        CostView(
            expense=expense,
            recorded_by=Person(expense.recorded_by, names.get(expense.recorded_by, "")),
            reversal=reversal(backs.get(expense.id)),
            replayed=replayed,
        )
        for expense in expenses
    ]


def _reversed_already() -> Conflict:
    return Conflict("This cost was taken back already.", code="COST_ALREADY_REVERSED")


class CostService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(self, uow: UnitOfWork, principal: Principal, campaign_id: uuid.UUID) -> CostList:
        """The last day first; what was taken back stays in the list and out of the sum."""
        session, action = uow.session, "marketing.cost.list"
        campaign = await visible_campaign(
            session, principal, campaign_id, authorizer=self._authorizer, action=action
        )
        await require_in_unit(
            principal,
            campaign,
            Permission.MARKETING_COSTS_READ,
            resource_type="campaign",
            authorizer=self._authorizer,
            action=action,
        )
        found = (
            await session.scalars(
                select(Expense)
                .where(Expense.campaign_id == campaign.id, Expense.reverses_id.is_(None))
                .order_by(Expense.spent_on.desc(), Expense.recorded_at.desc(), Expense.id)
                .limit(LIST_LIMIT + 1)
            )
        ).all()
        return CostList(
            items=await _views(session, list(found[:LIST_LIMIT])),
            truncated=len(found) > LIST_LIMIT,
            spent=(await spent_of(session, [campaign.id])).get(campaign.id, Decimal(0)),
            planned_cost=campaign.planned_cost,
        )

    async def record(
        self,
        uow: UnitOfWork,
        principal: Principal,
        campaign_id: uuid.UUID,
        data: CostInput,
        *,
        idempotency_key: str,
    ) -> CostView:
        """Key (400) → visible (404) → permission (403) → day, amount and note (400) → replay."""
        check_idempotency_key(idempotency_key)
        session, action = uow.session, "marketing.cost.record"
        campaign = await visible_campaign(
            session, principal, campaign_id, authorizer=self._authorizer, action=action
        )
        await self._may_record(principal, campaign, action)
        refused = []
        if data.amount > COST_MAX:
            refused.append(FieldError(field="amount", code="OUT_OF_RANGE"))
        if not FIRST_DAY <= data.spent_on <= jakarta_today(self._clock):
            refused.append(FieldError(field="spent_on", code="OUT_OF_RANGE"))
        if refused:
            raise ValidationFailed(field_errors=refused)
        note = None
        if data.note is not None and data.note.strip():
            note = clean_name(data.note, field="note", max_length=NOTE_MAX)
        fingerprint = payload_hash(
            {
                "campaign_id": str(campaign.id),
                "kind": data.kind.value,
                "spent_on": data.spent_on.isoformat(),
                "amount": rupiah_text(data.amount),
                "note": note,
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        expense = Expense(
            id=uuid.uuid4(),
            business_unit_id=campaign.business_unit_id,
            campaign_id=campaign.id,
            kind=data.kind.value,
            spent_on=data.spent_on,
            amount=data.amount,
            currency_code="IDR",
            note=note,
            reverses_id=None,
            recorded_by=principal.user_id,
            recorded_at=self._clock.now(),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        if not await self._added(session, expense):
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is None:
                raise key_reused()
            return replay
        self._audit(uow, principal, expense, "recorded")
        [view] = await _views(session, [expense])
        return view

    async def reverse(
        self,
        uow: UnitOfWork,
        principal: Principal,
        expense_id: uuid.UUID,
        *,
        reason: str,
        idempotency_key: str,
    ) -> CostView:
        """Key (400) → visible (404) → permission (403) → reason (400) → replay → once (409)."""
        check_idempotency_key(idempotency_key)
        session, action = uow.session, "marketing.cost.reverse"
        units = await campaign_units(
            principal, None, Permission.MARKETING_COSTS_READ, authorizer=self._authorizer, action=action
        )
        original: Expense | None = await session.scalar(
            select(Expense).where(
                Expense.id == expense_id, Expense.business_unit_id.in_(units), Expense.reverses_id.is_(None)
            )
        )
        if original is None:
            raise NotFound()
        await self._may_record(principal, original, action)
        cleaned = clean_reason(reason)
        fingerprint = payload_hash({"reverses_id": str(original.id), "reason": cleaned})
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        back = Expense(
            id=uuid.uuid4(),
            business_unit_id=original.business_unit_id,
            campaign_id=original.campaign_id,
            kind=original.kind,
            spent_on=original.spent_on,
            amount=-original.amount,
            currency_code=original.currency_code,
            note=cleaned,
            reverses_id=original.id,
            recorded_by=principal.user_id,
            recorded_at=self._clock.now(),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        if not await self._added(session, back):
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is None:
                raise _reversed_already()
            return replay
        self._audit(uow, principal, original, "reversed")
        [view] = await _views(session, [original])
        return view

    # ------------------------------------------------------------------ helpers
    async def _may_record(self, principal: Principal, row: Campaign | Expense, action: str) -> None:
        await require_in_unit(
            principal,
            row,
            Permission.MARKETING_COSTS_RECORD,
            resource_type="campaign" if isinstance(row, Campaign) else RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

    async def _added(self, session: AsyncSession, expense: Expense) -> bool:
        """False when the same key, or another reversal of the same cost, was there first."""
        try:
            async with session.begin_nested():
                session.add(expense)
                await session.flush()
        except IntegrityError as error:
            if violated_constraint(error) in _ONCE:
                return False
            raise
        return True

    async def _replay(
        self, session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> CostView | None:
        """What this person already did with this key: the cost, or the cost that was taken back."""
        known: Expense | None = await session.scalar(
            select(Expense).where(
                Expense.recorded_by == principal.user_id, Expense.idempotency_key == idempotency_key
            )
        )
        if known is None:
            return None
        if known.request_fingerprint != fingerprint:
            raise key_reused()
        original = known if known.reverses_id is None else await session.get_one(Expense, known.reverses_id)
        [view] = await _views(session, [original], replayed=True)
        return view

    def _audit(self, uow: UnitOfWork, principal: Principal, expense: Expense, step: str) -> None:
        uow.record(
            event(
                principal,
                action=f"marketing.cost.{step}",
                resource_type=RESOURCE_TYPE,
                resource_id=expense.id,
                business_unit_id=expense.business_unit_id,
                metadata={"kind": expense.kind, "amount": rupiah_text(expense.amount)},
            )
        )
