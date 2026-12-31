"""What a campaign cost (docs/phase-8/DESIGN.md section 4). Nobody pays anything here: it says what was paid.

The rows are costs of the company like any other (``app.domains.finance``) and follow its rules: more than the
limit waits for the Owner, a wrong one is taken back once and never changed, and a locked month takes nothing.
Only what is booked counts for the campaign; what waits stands beside it."""

from __future__ import annotations

import enum
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import rupiah_text
from app.domains.finance import ledger
from app.domains.finance.ledger import CURRENCY, RESOURCE_TYPE, ExpenseStatus, invalid_transition
from app.domains.finance.limits import COST_MAX, FIRST_DAY, NOTE_MAX
from app.domains.finance.months import ensure_open
from app.domains.finance.views import ExpenseView, expense_views
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_name, clean_reason
from app.domains.marketing.campaigns import campaign_units, costs_of, visible_campaign
from app.domains.publishing.units import require_in_unit
from app.infrastructure.models import Campaign, Expense

log = get_logger("kbt.marketing.costs")

LIST_LIMIT: Final = 500


class CostKind(enum.StrEnum):
    """The kinds a campaign has (``ledger.ExpenseKind`` has all of them)."""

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
class CostList:
    items: list[ExpenseView]
    truncated: bool
    spent: Decimal
    waiting: Decimal
    planned_cost: Decimal | None


def _reversed_already() -> Conflict:
    return Conflict("This cost was taken back already.", code="COST_ALREADY_REVERSED")


class CostService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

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
        costs = (await costs_of(session, [campaign.id]))[campaign.id]
        return CostList(
            items=await expense_views(session, found[:LIST_LIMIT]),
            truncated=len(found) > LIST_LIMIT,
            spent=costs.spent,
            waiting=costs.waiting,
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
    ) -> ExpenseView:
        """Key (400) → visible (404) → permission (403) → day, amount and note (400) → replay → month
        (409)."""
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
        await ensure_open(uow, principal, campaign.business_unit_id, (data.spent_on,), action=action)
        expense = Expense(
            id=uuid.uuid4(),
            business_unit_id=campaign.business_unit_id,
            campaign_id=campaign.id,
            kind=data.kind.value,
            payee=None,
            spent_on=data.spent_on,
            due_on=None,
            paid_on=data.spent_on,  # the form of a campaign asks for one day, and not how it was paid
            payment_method=None,
            amount=data.amount,
            currency_code=CURRENCY,
            note=note,
            reverses_id=None,
            recorded_by=principal.user_id,
            recorded_at=self._clock.now(),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            version=1,
        )
        await ledger.judge(session, expense)
        if not await ledger.add_once(session, expense):
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is None:
                raise key_reused()
            return replay
        self._audit(uow, principal, expense, "recorded", {"status": expense.status})
        return await self._shown(session, expense)

    async def withdraw(self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID) -> ExpenseView:
        """Whoever wrote it takes it off the table while it waits: visible (404) → permission, own (403) → it
        waits (409)."""
        session, action = uow.session, "marketing.cost.withdraw"
        expense = await self._locked(session, principal, expense_id, action)
        await self._may_record(principal, expense, action)
        if expense.recorded_by != principal.user_id:
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="not_the_recorder",
                error=PermissionDenied(),
                permission=Permission.MARKETING_COSTS_RECORD,
                business_unit_id=expense.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(expense.id),
            )
        await ledger.withdraw(session, expense, principal, self._clock.now())
        self._audit(uow, principal, expense, "withdrawn")
        return await self._shown(session, expense)

    async def reverse(
        self,
        uow: UnitOfWork,
        principal: Principal,
        expense_id: uuid.UUID,
        *,
        reason: str,
        idempotency_key: str,
    ) -> ExpenseView:
        """Key (400) → visible (404) → permission (403) → reason (400) → replay → it counts (409) → step-up
        (401) when the Owner had to decide it → once (409)."""
        check_idempotency_key(idempotency_key)
        session, action = uow.session, "marketing.cost.reverse"
        original = await self._locked(session, principal, expense_id, action)
        await self._may_record(principal, original, action)
        counts = original.status == ExpenseStatus.BOOKED
        if counts and original.approval_required:
            await require_in_unit(
                principal,
                original,
                Permission.FINANCE_EXPENSES_APPROVE,
                resource_type=RESOURCE_TYPE,
                authorizer=self._authorizer,
                action=action,
            )
        cleaned = clean_reason(reason)
        fingerprint = payload_hash({"reverses_id": str(original.id), "reason": cleaned})
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if not counts:
            raise invalid_transition()
        if original.approval_required and not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        back = await ledger.mirror_of(
            session,
            original,
            reason=cleaned,
            by=principal.user_id,
            at=self._clock.now(),
            today=jakarta_today(self._clock),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        if not await ledger.add_once(session, back):
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is None:
                raise _reversed_already()
            return replay
        self._audit(uow, principal, original, "reversed", {"step_up": original.approval_required})
        return await self._shown(session, original)

    # ------------------------------------------------------------------ helpers
    async def _locked(
        self, session: AsyncSession, principal: Principal, expense_id: uuid.UUID, action: str
    ) -> Expense:
        """A cost of a campaign the person sees the costs of. The company's other costs are missing here."""
        units = await campaign_units(
            principal, None, Permission.MARKETING_COSTS_READ, authorizer=self._authorizer, action=action
        )
        expense: Expense | None = await session.scalar(
            select(Expense)
            .where(
                Expense.id == expense_id,
                Expense.business_unit_id.in_(units),
                Expense.campaign_id.is_not(None),
                Expense.reverses_id.is_(None),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if expense is None:
            raise NotFound()
        return expense

    async def _may_record(self, principal: Principal, row: Campaign | Expense, action: str) -> None:
        await require_in_unit(
            principal,
            row,
            Permission.MARKETING_COSTS_RECORD,
            resource_type="campaign" if isinstance(row, Campaign) else RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

    async def _replay(
        self, session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> ExpenseView | None:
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
        return await self._shown(session, original, replayed=True)

    @staticmethod
    async def _shown(session: AsyncSession, expense: Expense, *, replayed: bool = False) -> ExpenseView:
        [view] = await expense_views(session, [expense], replayed=replayed)
        return view

    @staticmethod
    def _audit(
        uow: UnitOfWork,
        principal: Principal,
        expense: Expense,
        step: str,
        more: dict[str, Any] | None = None,
    ) -> None:
        uow.record(
            event(
                principal,
                action=f"marketing.cost.{step}",
                resource_type=RESOURCE_TYPE,
                resource_id=expense.id,
                business_unit_id=expense.business_unit_id,
                metadata={"kind": expense.kind, "amount": rupiah_text(expense.amount)} | (more or {}),
            )
        )
