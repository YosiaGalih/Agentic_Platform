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
class Source:
    """One question to the books in two shapes: the rows with their names, and only the day and amount of
    each. The sum is made of the second, so who may count but not read names (the scheduler) gets the same
    number."""

    rows: Subquery
    amounts: Subquery


@dataclass(frozen=True)
class Line:
    key: LineKey
    title: str
    basis: str  # what is counted and by which day, in the words of the page
    opens: Permission  # to see the rows; the sum needs only ``finance.read``
    source: Source
    money_in: bool = False  # only the cash flow asks


_SPAN: Final = (
    bindparam("unit", type_=UUID(as_uuid=True)),
    bindparam("start", type_=Date()),
    bindparam("end", type_=Date()),
)
_NONE: Final = "CAST(NULL AS varchar)"


def _source(
    kind: SourceType, *, day: str, amount: str, id: str, label: str, detail: str = _NONE, found: str
) -> Source:
    """``found`` is everything after FROM: for the unit ``:unit`` (null: the company), from ``:start`` to
    ``:end``. Every part is a constant of this file, put together when the module loads; what a request asks
    for arrives only in the bound parameters of ``_SPAN``. That is why bandit's B608 is answered here."""
    rows = f"SELECT {day} AS day, '{kind.value}' AS type, {id} AS id, {label} AS label, {detail} AS detail, {amount} AS amount FROM {found}"  # noqa: E501, S608  # nosec B608
    amounts = f"SELECT {day} AS day, {amount} AS amount FROM {found}"  # noqa: S608  # nosec B608
    return Source(
        rows=text(rows)
        .bindparams(*_SPAN)
        .columns(
            column("day", Date()),
            column("type", String()),
            column("id", UUID(as_uuid=True)),
            column("label", String()),
            column("detail", String()),
            column("amount", Numeric()),
        )
        .subquery(),
        amounts=text(amounts)
        .bindparams(*_SPAN)
        .columns(column("day", Date()), column("amount", Numeric()))
        .subquery(),
    )


# ---------------------------------------------------------------------- the coffee shop
def _orders(amount: str) -> Source:
    """The orders that count as sales, as in every report of the shop."""
    return _source(
        SourceType.KOPI_ORDER,
        day="o.business_date",
        amount=amount,
        id="o.id",
        label="o.number",
        detail="c.name",
        found=f"""
            app.kopi_orders o JOIN app.kopi_channels c ON c.id = o.channel_id
            WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
              AND o.status IN ('DIKONFIRMASI', 'SELESAI') AND {amount} <> 0
        """,
    )


_WASTE: Final = _source(
    SourceType.KOPI_ITEM,
    day="m.business_date",
    amount="m.value",
    id="m.item_id",
    label="i.name",
    detail="CASE WHEN m.kind = 'WASTE' THEN 'Terbuang' ELSE 'Pesanan batal, sudah dibuat' END",
    found="""
        app.kopi_stock_movements m
        JOIN app.kopi_items i ON i.id = m.item_id
        LEFT JOIN app.kopi_orders o ON o.id = m.source_id AND m.source_type = 'ORDER'
        WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end AND m.value <> 0
          AND (m.kind = 'WASTE' OR (o.status = 'DIBATALKAN' AND o.cancel_stock = 'SUDAH_DIBUAT'))
    """,
)
_STOCK_DIFFERENCE: Final = _source(
    SourceType.KOPI_ITEM,
    day="m.business_date",
    amount="m.value",
    id="m.item_id",
    label="i.name",
    found="""
        app.kopi_stock_movements m JOIN app.kopi_items i ON i.id = m.item_id
        WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end AND m.value <> 0
          AND m.kind = 'PENYESUAIAN'
    """,
)


def _refunds(which: str) -> Source:
    """An order that was paid cannot be called off, so every refund belongs to one that counts as a sale."""
    return _source(
        SourceType.KOPI_ORDER,
        day="r.completed_business_date",
        amount="-r.amount",
        id="o.id",
        label="o.number",
        detail="r.method",
        found=f"""
            app.kopi_refunds r JOIN app.kopi_orders o ON o.id = r.order_id
            WHERE r.business_unit_id = :unit AND r.completed_business_date BETWEEN :start AND :end
              AND r.status = 'COMPLETED' AND {which}
        """,
    )


_DRAWER: Final = _source(
    SourceType.KOPI_CASH,
    day="m.business_date",
    amount="-m.amount",
    id="m.id",
    label="m.reason",
    found="""
        app.kopi_cash_movements m
        WHERE m.business_unit_id = :unit AND m.business_date BETWEEN :start AND :end
          AND m.kind = 'KAS_KELUAR' AND m.source_type IS NULL AND m.status = 'TERCATAT'
    """,
)
_PAYMENTS: Final = _source(
    SourceType.KOPI_ORDER,
    day="p.business_date",
    amount="p.amount",
    id="o.id",
    label="o.number",
    detail="p.method",
    found="""
        app.kopi_payments p JOIN app.kopi_orders o ON o.id = p.order_id
        WHERE p.business_unit_id = :unit AND p.business_date BETWEEN :start AND :end
          AND p.status = 'TERCATAT' AND p.method <> 'MARKETPLACE'
    """,
)
_PAID_OUT_ON: Final = "CAST(timezone('Asia/Jakarta', p.recorded_at) AS date)"
_PAYOUTS: Final = _source(
    SourceType.KOPI_PAYOUT,
    day=_PAID_OUT_ON,
    amount="p.amount",
    id="p.id",
    label="c.name",
    found=f"""
        app.kopi_marketplace_payouts p JOIN app.kopi_channels c ON c.id = p.channel_id
        WHERE p.business_unit_id = :unit AND {_PAID_OUT_ON} BETWEEN :start AND :end
    """,
)
# A receipt that was called off is in here twice, the second time on the day it was called off.
_GOODS: Final = _source(
    SourceType.KOPI_RECEIPT,
    day="g.day",
    amount="g.amount",
    id="r.id",
    label="coalesce(s.name, 'Tanpa pemasok')",
    detail="g.detail",
    found="""
        app.kopi_purchase_receipts r
        LEFT JOIN app.kopi_suppliers s ON s.id = r.supplier_id
        LEFT JOIN app.kopi_receipt_voids v ON v.receipt_id = r.id
        CROSS JOIN LATERAL (
            VALUES (r.business_date, -r.total, r.payment_source), (v.business_date, r.total, 'DIBATALKAN')
        ) AS g (day, amount, detail)
        WHERE r.business_unit_id = :unit AND g.day BETWEEN :start AND :end AND r.total <> 0
          AND r.payment_source <> 'LAINNYA'
    """,
)

# ---------------------------------------------------------------------- clients
_RECEIVED: Final = _source(
    SourceType.CLIENT_INVOICE,
    day="p.received_on",
    amount="p.cash_amount",
    id="i.id",
    label="i.number",
    detail="c.display_name",
    found="""
        app.client_payments p
        JOIN app.client_invoices i ON i.id = p.invoice_id
        JOIN app.client_projects pr ON pr.id = i.client_project_id
        JOIN app.clients c ON c.id = pr.client_id
        WHERE p.business_unit_id = :unit AND p.received_on BETWEEN :start AND :end
          AND p.status = 'VERIFIED' AND p.cash_amount <> 0
    """,
)
_GIVEN_BACK: Final = _source(
    SourceType.CLIENT_PROJECT,
    day="r.paid_on",
    amount="-r.amount",
    id="pr.id",
    label="pr.title",
    detail="c.display_name",
    found="""
        app.client_refunds r
        JOIN app.client_projects pr ON pr.id = r.client_project_id
        JOIN app.clients c ON c.id = pr.client_id
        WHERE r.business_unit_id = :unit AND r.paid_on BETWEEN :start AND :end AND r.status = 'COMPLETED'
    """,
)

# ---------------------------------------------------------------------- stock video
# One row for each statement and month: its lines can be thousands, and the statement's own page has them.
_ROYALTIES: Final = _source(
    SourceType.ROYALTY_IMPORT,
    day="max(l.period_date)",
    amount="sum(l.net_amount)",
    id="i.id",
    label="i.platform_key",
    found="""
        app.royalty_lines l JOIN app.royalty_imports i ON i.id = l.import_id
        WHERE l.business_unit_id = :unit AND l.period_date BETWEEN :start AND :end
          AND l.parse_status = 'OK' AND i.status = 'POSTED' AND l.currency = 'IDR'
        GROUP BY i.id, date_trunc('month', l.period_date)
        HAVING sum(l.net_amount) <> 0
    """,
)


# ---------------------------------------------------------------------- costs
def _costs(day: str) -> Source:
    """A cost that was taken back is in here twice, once below zero, each on its own day."""
    return _source(
        SourceType.EXPENSE,
        day=day,
        amount="-e.amount",
        id="coalesce(e.reverses_id, e.id)",
        label="e.kind",
        detail="e.payee",
        found=f"""
            app.expenses e
            WHERE e.business_unit_id IS NOT DISTINCT FROM CAST(:unit AS uuid)
              AND {day} BETWEEN :start AND :end AND e.status = 'BOOKED'
        """,
    )


COSTS: Final = Line(
    LineKey.COSTS,
    "Biaya",
    "Biaya yang tercatat menurut tanggal biayanya, sudah dibayar atau belum. Yang menunggu persetujuan belum "
    "dihitung.",
    Permission.FINANCE_READ,
    _costs("e.spent_on"),
)
COSTS_PAID: Final = Line(
    LineKey.COSTS_PAID,
    "Biaya dibayar",
    "Biaya dan tagihan menurut tanggal dibayar.",
    Permission.FINANCE_READ,
    _costs("e.paid_on"),
)
_DRAWER_LINE: Final = Line(
    LineKey.KOPI_DRAWER,
    "Kas keluar dari laci",
    "Uang laci untuk keperluan selain barang dagangan. Sudah dihitung di sini, jadi jangan dicatat lagi "
    "sebagai biaya.",
    Permission.KOPI_REPORTS_READ,
    _DRAWER,
)
_CLIENT_REFUND_LINE: Final = Line(
    LineKey.CLIENT_REFUNDS,
    "Uang dikembalikan ke klien",
    "Refund yang sudah ditransfer, menurut tanggal transfer.",
    Permission.CLIENTS_REPORTS_READ,
    _GIVEN_BACK,
)
_CLIENT_RECEIVED_LINE: Final = Line(
    LineKey.CLIENT_RECEIVED,
    "Uang diterima dari klien",
    "Pembayaran terverifikasi menurut tanggal diterima, tanpa PPh 23 yang dipotong klien.",
    Permission.CLIENTS_REPORTS_READ,
    _RECEIVED,
    money_in=True,
)

STATEMENT: Final[Mapping[str, tuple[Line, ...]]] = {
    KOPI_UNIT_CODE: (
        Line(
            LineKey.KOPI_SALES,
            "Penjualan bersih",
            "Pesanan yang dikonfirmasi atau selesai, sesudah promo dan diskon, menurut tanggal usaha.",
            Permission.KOPI_REPORTS_READ,
            _orders("o.total"),
        ),
        Line(
            LineKey.KOPI_PLATFORM_FEE,
            "Potongan platform",
            "Potongan marketplace yang dihitung saat pesanan dikonfirmasi.",
            Permission.KOPI_REPORTS_READ,
            _orders("-o.platform_fee"),
        ),
        Line(
            LineKey.KOPI_HPP,
            "HPP",
            "Biaya bahan pesanan itu menurut resep dan harga rata-rata saat dikonfirmasi.",
            Permission.KOPI_REPORTS_READ,
            _orders("-o.hpp_total"),
        ),
        Line(
            LineKey.KOPI_WASTE,
            "Barang terbuang",
            "Waste dan pesanan batal yang sudah dibuat, menurut nilai stoknya.",
            Permission.KOPI_REPORTS_READ,
            _WASTE,
        ),
        Line(
            LineKey.KOPI_STOCK_DIFFERENCE,
            "Selisih stok",
            "Hasil stok opname yang disetujui: minus berarti barang kurang, plus berarti lebih.",
            Permission.KOPI_REPORTS_READ,
            _STOCK_DIFFERENCE,
        ),
        Line(
            LineKey.KOPI_REFUNDS,
            "Uang dikembalikan",
            "Refund selesai, menurut tanggal usaha saat uangnya kembali. Pesanannya tetap terhitung sebagai "
            "penjualan di atas.",
            Permission.KOPI_REPORTS_READ,
            _refunds("true"),
        ),
        _DRAWER_LINE,
        COSTS,
    ),
    CLIENT_UNIT_CODE: (_CLIENT_RECEIVED_LINE, _CLIENT_REFUND_LINE, COSTS),
    STOCK_UNIT_CODE: (
        Line(
            LineKey.STOCK_ROYALTIES,
            "Royalti rupiah",
            "Royalti neto dari laporan yang sudah diposting, menurut tanggal di laporan. Baris tanpa "
            "nilai neto dan mata uang lain ditampilkan terpisah dan tidak dijumlahkan.",
            Permission.STOCK_ROYALTIES_READ,
            _ROYALTIES,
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
            _PAYMENTS,
            money_in=True,
        ),
        Line(
            LineKey.KOPI_PAYOUTS,
            "Pencairan marketplace",
            "Menurut hari pencairannya dicatat.",
            Permission.KOPI_REPORTS_READ,
            _PAYOUTS,
            money_in=True,
        ),
        Line(
            LineKey.KOPI_GOODS,
            "Barang dibeli",
            "Barang yang diterima dan dibayar dari laci atau lewat transfer, menurut tanggal usaha. "
            "Penerimaan yang dibatalkan dikurangkan pada hari pembatalannya; barang tanpa bayar tidak "
            "dihitung.",
            Permission.KOPI_REPORTS_READ,
            _GOODS,
        ),
        _DRAWER_LINE,
        Line(
            LineKey.KOPI_MONEY_BACK,
            "Uang dikembalikan",
            "Refund selesai dari laci atau rekening. Refund lewat marketplace sudah mengurangi pencairannya.",
            Permission.KOPI_REPORTS_READ,
            _refunds("r.method <> 'MARKETPLACE'"),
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
