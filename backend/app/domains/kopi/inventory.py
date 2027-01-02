"""Stock movements, balances, the stock list and the stock card (docs/phase-5/DESIGN.md sections 5.2 and 6).

* A movement is the only way a balance changes. :func:`post` locks the balances it touches ``FOR UPDATE`` in
  item order (two posts over the same items never deadlock), applies ``costing.receive`` or ``costing.issue``
  and writes the movements and the new balances in the caller's transaction. Nothing else writes a balance.
* Stock in carries its own unit cost and moves the moving average; stock out is valued at the average of the
  moment. Stock may go below zero: the list and the card flag it.
* A goods receipt that is called off (:func:`void_receipt`) leaves at the cost it came in for, and the average
  is worked out again from the movements without it. What was used meanwhile keeps the value it was written
  with.
* Quantities are seen with ``kopi.catalog.read``; averages, unit costs and values only with
  ``kopi.costs.read`` in the item's unit. Every value is computed here or in SQL, never stored outside a
  movement.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from sqlalchemy import Select, and_, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.records import check_period
from app.domains.kopi.units import visible
from app.infrastructure.models import KopiItem, KopiReceiptVoid, KopiStockBalance, KopiStockMovement

DEFAULT_CARD_DAYS = 30
MAX_CARD_PAGE = 1000


class MovementKind(StrEnum):
    PENERIMAAN = "PENERIMAAN"
    PEMAKAIAN_PESANAN = "PEMAKAIAN_PESANAN"
    PENJUALAN_STOK = "PENJUALAN_STOK"
    PRODUKSI_PAKAI = "PRODUKSI_PAKAI"
    PRODUKSI_HASIL = "PRODUKSI_HASIL"
    WASTE = "WASTE"
    PENYESUAIAN = "PENYESUAIAN"
    PEMBALIKAN = "PEMBALIKAN"
    PENERIMAAN_BATAL = "PENERIMAAN_BATAL"  # only by :func:`void_receipt`


class SourceType(StrEnum):
    RECEIPT = "RECEIPT"
    ORDER = "ORDER"
    ORDER_CANCEL = "ORDER_CANCEL"
    PRODUCTION = "PRODUCTION"
    WASTE = "WASTE"
    STOCK_COUNT = "STOCK_COUNT"
    RECEIPT_VOID = "RECEIPT_VOID"


STOCK_IN = frozenset({MovementKind.PENERIMAAN, MovementKind.PRODUKSI_HASIL, MovementKind.PEMBALIKAN})
STOCK_OUT = frozenset(
    {
        MovementKind.PEMAKAIAN_PESANAN,
        MovementKind.PENJUALAN_STOK,
        MovementKind.PRODUKSI_PAKAI,
        MovementKind.WASTE,
        MovementKind.PENERIMAAN_BATAL,
    }
)
# The source each kind of movement comes from (the database checks the same pairs).
SOURCE_OF = {
    MovementKind.PENERIMAAN: SourceType.RECEIPT,
    MovementKind.PEMAKAIAN_PESANAN: SourceType.ORDER,
    MovementKind.PENJUALAN_STOK: SourceType.ORDER,
    MovementKind.PEMBALIKAN: SourceType.ORDER_CANCEL,
    MovementKind.PRODUKSI_PAKAI: SourceType.PRODUCTION,
    MovementKind.PRODUKSI_HASIL: SourceType.PRODUCTION,
    MovementKind.WASTE: SourceType.WASTE,
    MovementKind.PENYESUAIAN: SourceType.STOCK_COUNT,
    MovementKind.PENERIMAAN_BATAL: SourceType.RECEIPT_VOID,
}


@dataclass(frozen=True)
class MovementInput:
    """One change of one item: ``quantity`` is signed (+ in, - out). Stock in needs ``unit_cost``; stock out
    ignores it and is valued at the moving average."""

    item_id: uuid.UUID
    kind: MovementKind
    quantity: Decimal
    unit_cost: Decimal | None = None


@dataclass(frozen=True)
class Posted:
    movement_id: uuid.UUID
    item_id: uuid.UUID
    quantity: Decimal
    unit_cost: Decimal
    value: Decimal
    on_hand_after: Decimal
    avg_after: Decimal


def check_move(move: MovementInput, source_type: SourceType) -> None:
    """A caller's mistake, never a person's: refused as a programming error."""
    if SOURCE_OF[move.kind] is not source_type:
        raise ValueError(f"{move.kind} movements come from {SOURCE_OF[move.kind]}")
    if not move.quantity.is_finite() or move.quantity == 0:
        raise ValueError("a movement quantity is not zero")
    if move.kind in STOCK_IN and move.quantity < 0:
        raise ValueError(f"{move.kind} adds stock")
    if move.kind in STOCK_OUT and move.quantity > 0:
        raise ValueError(f"{move.kind} takes stock")
    if move.quantity > 0 and move.unit_cost is None:
        raise ValueError("stock in carries its unit cost")


async def _rows(
    session: AsyncSession, item_ids: Iterable[uuid.UUID], *, lock: bool
) -> dict[uuid.UUID, KopiStockBalance]:
    statement = (
        select(KopiStockBalance)
        .where(KopiStockBalance.item_id.in_(set(item_ids)))
        .order_by(KopiStockBalance.item_id)  # rows are locked in this order
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return {row.item_id: row for row in (await session.execute(statement)).scalars()}


async def balances(
    session: AsyncSession, item_ids: Iterable[uuid.UUID], *, lock: bool = False
) -> dict[uuid.UUID, costing.Balance]:
    """The items' balances (an item without a balance row is left out)."""
    rows = await _rows(session, item_ids, lock=lock)
    return {item_id: costing.Balance(row.on_hand, row.avg_cost) for item_id, row in rows.items()}


async def post(
    session: AsyncSession,
    *,
    unit_id: uuid.UUID,
    business_date: date,
    source_type: SourceType,
    source_id: uuid.UUID,
    recorded_by: uuid.UUID,
    moves: Sequence[MovementInput],
    now: datetime,
) -> builtins.list[Posted]:
    """Apply ``moves`` in order (an item may appear more than once) and write one movement each."""
    for move in moves:
        check_move(move, source_type)
    rows = await _rows(session, (move.item_id for move in moves), lock=True)
    posted: builtins.list[Posted] = []
    for move in moves:
        row = rows.get(move.item_id)
        if row is None or row.business_unit_id != unit_id:  # every item has a balance row in its own unit
            raise LookupError("the item has no balance in this unit")
        current = costing.Balance(row.on_hand, row.avg_cost)
        if move.quantity > 0:
            unit_cost = move.unit_cost
            if unit_cost is None:  # check_move refused it already
                raise ValueError("stock in carries its unit cost")
            after = costing.receive(current, move.quantity, unit_cost)
            cost = unit_cost.quantize(costing.COST, rounding=ROUND_HALF_UP)
            value = (move.quantity * unit_cost).quantize(costing.VALUE, rounding=ROUND_HALF_UP)
        else:
            after, value = costing.issue(current, -move.quantity)
            cost = current.avg_cost
        row.on_hand, row.avg_cost, row.updated_at = after.on_hand, after.avg_cost, now
        movement = KopiStockMovement(
            id=uuid.uuid4(),
            business_unit_id=unit_id,
            item_id=move.item_id,
            business_date=business_date,
            kind=move.kind.value,
            quantity=move.quantity,
            unit_cost=cost,
            value=value,
            on_hand_after=after.on_hand,
            avg_after=after.avg_cost,
            source_type=source_type.value,
            source_id=source_id,
            recorded_by=recorded_by,
            created_at=now,
        )
        session.add(movement)
        await session.flush()  # one insert at a time keeps the sequence in the order of the moves
        posted.append(
            Posted(
                movement_id=movement.id,
                item_id=move.item_id,
                quantity=move.quantity,
                unit_cost=cost,
                value=value,
                on_hand_after=after.on_hand,
                avg_after=after.avg_cost,
            )
        )
    return posted


# ---------------------------------------------------------------------- a goods receipt called off
@dataclass(frozen=True)
class Past:
    """What the average needs of an earlier movement."""

    kind: str
    quantity: Decimal
    unit_cost: Decimal
    source: Hashable  # an order and its cancellation have the same


def average_of(start: costing.Balance, moves: Iterable[Past]) -> costing.Balance:
    """The balance after ``moves``, in their order. What a count found is worth the average of the moment, and
    what came back from an order what it left for: both were written with an average that is worked out
    here."""
    balance, left_for = start, dict[Hashable, Decimal]()
    for move in moves:
        if move.quantity < 0:
            left_for[move.source] = balance.avg_cost
            balance, _ = costing.issue(balance, -move.quantity)
            continue
        cost = move.unit_cost
        if move.kind == MovementKind.PENYESUAIAN:
            cost = balance.avg_cost
        elif move.kind == MovementKind.PEMBALIKAN:
            cost = left_for.get(move.source, cost)
        balance = costing.receive(balance, move.quantity, cost)
    return balance


async def _balance_without(
    session: AsyncSession, item_id: uuid.UUID, called_off: Select[uuid.UUID]
) -> costing.Balance:
    """The item's balance as if the receipts in ``called_off`` had never been written: from the movement
    before the first of them on."""
    of_them = and_(
        KopiStockMovement.source_type == SourceType.RECEIPT.value, KopiStockMovement.source_id.in_(called_off)
    )
    first = await session.scalar(
        select(func.min(KopiStockMovement.seq)).where(KopiStockMovement.item_id == item_id, of_them)
    )
    before = (
        await session.execute(
            select(KopiStockMovement.on_hand_after, KopiStockMovement.avg_after)
            .where(KopiStockMovement.item_id == item_id, KopiStockMovement.seq < first)
            .order_by(KopiStockMovement.seq.desc())
            .limit(1)
        )
    ).one_or_none()
    rows = await session.execute(
        select(
            KopiStockMovement.kind,
            KopiStockMovement.quantity,
            KopiStockMovement.unit_cost,
            KopiStockMovement.source_id,
        )
        .where(
            KopiStockMovement.item_id == item_id,
            KopiStockMovement.seq > first,
            not_(of_them),
            KopiStockMovement.kind != MovementKind.PENERIMAAN_BATAL.value,
        )
        .order_by(KopiStockMovement.seq)
    )
    return average_of(
        costing.Balance(costing.ZERO, costing.ZERO) if before is None else costing.Balance(*before),
        (Past(row.kind, row.quantity, row.unit_cost, row.source_id) for row in rows),
    )


async def void_receipt(session: AsyncSession, void: KopiReceiptVoid) -> int:
    """Take the goods of the receipt out again, on the day of ``void`` (already written). The number of
    lines."""
    received = list(
        (
            await session.execute(
                select(KopiStockMovement)
                .where(
                    KopiStockMovement.source_type == SourceType.RECEIPT.value,
                    KopiStockMovement.source_id == void.receipt_id,
                )
                .order_by(KopiStockMovement.item_id)
            )
        ).scalars()
    )
    rows = await _rows(session, (line.item_id for line in received), lock=True)
    called_off = select(KopiReceiptVoid.receipt_id).where(
        KopiReceiptVoid.business_unit_id == void.business_unit_id
    )
    for line in received:  # an item is on a receipt once
        row = rows[line.item_id]
        after = await _balance_without(session, line.item_id, called_off)
        row.on_hand, row.avg_cost, row.updated_at = after.on_hand, after.avg_cost, void.voided_at
        session.add(
            KopiStockMovement(
                id=uuid.uuid4(),
                business_unit_id=void.business_unit_id,
                item_id=line.item_id,
                business_date=void.business_date,
                kind=MovementKind.PENERIMAAN_BATAL.value,
                quantity=-line.quantity,
                unit_cost=line.unit_cost,
                value=-line.value,
                on_hand_after=after.on_hand,
                avg_after=after.avg_cost,
                source_type=SourceType.RECEIPT_VOID.value,
                source_id=void.id,
                recorded_by=void.voided_by,
                created_at=void.voided_at,
            )
        )
        await session.flush()
    return len(received)


# ---------------------------------------------------------------------- reading stock
@dataclass(frozen=True)
class StockRow:
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    base_unit: str
    on_hand: Decimal
    min_stock: Decimal
    below_min: bool
    negative: bool
    avg_cost: Decimal | None  # kopi.costs.read only
    value: Decimal | None  # kopi.costs.read only


@dataclass(frozen=True)
class CardMovement:
    seq: int
    business_date: date
    kind: str
    quantity: Decimal
    on_hand_after: Decimal
    source_type: str
    source_id: uuid.UUID
    recorded_by: uuid.UUID
    created_at: datetime
    unit_cost: Decimal | None  # kopi.costs.read only
    value: Decimal | None  # kopi.costs.read only


@dataclass(frozen=True)
class StockCard:
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    base_unit: str
    start: date
    end: date
    movements: tuple[CardMovement, ...]
    next_after_seq: int | None


class StockService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID | None
    ) -> builtins.list[StockRow]:
        """Active items with their balance, by code; below-minimum and negative flags computed in SQL."""
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.stock.list"
        )
        value = func.round(KopiStockBalance.on_hand * KopiStockBalance.avg_cost, 4)
        rows = await uow.session.execute(
            select(
                KopiItem,
                KopiStockBalance.on_hand,
                KopiStockBalance.avg_cost,
                value,
                KopiStockBalance.on_hand < KopiItem.min_stock,
                KopiStockBalance.on_hand < 0,
            )
            .join(KopiStockBalance, KopiStockBalance.item_id == KopiItem.id)
            .where(KopiItem.business_unit_id.in_(units), KopiItem.status == RecordStatus.ACTIVE.value)
            .order_by(KopiItem.code, KopiItem.id)
        )
        found = []
        for item, on_hand, avg_cost, worth, below_min, negative in rows.all():
            costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, item.business_unit_id)
            found.append(
                StockRow(
                    item_id=item.id,
                    business_unit_id=item.business_unit_id,
                    code=item.code,
                    name=item.name,
                    kind=item.kind,
                    base_unit=item.base_unit,
                    on_hand=on_hand,
                    min_stock=item.min_stock,
                    below_min=bool(below_min),
                    negative=bool(negative),
                    avg_cost=avg_cost if costs else None,
                    value=worth if costs else None,
                )
            )
        return found

    async def card(
        self,
        uow: UnitOfWork,
        principal: Principal,
        item_id: uuid.UUID,
        *,
        start: date | None,
        end: date | None,
        after_seq: int | None = None,
        limit: int = 500,
    ) -> StockCard:
        """The item's movements by business date (default: the last 31 business days), in sequence order, at
        most ``limit`` at a time; ``next_after_seq`` continues the page. 400 ``PERIOD_TOO_LONG``."""
        session = uow.session
        item = await visible(
            session,
            principal,
            KopiItem,
            item_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action="kopi.stock.card",
        )
        if end is None:
            end = await current_business_date(session, item.business_unit_id, self._clock)
        if start is None:
            start = end - timedelta(days=DEFAULT_CARD_DAYS)
        check_period(start, end)
        limit = max(1, min(limit, MAX_CARD_PAGE))
        statement = select(KopiStockMovement).where(
            KopiStockMovement.item_id == item.id,
            KopiStockMovement.business_date >= start,
            KopiStockMovement.business_date <= end,
        )
        if after_seq is not None:
            statement = statement.where(KopiStockMovement.seq > after_seq)
        rows = list(
            (await session.execute(statement.order_by(KopiStockMovement.seq).limit(limit + 1))).scalars()
        )
        more = len(rows) > limit
        rows = rows[:limit]
        costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, item.business_unit_id)
        return StockCard(
            item_id=item.id,
            business_unit_id=item.business_unit_id,
            code=item.code,
            name=item.name,
            base_unit=item.base_unit,
            start=start,
            end=end,
            movements=tuple(
                CardMovement(
                    seq=row.seq,
                    business_date=row.business_date,
                    kind=row.kind,
                    quantity=row.quantity,
                    on_hand_after=row.on_hand_after,
                    source_type=row.source_type,
                    source_id=row.source_id,
                    recorded_by=row.recorded_by,
                    created_at=row.created_at,
                    unit_cost=row.unit_cost if costs else None,
                    value=row.value if costs else None,
                )
                for row in rows
            ),
            next_after_seq=rows[-1].seq if more else None,
        )


# ---------------------------------------------------------------------- verification
@dataclass(frozen=True)
class Verification:
    items_checked: int
    mismatched_item_ids: tuple[uuid.UUID, ...]

    @property
    def ok(self) -> bool:
        return not self.mismatched_item_ids


async def verify(session: AsyncSession) -> Verification:
    """Every balance the session can see against its movements: ``on_hand`` must equal the sum of the
    quantities, and the newest movement's ``on_hand_after`` must equal ``on_hand``."""
    totals = (
        select(KopiStockMovement.item_id, func.sum(KopiStockMovement.quantity).label("total"))
        .group_by(KopiStockMovement.item_id)
        .subquery()
    )
    newest = (
        select(KopiStockMovement.item_id, func.max(KopiStockMovement.seq).label("seq"))
        .group_by(KopiStockMovement.item_id)
        .subquery()
    )
    rows = await session.execute(
        select(
            KopiStockBalance.item_id,
            KopiStockBalance.on_hand,
            func.coalesce(totals.c.total, 0),
            KopiStockMovement.on_hand_after,
        )
        .outerjoin(totals, totals.c.item_id == KopiStockBalance.item_id)
        .outerjoin(newest, newest.c.item_id == KopiStockBalance.item_id)
        .outerjoin(KopiStockMovement, KopiStockMovement.seq == newest.c.seq)
        .order_by(KopiStockBalance.item_id)
    )
    checked = 0
    mismatched = []
    for item_id, on_hand, total, last_after in rows.all():
        checked += 1
        if on_hand != total or (last_after is not None and last_after != on_hand):
            mismatched.append(item_id)
    return Verification(items_checked=checked, mismatched_item_ids=tuple(mismatched))


__all__ = [
    "SOURCE_OF",
    "STOCK_IN",
    "STOCK_OUT",
    "CardMovement",
    "MovementInput",
    "MovementKind",
    "Past",
    "Posted",
    "SourceType",
    "StockCard",
    "StockRow",
    "StockService",
    "Verification",
    "average_of",
    "balances",
    "check_move",
    "post",
    "verify",
    "void_receipt",
]
