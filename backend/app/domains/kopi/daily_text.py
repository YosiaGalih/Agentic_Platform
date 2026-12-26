"""One business date in a few Indonesian sentences (docs/phase-6/DESIGN.md sections 5.3 and 19).

Written by code from the daily report, so it costs nothing and never says a figure the report does not have.
It holds names of materials people typed: readers show it as text.

* An open day is marked provisional and is not compared: half a day against whole ones always looks bad.
* The stock is the position when the report was read. On a later day the sentence says so, because the
  report does not know what was in stock that evening.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from app.domains.clients.pricing import format_rupiah
from app.domains.kopi.costing import change_percent
from app.domains.kopi.reports import FINAL, DailyReport, StockLevel

NAMED_ITEMS = 3
_METHOD_WORDS = {"TUNAI": "Kas", "QRIS": "QRIS", "TRANSFER": "Transfer"}


def _names(levels: Sequence[StockLevel], cut: bool) -> str:
    names = [level.item_name for level in levels[:NAMED_ITEMS]]
    if len(levels) > NAMED_ITEMS:
        names.append("lainnya" if cut else f"{len(levels) - NAMED_ITEMS} lainnya")
    if len(names) > 2:
        return f"{', '.join(names[:-1])}, dan {names[-1]}"
    return " dan ".join(names)


def _sales(report: DailyReport) -> str:
    orders = report.summary.order_count
    if orders == 0:
        return "Tidak ada pesanan."
    net = report.summary.figures.net
    text = f"Penjualan bersih {format_rupiah(net)} dari {orders} pesanan"
    average = report.average_net if report.status == FINAL else None
    change = None if average is None else change_percent(net, average)
    if change is None:
        return f"{text}."
    if change == 0:
        return f"{text}, sama dengan rata-rata 7 hari."
    side = "atas" if change > 0 else "bawah"
    return f"{text}, {abs(change)}% di {side} rata-rata 7 hari."


def _counts(report: DailyReport) -> list[str]:
    """What was counted at the close and does not match what was recorded."""
    found = []
    for row in report.payments_by_method:
        gap: Decimal | None = row.difference
        if row.method in _METHOD_WORDS and gap:
            side = "lebih" if gap > 0 else "kurang"
            found.append(f"{_METHOD_WORDS[row.method]} {side} {format_rupiah(abs(gap))}.")
    return found


def _stock(report: DailyReport) -> list[str]:
    cut = "current_stock" in report.truncated
    stock = report.current_stock
    below_zero = f"{_names(stock.negative_stock, cut)} di bawah nol, catatannya perlu dicek"
    below_minimum = f"{_names(stock.low_stock, cut)} di bawah minimum"
    if report.is_today:
        found = [f"Stok {below_zero}."] if stock.negative_stock else []
        return found + ([f"{below_minimum}."] if stock.low_stock else [])
    parts = [below_zero] if stock.negative_stock else []
    parts += [below_minimum] if stock.low_stock else []
    return [f"Stok saat ini: {'; '.join(parts)}."] if parts else []


def daily_text(report: DailyReport) -> str:
    opening = [] if report.status == FINAL else ["Sementara, hari belum ditutup."]
    return " ".join([*opening, _sales(report), *_counts(report), *_stock(report)])
