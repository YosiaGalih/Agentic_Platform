"""The Kopi period report as a CSV file (docs/phase-5/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 13).

One row per business date, product and channel, then the caveat. Every cell is quoted. A text cell (a product
or channel name somebody typed) that a spreadsheet would read as a formula, after leading spaces, gets a
leading ``'``; a number the backend computed is written as it is, so a loss stays ``-5000``. HPP is rounded
to the whole rupiah here; the JSON report keeps its 4 places.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.costing import whole_rupiah

HEADER = (
    "tanggal",
    "kode_produk",
    "nama_produk",
    "kanal",
    "jumlah",
    "penjualan_kotor",
    "promo",
    "diskon",
    "penjualan_bersih",
    "potongan_platform",
    "hpp",
    "laba_kotor",
)
CAVEAT = (
    "Laba kotor = penjualan bersih \u2212 potongan platform \u2212 HPP; belum dikurangi biaya operasional "
    "dan overhead."
)
NOTE_LABEL = "Catatan"

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_BOM = "\ufeff"


@dataclass(frozen=True, slots=True)
class PeriodCsvRow:
    business_date: date
    product_code: str
    product_name: str
    channel_name: str
    quantity: int
    gross: Decimal
    promo: Decimal
    discount: Decimal
    net: Decimal
    platform_fee: Decimal
    hpp: Decimal
    gross_profit: Decimal


def _text(value: str) -> str:
    return f"'{value}" if value.lstrip(" ").startswith(_FORMULA_PREFIXES) else value


def _cells(row: PeriodCsvRow) -> list[str]:
    return [
        row.business_date.isoformat(),
        _text(row.product_code),
        _text(row.product_name),
        _text(row.channel_name),
        str(row.quantity),
        rupiah_text(row.gross),
        rupiah_text(row.promo),
        rupiah_text(row.discount),
        rupiah_text(row.net),
        rupiah_text(row.platform_fee),
        rupiah_text(whole_rupiah(row.hpp)),
        rupiah_text(row.gross_profit),
    ]


def period_csv(rows: Iterable[PeriodCsvRow]) -> str:
    buffer = io.StringIO(newline="")
    buffer.write(_BOM)
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(HEADER)
    for row in rows:
        writer.writerow(_cells(row))
    writer.writerow((NOTE_LABEL, CAVEAT))
    return buffer.getvalue()
