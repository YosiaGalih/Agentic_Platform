"""Costs and bills (docs/phase-9/DESIGN.md section 4). Nobody pays anything here: it says what was or will be
paid.

* Written with ``finance.expenses.record`` for a unit, or for the whole company by a company role. A cost has
  the day it belongs to (its month in the result) and either the day and way it was paid (its month in the
  cash flow) or the day it is due: then it is a bill, and is paid once.
* What ``ledger.must_wait`` says waits until ``finance.expenses.approve`` (the Owner) decides it with step-up.
  Nobody decides their own, except the global Owner, which the event and the audit log record
  (``own_request``). Its writer may withdraw it.
* Never changed: a wrong one is taken back by a second row; one that needed a decision, by who decides, with
  step-up.
* A month that is locked takes none of this (``months.ensure_open``).
* Audit ``finance.expense.recorded|approved|declined|withdrawn|paid|reversed``: kind, amount and state, never
  the payee, the note or a reason."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import rupiah_text
from app.domains.finance import ledger
from app.domains.finance.ledger import (
    CURRENCY,
    RESOURCE_TYPE,
    EventKind,
    ExpenseKind,
    ExpenseStatus,
    PaymentMethod,
    invalid_transition,
)
from app.domains.finance.limits import AHEAD, COST_MAX, DUE_AHEAD, FIRST_DAY, NOTE_MAX, PAYEE_MAX
from app.domains.finance.months import ensure_open
from app.domains.finance.scope import Scope, require_on, scope_for
from app.domains.finance.views import ExpenseView, expense_views
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.kopi.records import check_idempotency_key, check_period, event, key_reused
from app.domains.kopi.text import clean_name, clean_reason
from app.infrastructure.models import Expense

log = get_logger("kbt.finance.expenses")

LIST_LIMIT: Final = 500

type View = Literal["ALL", "WAITING", "BILLS"]
type Day = Literal["SPENT", "PAID"]


@dataclass(frozen=True)
class ExpenseInput:
    business_unit_id: uuid.UUID | None  # none: the whole company
    kind: ExpenseKind
    amount: Decimal
    spent_on: date
    due_on: date | None
    paid_on: date | None
    payment_method: PaymentMethod | None
    payee: str | None
    note: str | None


@dataclass(frozen=True)
class ExpenseList:
    items: builtins.list[ExpenseView]
    truncated: bool
    booked: Decimal  # what counts, with what was taken back below zero
    waiting: Decimal


def already_reversed() -> Conflict:
    return Conflict("This cost was taken back already.", code="EXPENSE_ALREADY_REVERSED")


def _checked(data: ExpenseInput, today: date) -> tuple[str, str | None]:
    """The payee and the note as they are kept, or every field that is wrong at once."""
    refused: list[FieldError] = []

    def refuse(field: str, code: str) -> None:
        refused.append(FieldError(field=field, code=code))

    if data.kind is ExpenseKind.BAHAN:
        refuse("kind", "NOT_HERE")
    if data.amount > COST_MAX:
        refuse("amount", "OUT_OF_RANGE")
    if not FIRST_DAY <= data.spent_on <= today + AHEAD:
        refuse("spent_on", "OUT_OF_RANGE")
    if data.paid_on is not None:
        if not FIRST_DAY <= data.paid_on <= today:
            refuse("paid_on", "OUT_OF_RANGE")
        if data.payment_method is None:
            refuse("payment_method", "required")
        if data.due_on is not None:
            refuse("due_on", "PAID_ALREADY")
    else:
        if data.payment_method is not None:
            refuse("payment_method", "NOT_PAID_YET")
        if data.due_on is None:
            refuse("due_on", "required")
        elif not FIRST_DAY <= data.due_on <= today + DUE_AHEAD:
            refuse("due_on", "OUT_OF_RANGE")
    payee, note = "", None
    try:
        if data.payee is None or not data.payee.strip():
            refuse("payee", "required")
        else:
            payee = " ".join(clean_name(data.payee, field="payee", max_length=PAYEE_MAX).split())
        if data.note is not None and data.note.strip():
            note = clean_name(data.note, field="note", max_length=NOTE_MAX)
        elif data.kind is ExpenseKind.LAIN_LAIN:
            refuse("note", "required")
    except ValidationFailed as error:
        refused.extend(error.field_errors or [])
    if refused:
        raise ValidationFailed(field_errors=refused)
    return payee, note


async def visible_expense(
    session: AsyncSession,
    principal: Principal,
    expense_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Expense:
    """A cost the person may read. Another unit's, the company's and the rows that take something back are
    missing."""
    scope = await scope_for(principal, Permission.FINANCE_READ, authorizer=authorizer, action=action)
    statement = select(Expense).where(
        Expense.id == expense_id, Expense.reverses_id.is_(None), scope.rows(Expense.business_unit_id)
    )
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    expense: Expense | None = await session.scalar(statement)
    if expense is None:
        raise NotFound()
    return expense


class ExpenseService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None = None,
        company: bool = False,
        view: View = "ALL",
        kind: ExpenseKind | None = None,
        start: date | None = None,
        end: date | None = None,
        by: Day = "SPENT",
    ) -> ExpenseList:
        """The newest day first; bills by the day they are due. A cost that was taken back inside the period
        is listed with it, whenever it was written, so that the rows explain the sum."""
        scope = await scope_for(
            principal,
            Permission.FINANCE_READ,
            business_unit_id=business_unit_id,
            company=company,
            authorizer=self._authorizer,
            action="finance.expense.list",
        )
        if start is not None and end is not None:
            check_period(start, end)
        session, back = uow.session, aliased(Expense)
        taken_back = exists().where(back.reverses_id == Expense.id)

        def inside(row: Any) -> ColumnElement[bool]:
            day = row.spent_on if by == "SPENT" else row.paid_on
            return and_(
                day.is_not(None) if start is None else day >= start,
                day.is_not(None) if end is None else day <= end,
            )

        rows = [scope.rows(Expense.business_unit_id)]
        if kind is not None:
            rows.append(Expense.kind == kind.value)
        if view == "WAITING":
            rows.append(Expense.status == ExpenseStatus.WAITING.value)
        elif view == "BILLS":
            rows += [Expense.status == ExpenseStatus.BOOKED.value, Expense.paid_on.is_(None), ~taken_back]
        listed = [
            *rows,
            Expense.reverses_id.is_(None),
            or_(inside(Expense), exists().where(back.reverses_id == Expense.id, inside(back))),
        ]
        if view == "BILLS":
            rows.append(Expense.reverses_id.is_(None))
        order = [Expense.due_on] if view == "BILLS" else [Expense.spent_on.desc(), Expense.recorded_at.desc()]
        found = (
            await session.scalars(
                select(Expense).where(*listed).order_by(*order, Expense.id).limit(LIST_LIMIT + 1)
            )
        ).all()
        counted = await session.execute(
            select(Expense.status, func.sum(Expense.amount))
            .where(*rows, inside(Expense))
            .group_by(Expense.status)
        )
        sums: dict[str, Decimal] = dict(counted.all())
        return ExpenseList(
            items=await expense_views(session, found[:LIST_LIMIT]),
            truncated=len(found) > LIST_LIMIT,
            booked=sums.get(ExpenseStatus.BOOKED.value, Decimal(0)),
            waiting=sums.get(ExpenseStatus.WAITING.value, Decimal(0)),
        )

    async def get(self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID) -> ExpenseView:
        expense = await visible_expense(
            uow.session, principal, expense_id, authorizer=self._authorizer, action="finance.expense.read"
        )
        return await self._shown(uow.session, expense)

    # ------------------------------------------------------------------ writing
    async def record(
        self, uow: UnitOfWork, principal: Principal, data: ExpenseInput, *, idempotency_key: str
    ) -> ExpenseView:
        """Key (400) → unit or company (403) → fields (400) → replay → month (409) → does it wait."""
        check_idempotency_key(idempotency_key)
        session, action, unit = uow.session, "finance.expense.record", data.business_unit_id
        scope: Scope = await scope_for(
            principal,
            Permission.FINANCE_EXPENSES_RECORD,
            business_unit_id=unit,
            company=unit is None,
            authorizer=self._authorizer,
            action=action,
        )
        payee, note = _checked(data, jakarta_today(self._clock))
        days = {"spent_on": data.spent_on, "due_on": data.due_on, "paid_on": data.paid_on}
        fingerprint = payload_hash(
            {
                "business_unit_id": None if unit is None else str(unit),
                "kind": data.kind.value,
                "amount": rupiah_text(data.amount),
                "payment_method": None if data.payment_method is None else data.payment_method.value,
                "payee": payee,
                "note": note,
            }
            | {name: None if day is None else day.isoformat() for name, day in days.items()}
        )
        replay = await self._replay(session, principal, scope, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        await ensure_open(uow, principal, unit, (data.spent_on, data.paid_on), action=action)
        expense = Expense(
            id=uuid.uuid4(),
            business_unit_id=unit,
            campaign_id=None,
            kind=data.kind.value,
            payee=payee,
            payment_method=None if data.payment_method is None else data.payment_method.value,
            amount=data.amount,
            currency_code=CURRENCY,
            note=note,
            reverses_id=None,
            recorded_by=principal.user_id,
            recorded_at=self._clock.now(),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            version=1,
            **days,
        )
        await ledger.judge(session, expense)
        if not await ledger.add_once(session, expense):
            replay = await self._replay(session, principal, scope, idempotency_key, fingerprint)
            if replay is None:
                raise key_reused()
            return replay
        self._audit(uow, principal, expense, "recorded")
        return await self._shown(session, expense)

    async def approve(self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID) -> ExpenseView:
        return await self._decide(uow, principal, expense_id, EventKind.APPROVED, None)

    async def decline(
        self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID, *, reason: str
    ) -> ExpenseView:
        return await self._decide(uow, principal, expense_id, EventKind.DECLINED, reason)

    async def withdraw(self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID) -> ExpenseView:
        """Only whoever wrote it, while it waits."""
        session, action = uow.session, "finance.expense.withdraw"
        expense = await self._locked(session, principal, expense_id, action)
        await self._require(principal, expense, Permission.FINANCE_EXPENSES_RECORD, action)
        if expense.recorded_by != principal.user_id:
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="not_the_recorder",
                error=PermissionDenied(),
                permission=Permission.FINANCE_EXPENSES_RECORD,
                business_unit_id=expense.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(expense.id),
            )
        await ledger.withdraw(session, expense, principal, self._clock.now())
        self._audit(uow, principal, expense, "withdrawn")
        return await self._shown(session, expense)

    async def pay(
        self,
        uow: UnitOfWork,
        principal: Principal,
        expense_id: uuid.UUID,
        *,
        paid_on: date,
        payment_method: PaymentMethod,
    ) -> ExpenseView:
        """A bill was paid: visible (404) → permission (403) → day (400) → a bill that counts (409) → month
        (409)."""
        session, action = uow.session, "finance.expense.pay"
        expense = await self._locked(session, principal, expense_id, action)
        await self._require(principal, expense, Permission.FINANCE_EXPENSES_RECORD, action)
        if not FIRST_DAY <= paid_on <= jakarta_today(self._clock):
            raise ValidationFailed(field_errors=[FieldError(field="paid_on", code="OUT_OF_RANGE")])
        if (
            expense.status != ExpenseStatus.BOOKED
            or expense.paid_on is not None
            or await ledger.is_taken_back(session, expense)
        ):
            raise invalid_transition()
        await ensure_open(uow, principal, expense.business_unit_id, (paid_on,), action=action)
        expense.paid_on, expense.payment_method = paid_on, payment_method.value
        await ledger.happened(session, expense, EventKind.PAID, principal, self._clock.now())
        self._audit(uow, principal, expense, "paid", {"paid_on": paid_on.isoformat()})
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
        (401) when it needed a decision → once (409)."""
        check_idempotency_key(idempotency_key)
        session, action = uow.session, "finance.expense.reverse"
        original = await self._locked(session, principal, expense_id, action)
        decided = original.approval_required
        needed = Permission.FINANCE_EXPENSES_APPROVE if decided else Permission.FINANCE_EXPENSES_RECORD
        counts = original.status == ExpenseStatus.BOOKED
        await self._require(
            principal, original, needed if counts else Permission.FINANCE_EXPENSES_RECORD, action
        )
        cleaned = clean_reason(reason)
        fingerprint = payload_hash({"reverses_id": str(original.id), "reason": cleaned})
        scope = await scope_for(
            principal, Permission.FINANCE_READ, authorizer=self._authorizer, action=action
        )
        replay = await self._replay(session, principal, scope, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if not counts:
            raise invalid_transition()
        if decided:
            self._step_up(principal, action)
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
            replay = await self._replay(session, principal, scope, idempotency_key, fingerprint)
            if replay is None:
                raise already_reversed()
            return replay
        self._audit(
            uow,
            principal,
            original,
            "reversed",
            {"step_up": decided, "counted_on": back.spent_on.isoformat()},
        )
        return await self._shown(session, original)

    # ------------------------------------------------------------------ helpers
    async def _decide(
        self,
        uow: UnitOfWork,
        principal: Principal,
        expense_id: uuid.UUID,
        decision: EventKind,
        reason: str | None,
    ) -> ExpenseView:
        """Visible (404) → permission (403) → reason (400) → it waits (409) → not one's own (409
        ``SELF_APPROVAL``) → step-up (401)."""
        session = uow.session
        approved = decision is EventKind.APPROVED
        action = f"finance.expense.{'approve' if approved else 'decline'}"
        expense = await self._locked(session, principal, expense_id, action)
        await self._require(principal, expense, Permission.FINANCE_EXPENSES_APPROVE, action)
        cleaned = None if reason is None else clean_reason(reason)
        if expense.status != ExpenseStatus.WAITING:
            raise invalid_transition()
        own = expense.recorded_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Someone other than its writer decides a cost.", code="SELF_APPROVAL"),
                business_unit_id=expense.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(expense.id),
            )
        self._step_up(principal, action)
        expense.status = (ExpenseStatus.BOOKED if approved else ExpenseStatus.DECLINED).value
        await ledger.happened(
            session, expense, decision, principal, self._clock.now(), note=cleaned, own_request=own
        )
        step = "approved" if approved else "declined"
        self._audit(uow, principal, expense, step, {"step_up": True, "own_request": own})
        return await self._shown(session, expense)

    def _step_up(self, principal: Principal, action: str) -> None:
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()

    async def _locked(
        self, session: AsyncSession, principal: Principal, expense_id: uuid.UUID, action: str
    ) -> Expense:
        return await visible_expense(
            session, principal, expense_id, authorizer=self._authorizer, action=action, for_update=True
        )

    async def _require(
        self, principal: Principal, expense: Expense, permission: Permission, action: str
    ) -> None:
        await require_on(
            principal,
            expense.business_unit_id,
            permission,
            resource_type=RESOURCE_TYPE,
            resource_id=expense.id,
            authorizer=self._authorizer,
            action=action,
        )

    async def _replay(
        self,
        session: AsyncSession,
        principal: Principal,
        scope: Scope,
        idempotency_key: str,
        fingerprint: str,
    ) -> ExpenseView | None:
        """What this person already did with this key: the cost, or the cost that was taken back."""
        known: Expense | None = await session.scalar(
            select(Expense).where(
                Expense.recorded_by == principal.user_id, Expense.idempotency_key == idempotency_key
            )
        )
        if known is None:
            return None
        if known.request_fingerprint != fingerprint or not scope.holds(known.business_unit_id):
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
                action=f"finance.expense.{step}",
                resource_type=RESOURCE_TYPE,
                resource_id=expense.id,
                business_unit_id=expense.business_unit_id,
                metadata={
                    "kind": expense.kind,
                    "amount": rupiah_text(expense.amount),
                    "status": expense.status,
                    "company": expense.business_unit_id is None,
                }
                | (more or {}),
            )
        )
