"""Goods received (docs/phase-5/DESIGN.md sections 5.2 and 5.6; IMPLEMENTATION_PLAN.md Task 5 and Review
Focus 1).

* Sales/CS (``kopi.inventory.record``) records what arrived: an optional supplier, the day it arrived (from 30
  days before the current business day up to that day), how it was paid, and 1 to 50 lines. A line is one
  item (once per receipt), its quantity in the item's base unit or in its purchase unit, and what the line
  cost in whole rupiah. Its unit cost is the line total divided by the base quantity (6 places).
* Every line becomes a ``PENERIMAAN`` movement on the current business date, and the moving average follows.
* Paid from the drawer (``KAS_LACI``, which also needs ``kopi.cash.record``) with a total above zero, the
  receipt writes the drawer's ``KAS_KELUAR`` for the total on the same business date, in the same
  transaction.
* The preview shows each line's base quantity and unit cost and flags a unit cost more than three times, or
  less than a third of, the item's moving average (``cost_jump``): a total typed per kilo, or one zero too
  many. The average itself is shown only to ``kopi.costs.read``; a flagged line may still be recorded.
* ``LAINNYA`` says that nothing was paid: opening stock, a gift. Those goods are in the stock and in no cash
  flow.
* A receipt is never changed. A wrong one is called off (``receipt_voids.py``) and written again.
* ``Idempotency-Key``: the same key and body return the same receipt; another body with it is 409
  ``IDEMPOTENCY_KEY_REUSED``. Keys belong to the person who used them.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing, inventory
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.cash import record_receipt_cash_out
from app.domains.kopi.catalog import ItemKind, RecordStatus
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.quantities import quantity_text
from app.domains.kopi.records import check_idempotency_key, check_period, event, key_reused
from app.domains.kopi.text import clean_note
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import (
    KopiCashMovement,
    KopiItem,
    KopiPurchaseReceipt,
    KopiPurchaseReceiptLine,
    KopiReceiptVoid,
    KopiSupplier,
)

MAX_LINES = 50
MAX_BASE_QUANTITY = Decimal(10_000_000)  # one received line, in base units (migration 0007)
MAX_LINE_COST = Decimal(1_000_000_000)
BACKDATE_DAYS = 30
JUMP_FACTOR = 3
LIST_LIMIT = 200


class PaymentSource(StrEnum):
    KAS_LACI = "KAS_LACI"
    TRANSFER = "TRANSFER"
    LAINNYA = "LAINNYA"


class EnteredIn(StrEnum):
    BASE = "BASE"
    PURCHASE = "PURCHASE"


@dataclass(frozen=True)
class ReceiptLineInput:
    item_id: uuid.UUID
    quantity: Decimal
    entered_in: str
    total_cost: Decimal


@dataclass(frozen=True)
class ReceiptInput:
    business_unit_id: uuid.UUID
    received_on: date
    payment_source: str
    lines: Sequence[ReceiptLineInput]
    supplier_id: uuid.UUID | None = None
    note: str | None = None


@dataclass(frozen=True)
class ReceiptLinePreview:
    line_no: int
    item_id: uuid.UUID
    base_quantity: Decimal
    unit_cost: Decimal
    avg_cost: Decimal | None  # kopi.costs.read only
    cost_jump: bool


@dataclass(frozen=True)
class ReceiptPreview:
    total: Decimal
    lines: tuple[ReceiptLinePreview, ...]


@dataclass(frozen=True)
class ReceiptLineView:
    line_no: int
    item_id: uuid.UUID
    item_code: str
    item_name: str
    entered_quantity: Decimal
    entered_in: str
    base_quantity: Decimal
    total_cost: Decimal
    unit_cost: Decimal


@dataclass(frozen=True)
class VoidView:
    """It was called off (``receipt_voids.py``)."""

    voided_by: uuid.UUID
    voided_at: datetime
    business_date: date
    reason: str
    own_request: bool


@dataclass(frozen=True)
class ReceiptView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    supplier_id: uuid.UUID | None
    received_on: date
    business_date: date
    payment_source: str
    total: Decimal
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime
    lines: tuple[ReceiptLineView, ...]
    cash_movement_id: uuid.UUID | None
    voided: VoidView | None


@dataclass(frozen=True)
class ReceiptPage:
    receipts: tuple[ReceiptView, ...]
    truncated: bool


@dataclass(frozen=True)
class _Line:
    line_no: int
    item: KopiItem
    entered_quantity: Decimal
    entered_in: str
    base_quantity: Decimal
    total_cost: Decimal
    unit_cost: Decimal


def _whole(value: Decimal) -> bool:
    return value.is_finite() and value == value.to_integral_value()


def _check_shape(data: ReceiptInput) -> str | None:
    """What needs no database: choices, ranges, one line per item. Returns the cleaned note."""
    note = clean_note(data.note)
    errors: list[FieldError] = []
    if not 1 <= len(data.lines) <= MAX_LINES:
        errors.append(FieldError(field="lines", code="out_of_range"))
    if data.payment_source not in set(PaymentSource):
        errors.append(FieldError(field="payment_source", code="invalid_choice"))
    seen: set[uuid.UUID] = set()
    for index, line in enumerate(data.lines):
        where = f"lines[{index}]"
        if line.item_id in seen:
            errors.append(FieldError(field=f"{where}.item_id", code="duplicate"))
        seen.add(line.item_id)
        if line.entered_in not in set(EnteredIn):
            errors.append(FieldError(field=f"{where}.entered_in", code="invalid_choice"))
        if not line.quantity.is_finite() or line.quantity <= 0 or line.quantity > MAX_BASE_QUANTITY:
            errors.append(FieldError(field=f"{where}.quantity", code="out_of_range"))
        if not _whole(line.total_cost) or not 0 <= line.total_cost <= MAX_LINE_COST:
            errors.append(FieldError(field=f"{where}.total_cost", code="out_of_range"))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return note


def _fingerprint(data: ReceiptInput, note: str | None) -> str:
    return payload_hash(
        {
            "business_unit_id": str(data.business_unit_id),
            "supplier_id": None if data.supplier_id is None else str(data.supplier_id),
            "received_on": data.received_on.isoformat(),
            "payment_source": data.payment_source,
            "note": note,
            "lines": [
                {
                    "item_id": str(line.item_id),
                    "quantity": quantity_text(line.quantity),
                    "entered_in": line.entered_in,
                    "total_cost": rupiah_text(line.total_cost),
                }
                for line in data.lines
            ],
        }
    )


def cost_jump(unit_cost: Decimal, avg_cost: Decimal) -> bool:
    """A unit cost far from the average (Review Focus 1); a first delivery has nothing to compare with."""
    return avg_cost > 0 and (unit_cost > JUMP_FACTOR * avg_cost or unit_cost * JUMP_FACTOR < avg_cost)


class ReceiptService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    # ------------------------------------------------------------------ preview
    async def preview(self, uow: UnitOfWork, principal: Principal, data: ReceiptInput) -> ReceiptPreview:
        """What the receipt would record; nothing is written."""
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.KOPI_INVENTORY_RECORD, data.business_unit_id, action="kopi.receipt.preview"
        )
        await require_kopi_unit(session, data.business_unit_id)
        _check_shape(data)
        lines = await self._lines(session, data)
        averages = await inventory.balances(session, (line.item.id for line in lines))
        costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, data.business_unit_id)
        return ReceiptPreview(
            total=sum((line.total_cost for line in lines), Decimal(0)),
            lines=tuple(
                ReceiptLinePreview(
                    line_no=line.line_no,
                    item_id=line.item.id,
                    base_quantity=line.base_quantity,
                    unit_cost=line.unit_cost,
                    avg_cost=averages[line.item.id].avg_cost if costs else None,
                    cost_jump=cost_jump(line.unit_cost, averages[line.item.id].avg_cost),
                )
                for line in lines
            ),
        )

    # ------------------------------------------------------------------ record
    async def record(
        self, uow: UnitOfWork, principal: Principal, data: ReceiptInput, *, idempotency_key: str
    ) -> ReceiptView:
        """Key (400) → permission (403) → unit (409) → input (400) → replay → items, supplier, date (400)."""
        action = "kopi.receipt.record"
        check_idempotency_key(idempotency_key)
        session = uow.session
        unit = data.business_unit_id
        await self._authorizer.units_for(principal, Permission.KOPI_INVENTORY_RECORD, unit, action=action)
        await require_kopi_unit(session, unit)
        if data.payment_source == PaymentSource.KAS_LACI:
            await self._authorizer.units_for(principal, Permission.KOPI_CASH_RECORD, unit, action=action)
        note = _check_shape(data)
        fingerprint = _fingerprint(data, note)
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        lines = await self._lines(session, data)
        await self._check_supplier(session, unit, data.supplier_id)
        today = await current_business_date(session, unit, self._clock)
        await ensure_open(uow, principal, unit, today, action=action)
        if not today - timedelta(days=BACKDATE_DAYS) <= data.received_on <= today:
            raise ValidationFailed(field_errors=[FieldError(field="received_on", code="out_of_range")])
        now = self._clock.now()
        total = sum((line.total_cost for line in lines), Decimal(0))
        receipt = KopiPurchaseReceipt(
            id=uuid.uuid4(),
            business_unit_id=unit,
            supplier_id=data.supplier_id,
            received_on=data.received_on,
            business_date=today,
            payment_source=data.payment_source,
            total=total,
            currency_code="IDR",
            note=note,
            recorded_by=principal.user_id,
            recorded_at=now,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(receipt)
                await session.flush()
        except IntegrityError:
            # The same key, committed meanwhile by another request of the same person.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        session.add_all(
            KopiPurchaseReceiptLine(
                id=uuid.uuid4(),
                business_unit_id=unit,
                receipt_id=receipt.id,
                line_no=line.line_no,
                item_id=line.item.id,
                entered_quantity=line.entered_quantity,
                entered_in=line.entered_in,
                base_quantity=line.base_quantity,
                total_cost=line.total_cost,
                unit_cost=line.unit_cost,
            )
            for line in lines
        )
        await session.flush()
        await inventory.post(
            session,
            unit_id=unit,
            business_date=today,
            source_type=inventory.SourceType.RECEIPT,
            source_id=receipt.id,
            recorded_by=principal.user_id,
            moves=[
                inventory.MovementInput(
                    item_id=line.item.id,
                    kind=inventory.MovementKind.PENERIMAAN,
                    quantity=line.base_quantity,
                    unit_cost=line.unit_cost,
                )
                for line in lines
            ],
            now=now,
        )
        if data.payment_source == PaymentSource.KAS_LACI and total > 0:
            await record_receipt_cash_out(
                uow,
                principal,
                unit_id=unit,
                business_date=today,
                receipt_id=receipt.id,
                amount=total,
                now=now,
            )
        uow.record(
            event(
                principal,
                action="kopi.receipt.recorded",
                resource_type="kopi_receipt",
                resource_id=receipt.id,
                business_unit_id=unit,
                metadata={
                    "lines": len(lines),
                    "payment_source": receipt.payment_source,
                    "total": rupiah_text(total),
                },
            )
        )
        return (await receipt_views(session, [receipt]))[0]

    # ------------------------------------------------------------------ list
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        start: date | None = None,
        end: date | None = None,
    ) -> ReceiptPage:
        """Newest first by business date, at most 200 (``truncated`` when there are more)."""
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_INVENTORY_RECORD, business_unit_id, action="kopi.receipt.list"
        )
        if start is not None and end is not None:
            check_period(start, end)
        statement = select(KopiPurchaseReceipt).where(KopiPurchaseReceipt.business_unit_id.in_(units))
        if start is not None:
            statement = statement.where(KopiPurchaseReceipt.business_date >= start)
        if end is not None:
            statement = statement.where(KopiPurchaseReceipt.business_date <= end)
        statement = statement.order_by(
            KopiPurchaseReceipt.business_date.desc(),
            KopiPurchaseReceipt.recorded_at.desc(),
            KopiPurchaseReceipt.id,
        )
        rows = list((await uow.session.execute(statement.limit(LIST_LIMIT + 1))).scalars())
        return ReceiptPage(
            receipts=tuple(await receipt_views(uow.session, rows[:LIST_LIMIT])),
            truncated=len(rows) > LIST_LIMIT,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _lines(session: AsyncSession, data: ReceiptInput) -> builtins.list[_Line]:
        """The lines against the unit's items: unknown or archived items, purchase units, base quantities."""
        ids = [line.item_id for line in data.lines]
        items = {
            item.id: item
            for item in (
                await session.execute(
                    select(KopiItem).where(
                        KopiItem.id.in_(ids), KopiItem.business_unit_id == data.business_unit_id
                    )
                )
            ).scalars()
        }
        errors: list[FieldError] = []
        lines: builtins.list[_Line] = []
        for index, line in enumerate(data.lines):
            where = f"lines[{index}]"
            item = items.get(line.item_id)
            if item is None:
                errors.append(FieldError(field=f"{where}.item_id", code="unknown"))
                continue
            if item.status != RecordStatus.ACTIVE:
                errors.append(FieldError(field=f"{where}.item_id", code="inactive"))
                continue
            if item.kind == ItemKind.PRODUK_JADI:  # finished goods enter stock by production only
                errors.append(FieldError(field=f"{where}.item_id", code="produced_item"))
                continue
            if line.entered_in == EnteredIn.PURCHASE:
                if item.purchase_factor is None:
                    errors.append(FieldError(field=f"{where}.entered_in", code="no_purchase_unit"))
                    continue
                base = costing.to_base(line.quantity, item.purchase_factor)
            else:
                base = line.quantity
            if base <= 0 or base > MAX_BASE_QUANTITY:
                errors.append(FieldError(field=f"{where}.quantity", code="out_of_range"))
                continue
            lines.append(
                _Line(
                    line_no=index + 1,
                    item=item,
                    entered_quantity=line.quantity,
                    entered_in=line.entered_in,
                    base_quantity=base,
                    total_cost=line.total_cost,
                    unit_cost=costing.unit_cost(line.total_cost, base),
                )
            )
        if errors:
            raise ValidationFailed(field_errors=errors)
        return lines

    @staticmethod
    async def _check_supplier(session: AsyncSession, unit: uuid.UUID, supplier_id: uuid.UUID | None) -> None:
        if supplier_id is None:
            return
        status = (
            await session.execute(
                select(KopiSupplier.status).where(
                    KopiSupplier.id == supplier_id, KopiSupplier.business_unit_id == unit
                )
            )
        ).scalar_one_or_none()
        if status is None:
            raise ValidationFailed(field_errors=[FieldError(field="supplier_id", code="unknown")])
        if status != RecordStatus.ACTIVE:
            raise ValidationFailed(field_errors=[FieldError(field="supplier_id", code="inactive")])

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> ReceiptView | None:
        existing = (
            await session.execute(
                select(KopiPurchaseReceipt)
                .where(
                    KopiPurchaseReceipt.recorded_by == principal.user_id,
                    KopiPurchaseReceipt.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise key_reused()
        return (await receipt_views(session, [existing]))[0]


async def receipt_views(
    session: AsyncSession, receipts: Sequence[KopiPurchaseReceipt]
) -> builtins.list[ReceiptView]:
    ids = [receipt.id for receipt in receipts]
    if not ids:
        return []
    lines: dict[uuid.UUID, builtins.list[ReceiptLineView]] = {receipt_id: [] for receipt_id in ids}
    rows = await session.execute(
        select(KopiPurchaseReceiptLine, KopiItem.code, KopiItem.name)
        .join(KopiItem, KopiItem.id == KopiPurchaseReceiptLine.item_id)
        .where(KopiPurchaseReceiptLine.receipt_id.in_(ids))
        .order_by(KopiPurchaseReceiptLine.receipt_id, KopiPurchaseReceiptLine.line_no)
    )
    for line, code, name in rows.all():
        lines[line.receipt_id].append(
            ReceiptLineView(
                line_no=line.line_no,
                item_id=line.item_id,
                item_code=code,
                item_name=name,
                entered_quantity=line.entered_quantity,
                entered_in=line.entered_in,
                base_quantity=line.base_quantity,
                total_cost=line.total_cost,
                unit_cost=line.unit_cost,
            )
        )
    cash = {
        source_id: cash_id
        for cash_id, source_id in (
            await session.execute(
                select(KopiCashMovement.id, KopiCashMovement.source_id).where(
                    KopiCashMovement.source_type == "RECEIPT", KopiCashMovement.source_id.in_(ids)
                )
            )
        ).all()
    }
    voids = {
        void.receipt_id: VoidView(
            void.voided_by, void.voided_at, void.business_date, void.reason, void.own_request
        )
        for void in (
            await session.execute(select(KopiReceiptVoid).where(KopiReceiptVoid.receipt_id.in_(ids)))
        ).scalars()
    }
    return [
        ReceiptView(
            id=receipt.id,
            business_unit_id=receipt.business_unit_id,
            supplier_id=receipt.supplier_id,
            received_on=receipt.received_on,
            business_date=receipt.business_date,
            payment_source=receipt.payment_source,
            total=receipt.total,
            note=receipt.note,
            recorded_by=receipt.recorded_by,
            recorded_at=receipt.recorded_at,
            lines=tuple(lines[receipt.id]),
            cash_movement_id=cash.get(receipt.id),
            voided=voids.get(receipt.id),
        )
        for receipt in receipts
    ]


__all__ = [
    "EnteredIn",
    "PaymentSource",
    "ReceiptInput",
    "ReceiptLineInput",
    "ReceiptLinePreview",
    "ReceiptLineView",
    "ReceiptPage",
    "ReceiptPreview",
    "ReceiptService",
    "ReceiptView",
    "VoidView",
    "cost_jump",
    "receipt_views",
]
