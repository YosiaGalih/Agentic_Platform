"""The lines of the result and of the cash flow (docs/phase-9/DESIGN.md section 3; plan, decisions 9 and 10).

Each line is one query for the rows it is made of: the day that puts a row in a month, what the row is and its
amount, below zero where it lowers the figure. The figure on the page is the sum of these rows and a click
lists them, so the two cannot disagree. Nothing is copied from the units: a line reads what they recorded.

What stays out, and why:

* the result knows no payment from a marketplace, no goods received and no money the Owner puts in the drawer:
  the sale, the HPP and the recorded costs already say it;
* the cash flow knows no marketplace payment (the payout is the money), no refund through a marketplace (the
  payout is smaller by it), no drawer entry of goods (the goods line has them), no withheld tax and no
  royalties (the statement says how much, not when the money came)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import UUID, Date, Numeric, String, Subquery, bindparam, column, text

from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.policy import Permission
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE


class LineKey(StrEnum):
    KOPI_SALES = "KOPI_SALES"
    KOPI_PLATFORM_FEE = "KOPI_PLATFORM_FEE"
    KOPI_HPP = "KOPI_HPP"
    KOPI_WASTE = "KOPI_WASTE"
    KOPI_STOCK_DIFFERENCE = "KOPI_STOCK_DIFFERENCE"
    KOPI_REFUNDS = "KOPI_REFUNDS"
    KOPI_DRAWER = "KOPI_DRAWER"
    KOPI_PAYMENTS = "KOPI_PAYMENTS"
    KOPI_PAYOUTS = "KOPI_PAYOUTS"
    KOPI_GOODS = "KOPI_GOODS"
    KOPI_MONEY_BACK = "KOPI_MONEY_BACK"
    CLIENT_RECEIVED = "CLIENT_RECEIVED"
    CLIENT_REFUNDS = "CLIENT_REFUNDS"
    STOCK_ROYALTIES = "STOCK_ROYALTIES"
    COSTS = "COSTS"
    COSTS_PAID = "COSTS_PAID"


class SourceType(StrEnum):
    """What a row is, so that a page can lead to it."""

    KOPI_ORDER = "KOPI_ORDER"
    KOPI_ITEM = "KOPI_ITEM"
    KOPI_CASH = "KOPI_CASH"
    KOPI_PAYOUT = "KOPI_PAYOUT"
    KOPI_RECEIPT = "KOPI_RECEIPT"
    CLIENT_INVOICE = "CLIENT_INVOICE"
    CLIENT_PROJECT = "CLIENT_PROJECT"
    ROYALTY_IMPORT = "ROYALTY_IMPORT"
    EXPENSE = "EXPENSE"


@dataclass(frozen=True)
class Line:
    key: LineKey
    title: str
    basis: str  # what is counted and by which day, in the words of the page
    opens: Permission  # to see the rows; the sum needs only ``finance.read``
    rows: Subquery
    money_in: bool = False  # only the cash flow asks


def _rows(sql: str) -> Subquery:
    """``sql`` for the unit ``:unit`` (null: the company) from ``:start`` to ``:end``."""
    return (
        text(sql)
        .bindparams(
            bindparam("unit", type_=UUID(as_uuid=True)),
            bindparam("start", type_=Date()),
            bindparam("end", type_=Date()),
        )
        .columns(
            column("day", Date()),
            column("type", String()),
            column("id", UUID(as_uuid=True)),
            column("label", String()),
            column("detail", String()),
            column("amount", Numeric()),
        )
        .subquery()
    )


# ---------------------------------------------------------------------- the coffee shop
def _orders(amount: str) -> str:
    """The orders that count as sales, as in every report of the shop."""
    return f"""
        SELECT o.business_date AS day, 'KOPI_ORDER' AS type, o.id, o.number AS label, c.name AS detail,
               {amount} AS amount
        FROM app.kopi_orders o JOIN app.kopi_channels c ON c.id = o.channel_id
        WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
          AND o.status IN ('DIKONFIRMASI', 'SELESAI') AND {amount} <> 0
    """  # noqa: S608 - ``amount`` is one of the constants below


_WASTE = """
    SELECT m.business_date AS day, 'KOPI_ITEM' AS type, m.item_id AS id, i.name AS label,
           CASE WHEN m.kind = 'WASTE' THEN 'Terbuang' ELSE 'Pesanan batal, sudah dibuat' END AS detail,
           m.value AS amount
    FROM app.kopi_stock_movements m
    JOIN app.kopi_items i ON i.id = m.item_id
    LEFT JOIN app.kopi_orders o ON o.id = m.source_id AND m.source_type = 'ORDER'
    WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end AND m.value <> 0
      AND (m.kind = 'WASTE' OR (o.status = 'DIBATALKAN' AND o.cancel_stock = 'SUDAH_DIBUAT'))
"""

_STOCK_DIFFERENCE = """
    SELECT m.business_date AS day, 'KOPI_ITEM' AS type, m.item_id AS id, i.name AS label,
           CAST(NULL AS varchar) AS detail, m.value AS amount
    FROM app.kopi_stock_movements m JOIN app.kopi_items i ON i.id = m.item_id
    WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end AND m.value <> 0
      AND m.kind = 'PENYESUAIAN'
"""


def _refunds(which: str) -> str:
    """An order that was paid cannot be called off, so every refund belongs to one that counts as a sale."""
    return f"""
        SELECT r.completed_business_date AS day, 'KOPI_ORDER' AS type, o.id, o.number AS label,
               r.method AS detail, -r.amount AS amount
        FROM app.kopi_refunds r JOIN app.kopi_orders o ON o.id = r.order_id
        WHERE r.business_unit_id = :unit AND r.completed_business_date BETWEEN :start AND :end
          AND r.status = 'COMPLETED' AND {which}
    """  # noqa: S608 - ``which`` is one of the constants below


_DRAWER = """
    SELECT m.business_date AS day, 'KOPI_CASH' AS type, m.id, m.reason AS label,
           CAST(NULL AS varchar) AS detail, -m.amount AS amount
    FROM app.kopi_cash_movements m
    WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end
      AND m.kind = 'KAS_KELUAR' AND m.source_type IS NULL AND m.status = 'TERCATAT'
"""

_PAYMENTS = """
    SELECT p.business_date AS day, 'KOPI_ORDER' AS type, o.id, o.number AS label, p.method AS detail, p.amount
    FROM app.kopi_payments p JOIN app.kopi_orders o ON o.id = p.order_id
    WHERE p.business_unit_id = :unit AND p.business_date BETWEEN :start AND :end
      AND p.status = 'TERCATAT' AND p.method <> 'MARKETPLACE'
"""

_PAYOUTS = """
    SELECT CAST(timezone('Asia/Jakarta', p.recorded_at) AS date) AS day, 'KOPI_PAYOUT' AS type, p.id,
           c.name AS label, CAST(NULL AS varchar) AS detail, p.amount
    FROM app.kopi_marketplace_payouts p JOIN app.kopi_channels c ON c.id = p.channel_id
    WHERE p.business_unit_id = :unit
      AND CAST(timezone('Asia/Jakarta', p.recorded_at) AS date) BETWEEN :start AND :end
"""

_GOODS = """
    SELECT r.business_date AS day, 'KOPI_RECEIPT' AS type, r.id,
           coalesce(s.name, 'Tanpa pemasok') AS label, r.payment_source AS detail, -r.total AS amount
    FROM app.kopi_purchase_receipts r LEFT JOIN app.kopi_suppliers s ON s.id = r.supplier_id
    WHERE r.business_unit_id = :unit AND r.business_date BETWEEN :start AND :end AND r.total <> 0
"""

# ---------------------------------------------------------------------- clients
_RECEIVED = """
    SELECT p.received_on AS day, 'CLIENT_INVOICE' AS type, i.id, i.number AS label, c.display_name AS detail,
           p.cash_amount AS amount
    FROM app.client_payments p
    JOIN app.client_invoices i ON i.id = p.invoice_id
    JOIN app.client_projects pr ON pr.id = i.client_project_id
    JOIN app.clients c ON c.id = pr.client_id
    WHERE p.business_unit_id = :unit AND p.received_on BETWEEN :start AND :end
      AND p.status = 'VERIFIED' AND p.cash_amount <> 0
"""

_GIVEN_BACK = """
    SELECT r.paid_on AS day, 'CLIENT_PROJECT' AS type, pr.id, pr.title AS label, c.display_name AS detail,
           -r.amount AS amount
    FROM app.client_refunds r
    JOIN app.client_projects pr ON pr.id = r.client_project_id
    JOIN app.clients c ON c.id = pr.client_id
    WHERE r.business_unit_id = :unit AND r.paid_on BETWEEN :start AND :end AND r.status = 'COMPLETED'
"""

# ---------------------------------------------------------------------- stock video
# One row for each statement and month: its lines can be thousands, and the statement's own page has them.
_ROYALTIES = """
    SELECT max(l.period_date) AS day, 'ROYALTY_IMPORT' AS type, i.id, i.platform_key AS label,
           CAST(NULL AS varchar) AS detail, sum(l.net_amount) AS amount
    FROM app.royalty_lines l JOIN app.royalty_imports i ON i.id = l.import_id
    WHERE l.business_unit_id = :unit AND l.period_date BETWEEN :start AND :end
      AND l.parse_status = 'OK' AND i.status = 'POSTED' AND l.currency = 'IDR'
    GROUP BY i.id, i.platform_key, date_trunc('month', l.period_date)
    HAVING sum(l.net_amount) <> 0
"""


# ---------------------------------------------------------------------- costs
def _costs(day: str) -> str:
    """A cost that was taken back is in here twice, once below zero, each on its own day."""
    return f"""
        SELECT {day} AS day, 'EXPENSE' AS type, coalesce(e.reverses_id, e.id) AS id, e.kind AS label,
               e.payee AS detail, -e.amount AS amount
        FROM app.expenses e
        WHERE e.business_unit_id IS NOT DISTINCT FROM CAST(:unit AS uuid)
          AND {day} BETWEEN :start AND :end AND e.status = 'BOOKED'
    """  # noqa: S608 - ``day`` is one of the two columns below


COSTS: Final = Line(
    LineKey.COSTS,
    "Biaya",
    "Biaya yang tercatat menurut tanggal biayanya, sudah dibayar atau belum. Yang menunggu persetujuan belum "
    "dihitung.",
    Permission.FINANCE_READ,
    _rows(_costs("e.spent_on")),
)
COSTS_PAID: Final = Line(
    LineKey.COSTS_PAID,
    "Biaya dibayar",
    "Biaya dan tagihan menurut tanggal dibayar.",
    Permission.FINANCE_READ,
    _rows(_costs("e.paid_on")),
)
_DRAWER_LINE: Final = Line(
    LineKey.KOPI_DRAWER,
    "Kas keluar dari laci",
    "Uang laci untuk keperluan selain barang dagangan. Sudah dihitung di sini, jadi jangan dicatat lagi "
    "sebagai biaya.",
    Permission.KOPI_REPORTS_READ,
    _rows(_DRAWER),
)
_CLIENT_REFUND_LINE: Final = Line(
    LineKey.CLIENT_REFUNDS,
    "Uang dikembalikan ke klien",
    "Refund yang sudah ditransfer, menurut tanggal transfer.",
    Permission.CLIENTS_REPORTS_READ,
    _rows(_GIVEN_BACK),
)
_CLIENT_RECEIVED_LINE: Final = Line(
    LineKey.CLIENT_RECEIVED,
    "Uang diterima dari klien",
    "Pembayaran terverifikasi menurut tanggal diterima, tanpa PPh 23 yang dipotong klien.",
    Permission.CLIENTS_REPORTS_READ,
    _rows(_RECEIVED),
    money_in=True,
)

STATEMENT: Final[Mapping[str, tuple[Line, ...]]] = {
    KOPI_UNIT_CODE: (
        Line(
            LineKey.KOPI_SALES,
            "Penjualan bersih",
            "Pesanan yang dikonfirmasi atau selesai, sesudah promo dan diskon, menurut tanggal usaha.",
            Permission.KOPI_REPORTS_READ,
            _rows(_orders("o.total")),
        ),
        Line(
            LineKey.KOPI_PLATFORM_FEE,
            "Potongan platform",
            "Potongan marketplace yang dihitung saat pesanan dikonfirmasi.",
            Permission.KOPI_REPORTS_READ,
            _rows(_orders("-o.platform_fee")),
        ),
        Line(
            LineKey.KOPI_HPP,
            "HPP",
            "Biaya bahan pesanan itu menurut resep dan harga rata-rata saat dikonfirmasi.",
            Permission.KOPI_REPORTS_READ,
            _rows(_orders("-o.hpp_total")),
        ),
        Line(
            LineKey.KOPI_WASTE,
            "Barang terbuang",
            "Waste dan pesanan batal yang sudah dibuat, menurut nilai stoknya.",
            Permission.KOPI_REPORTS_READ,
            _rows(_WASTE),
        ),
        Line(
            LineKey.KOPI_STOCK_DIFFERENCE,
            "Selisih stok",
            "Hasil stok opname yang disetujui: minus berarti barang kurang, plus berarti lebih.",
            Permission.KOPI_REPORTS_READ,
            _rows(_STOCK_DIFFERENCE),
        ),
        Line(
            LineKey.KOPI_REFUNDS,
            "Uang dikembalikan",
            "Refund selesai, menurut tanggal usaha saat uangnya kembali. Pesanannya tetap terhitung sebagai "
            "penjualan di atas.",
            Permission.KOPI_REPORTS_READ,
            _rows(_refunds("true")),
        ),
        _DRAWER_LINE,
        COSTS,
    ),
    CLIENT_UNIT_CODE: (_CLIENT_RECEIVED_LINE, _CLIENT_REFUND_LINE, COSTS),
    STOCK_UNIT_CODE: (
        Line(
            LineKey.STOCK_ROYALTIES,
            "Royalti rupiah",
            "Royalti neto dari laporan yang sudah diposting, menurut tanggal di laporan. Mata uang lain "
            "ditampilkan terpisah dan tidak dijumlahkan.",
            Permission.STOCK_ROYALTIES_READ,
            _rows(_ROYALTIES),
        ),
        COSTS,
    ),
}

CASH_FLOW: Final[Mapping[str, tuple[Line, ...]]] = {
    KOPI_UNIT_CODE: (
        Line(
            LineKey.KOPI_PAYMENTS,
            "Pembayaran pelanggan",
            "Tunai, QRIS, dan transfer menurut tanggal usaha. Uang marketplace dihitung saat cair.",
            Permission.KOPI_REPORTS_READ,
            _rows(_PAYMENTS),
            money_in=True,
        ),
        Line(
            LineKey.KOPI_PAYOUTS,
            "Pencairan marketplace",
            "Menurut hari pencairannya dicatat.",
            Permission.KOPI_REPORTS_READ,
            _rows(_PAYOUTS),
            money_in=True,
        ),
        Line(
            LineKey.KOPI_GOODS,
            "Barang dibeli",
            "Barang yang diterima, dibayar dari laci maupun transfer, menurut tanggal usaha.",
            Permission.KOPI_REPORTS_READ,
            _rows(_GOODS),
        ),
        _DRAWER_LINE,
        Line(
            LineKey.KOPI_MONEY_BACK,
            "Uang dikembalikan",
            "Refund selesai dari laci atau rekening. Refund lewat marketplace sudah mengurangi pencairannya.",
            Permission.KOPI_REPORTS_READ,
            _rows(_refunds("r.method <> 'MARKETPLACE'")),
        ),
        COSTS_PAID,
    ),
    CLIENT_UNIT_CODE: (_CLIENT_RECEIVED_LINE, _CLIENT_REFUND_LINE, COSTS_PAID),
    STOCK_UNIT_CODE: (COSTS_PAID,),
}

COMPANY_LINES: Final[tuple[Line, ...]] = (COSTS, COSTS_PAID)


def line_of(unit_code: str | None, key: LineKey) -> Line | None:
    """The line ``key`` of a unit, or of the whole company."""
    lines: tuple[Any, ...] = (
        COMPANY_LINES if unit_code is None else STATEMENT.get(unit_code, ()) + CASH_FLOW.get(unit_code, ())
    )
    return next((line for line in lines if line.key is key), None)
