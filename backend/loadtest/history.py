"""A year of the coffee shop, computed with the application's own arithmetic (``app/domains/kopi/costing.py``)
so that balances, HPP and totals agree with their movements as if the orders had gone through the API.

Pure and repeatable: ``History`` takes a seeded random source and yields one day after another; ``seed.py``
copies the rows. What a day holds: its orders of one to five lines with one payment each, a purchase
receipt when an ingredient runs low, the drawer's opening float, petty cash and the Owner's drawing, and the
day close. The marketplaces pay every 30 days.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NamedTuple

from app.domains.kopi import costing

JAKARTA_OFFSET = timedelta(hours=7)
OPENS_AT, CLOSES_AT = 8, 22  # shop hours, Jakarta
LINES_PER_ORDER = (1, 2, 2, 3, 3, 3, 4, 4, 5, 3)  # three on average
NO_DISCOUNT = costing.Discount("NONE", Decimal(0))
OPENING_FLOAT = Decimal(300_000)
PETTY_CASH = Decimal(50_000)
PAYOUT_DAYS = 30


@dataclass(frozen=True)
class OptionInfo:
    id: uuid.UUID
    code: str
    name: str
    group_name: str
    add_on: Decimal
    delta: Mapping[uuid.UUID, Decimal]


@dataclass(frozen=True)
class ProductInfo:
    """A product as the menu sells it on one channel."""

    id: uuid.UUID
    code: str
    name: str
    kind: str
    price_id: uuid.UUID
    unit_price: Decimal
    recipe_id: uuid.UUID | None
    usage: Mapping[uuid.UUID, Decimal]  # a STOK product takes one of its own item
    groups: Sequence[tuple[str, int, Sequence[OptionInfo]]]  # rule, max_select, options


@dataclass(frozen=True)
class ChannelInfo:
    id: uuid.UUID
    marketplace: bool
    fee_percent: Decimal
    products: Sequence[ProductInfo]


@dataclass(frozen=True)
class Supply:
    """How an item is bought again: this much, at this price per base unit, when stock falls below a floor."""

    quantity: Decimal
    unit_cost: Decimal
    floor: Decimal


@dataclass(frozen=True)
class Shop:
    unit: uuid.UUID
    owner: uuid.UUID
    cashiers: Sequence[uuid.UUID]
    channels: Sequence[ChannelInfo]
    supplies: Mapping[uuid.UUID, Supply]


@dataclass
class Rows:
    """The rows of a day per table, in the column order of ``seed.COLUMNS``."""

    tables: dict[str, list[tuple[Any, ...]]] = field(default_factory=lambda: defaultdict(list))

    def add(self, table: str, *values: Any) -> None:
        self.tables[table].append(values)


class _Line(NamedTuple):
    product: ProductInfo
    options: tuple[OptionInfo, ...]
    quantity: int
    unit_price: Decimal
    used: dict[uuid.UUID, Decimal]

    @property
    def option_key(self) -> str:
        return ",".join(sorted(str(option.id) for option in self.options))


def _hash(value: uuid.UUID) -> str:
    return hashlib.sha256(value.bytes).hexdigest()


class History:
    def __init__(self, shop: Shop, rng: random.Random) -> None:
        self._shop = shop
        self._rng = rng
        self.balances = {item: costing.Balance(Decimal(0), Decimal(0)) for item in shop.supplies}
        self.owed: dict[tuple[uuid.UUID, date], Decimal] = defaultdict(Decimal)  # marketplace net per day
        self.orders = 0
        self.lines = 0
        self._channel_weights = [1 if channel.marketplace else 3 for channel in shop.channels]
        self._finished = frozenset(
            item for product in shop.channels[0].products if product.kind == "STOK" for item in product.usage
        )

    def _id(self) -> uuid.UUID:
        return uuid.UUID(int=self._rng.getrandbits(128), version=4)

    def days(self, first: date, last_closed: date, today: date, per_day: int) -> Iterator[tuple[date, Rows]]:
        """Closed days ``first`` to ``last_closed``, then half a day that is still open."""
        day = first
        while day <= last_closed:
            yield day, self.day(day, per_day, closed=True)
            day += timedelta(days=1)
        yield today, self.day(today, per_day // 2, closed=False)

    def day(self, day: date, orders: int, *, closed: bool) -> Rows:
        rows = Rows()
        opened = datetime(day.year, day.month, day.day, OPENS_AT, tzinfo=UTC) - JAKARTA_OFFSET
        self._restock(rows, day, opened)
        minutes = sorted(self._rng.random() * (CLOSES_AT - OPENS_AT) * 60 for _ in range(orders))
        paid: dict[str, Decimal] = defaultdict(Decimal)
        for number, minute in enumerate(minutes, start=1):
            self._order(rows, day, number, opened + timedelta(minutes=minute), paid)
        if orders:
            rows.add("kopi_order_counters", self._shop.unit, day, orders)
        self._drawer(rows, day, opened, paid, closed=closed)
        return rows

    # ------------------------------------------------------------------ stock
    def _move(
        self,
        rows: Rows,
        day: date,
        at: datetime,
        item: uuid.UUID,
        kind: str,
        quantity: Decimal,
        source: tuple[str, uuid.UUID],
        by: uuid.UUID,
        unit_cost: Decimal | None = None,
    ) -> None:
        before = self.balances[item]
        if unit_cost is not None:
            after = costing.receive(before, quantity, unit_cost)
            cost, value = unit_cost, (quantity * unit_cost).quantize(costing.VALUE, rounding=ROUND_HALF_UP)
        else:
            after, value = costing.issue(before, -quantity)
            cost = before.avg_cost
        self.balances[item] = after
        rows.add(
            "kopi_stock_movements",
            self._id(),
            self._shop.unit,
            item,
            day,
            kind,
            quantity,
            cost,
            value,
            after.on_hand,
            after.avg_cost,
            *source,
            by,
            at,
        )

    def _restock(self, rows: Rows, day: date, at: datetime) -> None:
        low = [item for item, supply in self._shop.supplies.items() if self._low(item, supply)]
        if not low:
            return
        receipt, total = self._id(), Decimal(0)
        for number, item in enumerate(low, start=1):
            supply = self._shop.supplies[item]
            # The price moves by up to 5 % from one delivery to the next, so the average moves too.
            factor = Decimal(self._rng.randint(95, 105)) / 100
            cost = costing.whole_rupiah(supply.quantity * supply.unit_cost * factor)
            unit_cost = costing.unit_cost(cost, supply.quantity)
            total += cost
            rows.add(
                "kopi_purchase_receipt_lines",
                self._id(),
                self._shop.unit,
                receipt,
                number,
                item,
                supply.quantity,
                "BASE",
                supply.quantity,
                cost,
                unit_cost,
            )
            source = ("RECEIPT", receipt)
            self._move(
                rows, day, at, item, "PENERIMAAN", supply.quantity, source, self._shop.owner, unit_cost
            )
        rows.add(
            "kopi_purchase_receipts",
            receipt,
            self._shop.unit,
            day,
            day,
            "TRANSFER",
            total,
            self._shop.owner,
            at,
            f"receipt-{receipt}",
            _hash(receipt),
        )

    def _low(self, item: uuid.UUID, supply: Supply) -> bool:
        return self.balances[item].on_hand < supply.floor

    # ------------------------------------------------------------------ orders
    def _choose(self, product: ProductInfo) -> tuple[OptionInfo, ...]:
        chosen: list[OptionInfo] = []
        for rule, max_select, options in product.groups:
            if rule == "PILIH_SATU":
                chosen.append(self._rng.choice(options))
            else:
                chosen += self._rng.sample(
                    options, self._rng.choice((0, 0, 1, min(max_select, len(options))))
                )
        return tuple(chosen)

    def _line(self, channel: ChannelInfo) -> _Line:
        product = self._rng.choice(channel.products)
        options = self._choose(product)
        return _Line(
            product=product,
            options=options,
            quantity=self._rng.choice((1, 1, 1, 2)),
            unit_price=product.unit_price + sum((option.add_on for option in options), Decimal(0)),
            used=costing.usage(product.usage, [option.delta for option in options]),
        )

    def _order(self, rows: Rows, day: date, number: int, at: datetime, paid: dict[str, Decimal]) -> None:
        shop, order = self._shop, self._id()
        cashier = self._rng.choice(shop.cashiers)
        channel = self._rng.choices(shop.channels, weights=self._channel_weights)[0]
        # The same drink twice is one line of an order: a second one takes the place of the first.
        drawn = [self._line(channel) for _ in range(self._rng.choice(LINES_PER_ORDER))]
        lines = list({(line.product.id, line.option_key): line for line in drawn}.values())
        totals = costing.price_order(
            [(line.unit_price, line.quantity) for line in lines],
            promo_percent=0,
            discount=NO_DISCOUNT,
            fee_percent=channel.fee_percent,
        )
        averages = {item: balance.avg_cost for item, balance in self.balances.items()}
        hpp_total, taken = Decimal(0), dict[uuid.UUID, Decimal]()
        for line_no, (line, amounts) in enumerate(zip(lines, totals.lines, strict=True), start=1):
            hpp = costing.racik_hpp(line.used, Decimal(0), averages)
            hpp_total += hpp * line.quantity
            for item, per_unit in line.used.items():
                taken[item] = taken.get(item, Decimal(0)) + costing.issue_quantity(
                    per_unit, Decimal(0), line.quantity
                )
            self._line_rows(rows, order, line_no, line, amounts, hpp)
        done = at + timedelta(minutes=5)
        rows.add(
            "kopi_orders",
            order,
            shop.unit,
            f"PSN/{day:%Y%m%d}/{number:04d}",
            day,
            channel.id,
            "SELESAI",
            "NONE",
            totals.subtotal,
            totals.promo,
            totals.discount,
            totals.total,
            channel.fee_percent,
            totals.platform_fee,
            hpp_total,
            f"confirm-{order}",
            _hash(order),
            cashier,
            at,
            cashier,
            at,
            cashier,
            done,
            done,
            4,
        )
        steps = ((None, "DRAFT", at), ("DRAFT", "DIKONFIRMASI", at), ("DIKONFIRMASI", "SELESAI", done))
        for before, after, moment in steps:
            rows.add("kopi_order_transitions", self._id(), shop.unit, order, before, after, cashier, moment)
        for item in sorted(taken, key=str):
            kind = "PENJUALAN_STOK" if item in self._finished else "PEMAKAIAN_PESANAN"
            self._move(rows, day, at, item, kind, -taken[item], ("ORDER", order), cashier)
        self._payment(rows, day, at, order, channel, totals.total, cashier, paid)
        if channel.marketplace:
            self.owed[channel.id, day] += totals.total - totals.platform_fee
        self.orders += 1
        self.lines += len(lines)

    def _line_rows(
        self,
        rows: Rows,
        order: uuid.UUID,
        line_no: int,
        line: _Line,
        amounts: costing.LineTotals,
        hpp: Decimal,
    ) -> None:
        shop, row, product = self._shop, self._id(), line.product
        rows.add(
            "kopi_order_lines",
            row,
            shop.unit,
            order,
            line_no,
            product.id,
            line.quantity,
            line.option_key,
            product.code,
            product.name,
            product.kind,
            product.price_id,
            line.unit_price,
            amounts.line_total,
            amounts.promo,
            amounts.discount,
            amounts.net,
            amounts.platform_fee,
            product.recipe_id,
            hpp,
            hpp * line.quantity,
        )
        for option in line.options:
            rows.add(
                "kopi_order_line_options",
                self._id(),
                shop.unit,
                row,
                option.id,
                option.code,
                option.name,
                option.group_name,
                option.add_on,
            )

    # ------------------------------------------------------------------ money
    def _payment(
        self,
        rows: Rows,
        day: date,
        at: datetime,
        order: uuid.UUID,
        channel: ChannelInfo,
        amount: Decimal,
        cashier: uuid.UUID,
        paid: dict[str, Decimal],
    ) -> None:
        method = (
            "MARKETPLACE"
            if channel.marketplace
            else self._rng.choices(("TUNAI", "QRIS", "TRANSFER"), weights=(45, 45, 10))[0]
        )
        paid[method] += amount
        payment = self._id()
        rows.add(
            "kopi_payments",
            payment,
            self._shop.unit,
            order,
            day,
            method,
            amount,
            None if method == "TUNAI" else f"REF{payment.hex[:12].upper()}",
            "TERCATAT",
            cashier,
            at,
            f"payment-{payment}",
            _hash(payment),
            at,
        )

    def _drawer(
        self, rows: Rows, day: date, opened: datetime, paid: Mapping[str, Decimal], *, closed: bool
    ) -> None:
        shop = self._shop
        closed_at = opened + timedelta(hours=CLOSES_AT - OPENS_AT, minutes=30)
        cash = paid.get("TUNAI", Decimal(0))
        entries = [("MODAL_AWAL", OPENING_FLOAT, "Modal awal", opened)]
        if closed:
            entries.append(("KAS_KELUAR", PETTY_CASH, "Es batu dan gas", opened + timedelta(hours=2)))
            if cash > PETTY_CASH:
                entries.append(("PENGAMBILAN_OWNER", cash - PETTY_CASH, "Setor ke bank", closed_at))
        for kind, amount, reason, at in entries:
            entry = self._id()
            rows.add(
                "kopi_cash_movements",
                entry,
                shop.unit,
                day,
                kind,
                amount,
                reason,
                "TERCATAT",
                shop.owner,
                at,
                f"cash-{entry}",
                _hash(entry),
                at,
            )
        if not closed:
            return
        amounts = {kind: amount for kind, amount, _reason, _at in entries}
        expected = costing.expected_cash(
            amounts["MODAL_AWAL"],
            cash,
            Decimal(0),
            amounts["KAS_KELUAR"],
            Decimal(0),
            amounts.get("PENGAMBILAN_OWNER", Decimal(0)),
        )
        counted = expected - (Decimal(2_000) if self._rng.random() < 0.2 else Decimal(0))
        close = self._id()
        qris, transfer = paid.get("QRIS", Decimal(0)), paid.get("TRANSFER", Decimal(0))
        rows.add(
            "kopi_day_closes",
            close,
            shop.unit,
            day,
            expected,
            qris,
            transfer,
            counted,
            qris,
            transfer,
            None if counted == expected else "Selisih receh",
            shop.owner,
            closed_at,
            closed_at,
            False,
            f"close-{close}",
            _hash(close),
        )

    def payouts(self, first: date, until: date) -> Rows:
        """What the marketplaces paid: 30 days at a time, up to ``until``; the rest is still owed."""
        rows = Rows()
        for channel in self._shop.channels:
            start = first
            while channel.marketplace and start + timedelta(days=PAYOUT_DAYS - 1) <= until:
                end = start + timedelta(days=PAYOUT_DAYS - 1)
                days = (start + timedelta(days=offset) for offset in range(PAYOUT_DAYS))
                payout = self._id()
                rows.add(
                    "kopi_marketplace_payouts",
                    payout,
                    self._shop.unit,
                    channel.id,
                    start,
                    end,
                    sum((self.owed[channel.id, day] for day in days), Decimal(0)),
                    f"PO-{payout.hex[:12].upper()}",
                    self._shop.owner,
                    datetime(end.year, end.month, end.day, 3, tzinfo=UTC) + timedelta(days=1),
                    f"payout-{payout}",
                    _hash(payout),
                )
                start = end + timedelta(days=1)
        return rows
