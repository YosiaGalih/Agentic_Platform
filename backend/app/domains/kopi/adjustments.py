"""Stock counts (docs/phase-5/DESIGN.md sections 5.2 and 9; IMPLEMENTATION_PLAN.md Task 6).

* Sales/CS (``kopi.inventory.record``) submits what was counted for 1 to 200 items, each once. The count keeps
  the balance of that moment (``system_quantity_at_count``) and its time (``counted_at``). An item waits in at
  most one count at a time (409 ``ITEM_IN_PENDING_COUNT``), so two counts never adjust the same stock twice.
* Finance or the Owner (``kopi.inventory.approve``) approves or rejects it: someone other than the person who
  submitted it (the global Owner is exempt and audited ``own_request``), with a fresh MFA (step-up).
* At approval the difference is worked out again: the count minus the sum of the item's movements up to
  ``counted_at``, so movements recorded in between (a sale, waste) stay on top of the adjustment. A difference
  other than zero becomes a ``PENYESUAIAN`` movement valued at the moving average of the moment.
* Counts are read with ``kopi.inventory.record`` or ``kopi.inventory.approve``; values only with
  ``kopi.costs.read``. A count is decided once (409 ``STOCK_COUNT_NOT_PENDING``); nothing is deleted.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    PermissionDenied,
    ScopeDenied,
    StepUpRequired,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.audit.service import AuditEvent
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.kopi import costing, inventory
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.quantities import quantity_text
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_note, clean_reason
from app.domains.kopi.units import require_kopi_unit, require_permission
from app.infrastructure.models import KopiItem, KopiStockCount, KopiStockCountLine, KopiStockMovement

log = get_logger("kbt.kopi.stock_counts")

MAX_LINES = 200
MAX_QUANTITY = Decimal(10_000_000)
LIST_LIMIT = 200
AUDIT_DIFFERENCES = 50  # what one audit list holds; the lines keep every difference
RESOURCE_TYPE = "kopi_stock_count"
_READ = (Permission.KOPI_INVENTORY_RECORD, Permission.KOPI_INVENTORY_APPROVE)


class CountStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class CountLineInput:
    item_id: uuid.UUID
    counted_quantity: Decimal


@dataclass(frozen=True)
class CountInput:
    business_unit_id: uuid.UUID
    lines: tuple[CountLineInput, ...]
    note: str | None = None


@dataclass(frozen=True)
class CountLineView:
    item_id: uuid.UUID
    item_code: str
    item_name: str
    base_unit: str
    counted_quantity: Decimal
    system_quantity_at_count: Decimal
    difference_at_count: Decimal
    difference_at_approval: Decimal | None
    value_at_approval: Decimal | None  # kopi.costs.read only


@dataclass(frozen=True)
class CountView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    status: str
    counted_at: datetime
    business_date: date
    note: str | None
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_business_date: date | None
    decision_reason: str | None
    own_request: bool
    version: int
    lines: tuple[CountLineView, ...]


@dataclass(frozen=True)
class CountSummary:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    status: str
    counted_at: datetime
    business_date: date
    note: str | None
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    own_request: bool
    version: int
    line_count: int


@dataclass(frozen=True)
class CountPage:
    counts: tuple[CountSummary, ...]
    truncated: bool


def _not_pending() -> Conflict:
    return Conflict("This stock count was already decided.", code="STOCK_COUNT_NOT_PENDING")


def _check_shape(data: CountInput) -> str | None:
    """What needs no database: the number of lines, one line per item, the quantities. Returns the note."""
    errors: list[FieldError] = []
    try:
        note = clean_note(data.note)
    except ValidationFailed as exc:
        errors.extend(exc.field_errors or ())
        note = None
    if not 1 <= len(data.lines) <= MAX_LINES:
        errors.append(FieldError(field="lines", code="out_of_range"))
    seen: set[uuid.UUID] = set()
    for index, line in enumerate(data.lines):
        where = f"lines[{index}]"
        if line.item_id in seen:
            errors.append(FieldError(field=f"{where}.item_id", code="duplicate"))
        seen.add(line.item_id)
        quantity = line.counted_quantity
        if not quantity.is_finite() or quantity < 0 or quantity > MAX_QUANTITY:
            errors.append(FieldError(field=f"{where}.counted_quantity", code="out_of_range"))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return note


class StockCountService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ request
    async def request(
        self, uow: UnitOfWork, principal: Principal, data: CountInput, *, idempotency_key: str
    ) -> CountView:
        """Key (400) → ``kopi.inventory.record`` in the unit (403) → a Kopi unit (409) → lines and note
        (400) → replay → the unit's active items (400) → no item in another pending count (409)."""
        action = "kopi.stock_count.request"
        check_idempotency_key(idempotency_key)
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.KOPI_INVENTORY_RECORD, data.business_unit_id, action=action
        )
        await require_kopi_unit(session, data.business_unit_id)
        note = _check_shape(data)
        fingerprint = payload_hash(
            {
                "business_unit_id": str(data.business_unit_id),
                "note": note,
                "lines": [
                    {"item_id": str(line.item_id), "counted_quantity": quantity_text(line.counted_quantity)}
                    for line in data.lines
                ],
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        ids = [line.item_id for line in data.lines]
        await self._check_items(session, data)
        # Locking the balances serialises counts of the same items, so the pending check below cannot race.
        current = await inventory.balances(session, ids, lock=True)
        # A request with the same key that held the lock has committed by now: answer with its count.
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        await self._check_not_pending(session, data.business_unit_id, ids)
        await self._check_opening_cost(session, data, current)
        today = await current_business_date(session, data.business_unit_id, self._clock)
        now = self._clock.now()  # after the lock: every movement already applied is older than the count
        count = KopiStockCount(
            id=uuid.uuid4(),
            business_unit_id=data.business_unit_id,
            status=CountStatus.PENDING.value,
            counted_at=now,
            business_date=today,
            note=note,
            requested_by=principal.user_id,
            own_request=False,
            updated_at=now,
            version=1,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(count)
                await session.flush()
        except IntegrityError:
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        for line in data.lines:
            session.add(
                KopiStockCountLine(
                    id=uuid.uuid4(),
                    business_unit_id=data.business_unit_id,
                    count_id=count.id,
                    item_id=line.item_id,
                    counted_quantity=line.counted_quantity,
                    system_quantity_at_count=current[line.item_id].on_hand,
                )
            )
        await session.flush()
        uow.record(self._event(principal, count, "kopi.stock_count.requested", {"lines": len(data.lines)}))
        return await self._view(session, principal, count)

    # ------------------------------------------------------------------ decide
    async def approve(self, uow: UnitOfWork, principal: Principal, count_id: uuid.UUID) -> CountView:
        """Seen (404) → ``kopi.inventory.approve`` (403) → pending (409) → another person (409
        ``SELF_APPROVAL``) → step-up (401) → the difference at the time of the count, as ``PENYESUAIAN``."""
        action = "kopi.stock_count.approve"
        session = uow.session
        count, own = await self._decidable(session, principal, count_id, action)
        self._require_step_up(principal, action)
        lines = builtins.list(
            (
                await session.execute(
                    select(KopiStockCountLine, KopiItem.code)
                    .join(KopiItem, KopiItem.id == KopiStockCountLine.item_id)
                    .where(KopiStockCountLine.count_id == count.id)
                    .order_by(KopiItem.code, KopiStockCountLine.item_id)
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        ids = [line.item_id for line, _ in lines]
        current = await inventory.balances(session, ids, lock=True)
        at_count = await self._quantity_at(session, ids, count.counted_at)
        differences = {
            line.item_id: line.counted_quantity - at_count.get(line.item_id, costing.ZERO)
            for line, _ in lines
        }
        moves = [
            inventory.MovementInput(
                item_id=item_id,
                kind=inventory.MovementKind.PENYESUAIAN,
                quantity=difference,
                unit_cost=current[item_id].avg_cost if difference > 0 else None,
            )
            for item_id, difference in differences.items()
            if difference != 0
        ]
        today = await current_business_date(session, count.business_unit_id, self._clock)
        await ensure_open(uow, principal, count.business_unit_id, today, action="kopi.stock_count.approve")
        now = self._clock.now()
        posted = {
            row.item_id: row.value
            for row in (
                await inventory.post(
                    session,
                    unit_id=count.business_unit_id,
                    business_date=today,
                    source_type=inventory.SourceType.STOCK_COUNT,
                    source_id=count.id,
                    recorded_by=principal.user_id,
                    moves=moves,
                    now=now,
                )
                if moves
                else []
            )
        }
        for line, _ in lines:
            line.difference_at_approval = differences[line.item_id]
            line.value_at_approval = posted.get(line.item_id, costing.ZERO)
        self._decide(count, principal, CountStatus.APPROVED, today=today, now=now, own=own)
        await session.flush()
        adjusted = [
            {"item_id": str(line.item_id), "difference": quantity_text(differences[line.item_id])}
            for line, _ in lines
            if differences[line.item_id] != 0
        ]
        uow.record(
            self._event(
                principal,
                count,
                "kopi.stock_count.approved",
                {
                    "lines": len(lines),
                    "adjusted": len(adjusted),
                    "differences": adjusted[:AUDIT_DIFFERENCES],
                    "differences_truncated": len(adjusted) > AUDIT_DIFFERENCES,
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        return await self._view(session, principal, count)

    async def reject(
        self, uow: UnitOfWork, principal: Principal, count_id: uuid.UUID, *, reason: str
    ) -> CountView:
        """Seen (404) → ``kopi.inventory.approve`` (403) → pending (409) → another person (409) → reason
        (400) → step-up (401). Stock does not change."""
        action = "kopi.stock_count.reject"
        session = uow.session
        count, own = await self._decidable(session, principal, count_id, action)
        cleaned = clean_reason(reason)
        self._require_step_up(principal, action)
        today = await current_business_date(session, count.business_unit_id, self._clock)
        self._decide(count, principal, CountStatus.REJECTED, today=today, now=self._clock.now(), own=own)
        count.decision_reason = cleaned
        await session.flush()
        lines = await session.scalar(
            select(func.count())
            .select_from(KopiStockCountLine)
            .where(KopiStockCountLine.count_id == count.id)
        )
        uow.record(
            self._event(
                principal,
                count,
                "kopi.stock_count.rejected",
                {"lines": int(lines or 0), "step_up": True, "own_request": own},
            )
        )
        return await self._view(session, principal, count)

    # ------------------------------------------------------------------ read
    async def get(self, uow: UnitOfWork, principal: Principal, count_id: uuid.UUID) -> CountView:
        session = uow.session
        count = await self._visible(session, principal, count_id, "kopi.stock_count.read")
        return await self._view(session, principal, count)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: CountStatus | None = None,
    ) -> CountPage:
        """Newest first, at most 200 (``truncated`` when there are more)."""
        units = await self._readable(principal, "kopi.stock_count.list", requested=business_unit_id)
        line_count = (
            select(func.count())
            .select_from(KopiStockCountLine)
            .where(KopiStockCountLine.count_id == KopiStockCount.id)
            .scalar_subquery()
        )
        statement = select(KopiStockCount, line_count).where(KopiStockCount.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(KopiStockCount.status == status.value)
        statement = statement.order_by(KopiStockCount.counted_at.desc(), KopiStockCount.id).limit(
            LIST_LIMIT + 1
        )
        rows = (await uow.session.execute(statement)).all()
        return CountPage(
            counts=tuple(_summary(count, int(lines)) for count, lines in rows[:LIST_LIMIT]),
            truncated=len(rows) > LIST_LIMIT,
        )

    # ------------------------------------------------------------------ helpers
    async def _readable(
        self, principal: Principal, action: str, *, requested: uuid.UUID | None = None
    ) -> frozenset[uuid.UUID]:
        """Units where the principal records or approves counts; holding neither anywhere is an audited 403, a
        requested unit outside them an audited ``SCOPE_DENIED``."""
        units = frozenset().union(*(principal.business_units_with(permission) for permission in _READ))
        if not units:
            raise await self._authorizer.deny(
                principal, action=action, reason="permission_denied", error=PermissionDenied()
            )
        if requested is None:
            return units
        if requested not in units:
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="scope_denied",
                error=ScopeDenied(),
                business_unit_id=requested,
            )
        return frozenset({requested})

    async def _visible(
        self,
        session: AsyncSession,
        principal: Principal,
        count_id: uuid.UUID,
        action: str,
        *,
        lock: bool = False,
    ) -> KopiStockCount:
        units = await self._readable(principal, action)
        statement = select(KopiStockCount).where(
            KopiStockCount.id == count_id, KopiStockCount.business_unit_id.in_(units)
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        count = (await session.execute(statement)).scalar_one_or_none()
        if count is None:
            raise NotFound()
        return count

    async def _decidable(
        self, session: AsyncSession, principal: Principal, count_id: uuid.UUID, action: str
    ) -> tuple[KopiStockCount, bool]:
        count = await self._visible(session, principal, count_id, action, lock=True)
        await require_permission(
            principal,
            count,
            Permission.KOPI_INVENTORY_APPROVE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if count.status != CountStatus.PENDING.value:
            raise _not_pending()
        own = count.requested_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict(
                    "Someone other than the person who submitted it decides a stock count.",
                    code="SELF_APPROVAL",
                ),
                business_unit_id=count.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(count.id),
            )
        return count, own

    def _require_step_up(self, principal: Principal, action: str) -> None:
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()

    @staticmethod
    def _decide(
        count: KopiStockCount,
        principal: Principal,
        status: CountStatus,
        *,
        today: date,
        now: datetime,
        own: bool,
    ) -> None:
        count.status = status.value
        count.decided_by = principal.user_id
        count.decided_at = now
        count.decision_business_date = today
        # When the session last proved MFA: within the step-up window (checked before).
        count.step_up_at = principal.session.auth_time
        count.own_request = own
        count.updated_at = now
        count.version += 1

    @staticmethod
    async def _check_items(session: AsyncSession, data: CountInput) -> None:
        ids = [line.item_id for line in data.lines]
        rows = (
            await session.execute(
                select(KopiItem.id, KopiItem.status).where(
                    KopiItem.id.in_(ids), KopiItem.business_unit_id == data.business_unit_id
                )
            )
        ).all()
        status = {row.id: row.status for row in rows}
        errors: list[FieldError] = []
        for index, line in enumerate(data.lines):
            found = status.get(line.item_id)
            if found is None:
                errors.append(FieldError(field=f"lines[{index}].item_id", code="unknown"))
            elif found != RecordStatus.ACTIVE:
                errors.append(FieldError(field=f"lines[{index}].item_id", code="inactive"))
        if errors:
            raise ValidationFailed(field_errors=errors)

    @staticmethod
    async def _check_opening_cost(
        session: AsyncSession, data: CountInput, current: dict[uuid.UUID, costing.Balance]
    ) -> None:
        """An item with no cost basis (never received or produced, average 0) is not counted above zero: the
        adjustment would create stock at Rp 0 and pull every later average down. Its opening stock is recorded
        as a receipt instead (M1 review #2)."""
        suspects = {
            line.item_id
            for line in data.lines
            if line.counted_quantity > 0
            and (line.item_id not in current or current[line.item_id].avg_cost == 0)
        }
        if not suspects:
            return
        inbound = (inventory.MovementKind.PENERIMAAN.value, inventory.MovementKind.PRODUKSI_HASIL.value)
        costed = set(
            (
                await session.execute(
                    select(KopiStockMovement.item_id)
                    .where(KopiStockMovement.item_id.in_(suspects), KopiStockMovement.kind.in_(inbound))
                    .distinct()
                )
            ).scalars()
        )
        errors = [
            FieldError(field=f"lines[{index}].counted_quantity", code="no_opening_cost")
            for index, line in enumerate(data.lines)
            if line.item_id in suspects and line.item_id not in costed
        ]
        if errors:
            raise ValidationFailed(field_errors=errors)

    @staticmethod
    async def _check_not_pending(session: AsyncSession, unit: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
        rows = (
            await session.execute(
                select(KopiStockCountLine.item_id, KopiStockCountLine.count_id)
                .join(KopiStockCount, KopiStockCount.id == KopiStockCountLine.count_id)
                .where(
                    KopiStockCount.business_unit_id == unit,
                    KopiStockCount.status == CountStatus.PENDING.value,
                    KopiStockCountLine.item_id.in_(ids),
                )
                .order_by(KopiStockCountLine.item_id)
            )
        ).all()
        if rows:
            raise Conflict(
                "An item in this count is still waiting in another count.",
                code="ITEM_IN_PENDING_COUNT",
                details={
                    "item_ids": [str(item_id) for item_id in dict.fromkeys(row.item_id for row in rows)],
                    "count_ids": [str(count_id) for count_id in dict.fromkeys(row.count_id for row in rows)],
                },
            )

    @staticmethod
    async def _quantity_at(
        session: AsyncSession, ids: Sequence[uuid.UUID], moment: datetime
    ) -> dict[uuid.UUID, Decimal]:
        """Each item's balance at ``moment``: the sum of its movements recorded up to then."""
        rows = (
            await session.execute(
                select(KopiStockMovement.item_id, func.sum(KopiStockMovement.quantity))
                .where(KopiStockMovement.item_id.in_(ids), KopiStockMovement.created_at <= moment)
                .group_by(KopiStockMovement.item_id)
            )
        ).all()
        return {item_id: Decimal(total) for item_id, total in rows}

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> CountView | None:
        count = (
            await session.execute(
                select(KopiStockCount)
                .where(
                    KopiStockCount.requested_by == principal.user_id,
                    KopiStockCount.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if count is None:
            return None
        if count.request_fingerprint != fingerprint:
            raise key_reused()
        return await StockCountService._view(session, principal, count)

    @staticmethod
    async def _view(session: AsyncSession, principal: Principal, count: KopiStockCount) -> CountView:
        costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, count.business_unit_id)
        rows = (
            await session.execute(
                select(KopiStockCountLine, KopiItem)
                .join(KopiItem, KopiItem.id == KopiStockCountLine.item_id)
                .where(KopiStockCountLine.count_id == count.id)
                .order_by(KopiItem.code, KopiStockCountLine.item_id)
            )
        ).all()
        lines = tuple(
            CountLineView(
                item_id=line.item_id,
                item_code=item.code,
                item_name=item.name,
                base_unit=item.base_unit,
                counted_quantity=line.counted_quantity,
                system_quantity_at_count=line.system_quantity_at_count,
                difference_at_count=line.counted_quantity - line.system_quantity_at_count,
                difference_at_approval=line.difference_at_approval,
                value_at_approval=line.value_at_approval if costs else None,
            )
            for line, item in rows
        )
        return CountView(
            id=count.id,
            business_unit_id=count.business_unit_id,
            status=count.status,
            counted_at=count.counted_at,
            business_date=count.business_date,
            note=count.note,
            requested_by=count.requested_by,
            decided_by=count.decided_by,
            decided_at=count.decided_at,
            decision_business_date=count.decision_business_date,
            decision_reason=count.decision_reason,
            own_request=count.own_request,
            version=count.version,
            lines=lines,
        )

    @staticmethod
    def _event(
        principal: Principal, count: KopiStockCount, action: str, metadata: dict[str, object]
    ) -> AuditEvent:
        return event(
            principal,
            action=action,
            resource_type=RESOURCE_TYPE,
            resource_id=count.id,
            business_unit_id=count.business_unit_id,
            metadata=metadata,
        )


def _summary(count: KopiStockCount, line_count: int) -> CountSummary:
    return CountSummary(
        id=count.id,
        business_unit_id=count.business_unit_id,
        status=count.status,
        counted_at=count.counted_at,
        business_date=count.business_date,
        note=count.note,
        requested_by=count.requested_by,
        decided_by=count.decided_by,
        decided_at=count.decided_at,
        decision_reason=count.decision_reason,
        own_request=count.own_request,
        version=count.version,
        line_count=line_count,
    )


__all__ = [
    "CountInput",
    "CountLineInput",
    "CountLineView",
    "CountPage",
    "CountStatus",
    "CountSummary",
    "CountView",
    "StockCountService",
]
