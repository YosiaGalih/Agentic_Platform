"""The copy a person asked for: what the office keeps about them, as one file they can open themselves.

Every column is named here; ``tests/integration/test_privacy_columns.py`` fails when a column that may hold a
person's words or contact is added and nobody decided whether it belongs in this file. What is not in it
(PDFs, proofs, videos) is counted in the last lines, so the copy never looks more complete than it is."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.clients.numbering import JAKARTA
from app.domains.clients.reports import Cell, report_csv
from app.domains.privacy.people import PersonRow, remains
from app.infrastructure.models import Client, KopiCustomer

HEADER: Final = ("Bagian", "Nomor", "Tanggal", "Isi", "Jumlah (Rp)")
STATUS: Final = {
    "ACTIVE": "aktif",
    "ARCHIVED": "diarsipkan",
    "DRAFT": "draf",
    "MENUNGGU_DISKON": "menunggu persetujuan diskon",
    "DIKONFIRMASI": "dikonfirmasi",
    "SELESAI": "selesai",
    "DIBATALKAN": "dibatalkan",
    "TERCATAT": "tercatat",
    "DIBALIK": "dibalik",
    "PENDING_APPROVAL": "menunggu persetujuan",
    "APPROVED": "disetujui",
    "SENT": "dikirim",
    "ACCEPTED": "diterima",
    "DECLINED": "ditolak klien",
    "REJECTED": "ditolak",
    "WITHDRAWN": "ditarik",
    "OPEN": "berjalan",
    "COMPLETED": "selesai",
    "CANCELLED": "dibatalkan",
    "ISSUED": "terbit",
    "VOID": "batal",
    "CLOSED": "ditutup",
    "PENDING_VERIFICATION": "menunggu pemeriksaan",
    "VERIFIED": "diperiksa",
    "REVERSED": "dibalik",
    "REQUESTED": "diminta",
    "SUPERSEDED": "diganti versi lain",
}
NOT_INCLUDED: Final = {
    "DOCUMENTS": "Dokumen PDF (penawaran, invoice, kwitansi)",
    "PROOFS": "File bukti (transfer, potong pajak, persetujuan)",
    "PROJECTS": "Proyek: catatan pengerjaan, tahap, dan video yang dikirim",
    "STUDIO": "Proyek studio: brief, storyboard, komentar, dan videonya",
    "TASKS": "Tugas kantor yang terhubung, termasuk draf pesan yang disiapkan AI",
}
_CLIENT_FIELDS: Final = (
    ("display_name", "Nama"),
    ("contact_name", "Kontak"),
    ("phone", "Telepon"),
    ("email", "Email"),
    ("billing_address", "Alamat tagihan"),
    ("npwp", "NPWP"),
    ("note", "Catatan kami"),
)

_KOPI_LINES = text(
    """
    WITH orders AS (
        SELECT o.id, o.number, o.business_date, o.status, o.note, o.total, o.cancel_reason, o.created_at
        FROM app.kopi_orders o WHERE o.customer_id = :person
    ), lines AS (
        SELECT l.order_id, string_agg(
            l.quantity || ' x ' || coalesce(l.product_name, p.name) || coalesce(' (' || (
                SELECT string_agg(coalesce(x.option_name, x.option_code), ', ' ORDER BY x.option_code)
                FROM app.kopi_order_line_options x WHERE x.line_id = l.id
            ) || ')', ''), '; ' ORDER BY l.line_no
        ) AS words
        FROM app.kopi_order_lines l JOIN app.kopi_products p ON p.id = l.product_id
        WHERE l.order_id IN (SELECT id FROM orders) GROUP BY l.order_id
    )
    SELECT 1 AS part, 'Pesanan' AS section, o.number, o.business_date AS day, o.status, o.total AS amount,
           concat_ws('. ', l.words, 'Catatan: ' || o.note, 'Alasan batal: ' || o.cancel_reason) AS words,
           o.created_at AS written, CAST(NULL AS text) AS which
    FROM orders o LEFT JOIN lines l ON l.order_id = o.id
    UNION ALL
    SELECT 2, 'Pembayaran', o.number, p.business_date, p.status, p.amount,
           concat_ws('. ', p.method, 'Referensi: ' || p.reference), p.recorded_at, NULL
    FROM app.kopi_payments p JOIN orders o ON o.id = p.order_id
    UNION ALL
    SELECT 3, 'Uang kembali', o.number,
           coalesce(r.completed_business_date, CAST(timezone('Asia/Jakarta', r.requested_at) AS date)),
           r.status, r.amount,
           concat_ws('. ', r.method, 'Alasan: ' || r.reason, 'Referensi: ' || r.reference),
           r.requested_at, NULL
    FROM app.kopi_refunds r JOIN orders o ON o.id = r.order_id
    ORDER BY part, written
    """
)
_CLIENT_LINES = text(
    """
    WITH projects AS (SELECT p.* FROM app.client_projects p WHERE p.client_id = :person),
    invoices AS (
        SELECT i.* FROM app.client_invoices i WHERE i.client_project_id IN (SELECT id FROM projects)
    ),
    payments AS (SELECT p.*, i.number FROM app.client_payments p JOIN invoices i ON i.id = p.invoice_id)
    SELECT 1 AS part, 'Penawaran' AS section, q.number,
           CAST(timezone('Asia/Jakarta', v.created_at) AS date) AS day,
           CASE WHEN v.id = q.current_version_id THEN q.status ELSE 'SUPERSEDED' END AS status,
           v.total AS amount,
           concat_ws('. ', v.title, v.scope, 'Tidak termasuk: ' || v.exclusions,
                     'Catatan: ' || v.client_note) AS words,
           v.created_at AS written, 'versi ' || v.version_no || ', ' AS which
    FROM app.client_quotes q JOIN app.client_quote_versions v ON v.quote_id = q.id
    WHERE q.client_id = :person
    UNION ALL
    SELECT 2, 'Proyek', p.code, CAST(timezone('Asia/Jakarta', p.created_at) AS date), p.lifecycle,
           p.contract_total, concat_ws('. ', p.title, 'Alasan batal: ' || p.cancel_reason), p.created_at, NULL
    FROM projects p
    UNION ALL
    SELECT 3, 'Invoice', i.number, i.issued_on, i.state, i.amount,
           concat_ws('. ', 'Jatuh tempo ' || to_char(i.due_on, 'YYYY-MM-DD'),
                     'Alasan batal: ' || i.void_reason),
           i.issued_at, NULL
    FROM invoices i
    UNION ALL
    SELECT 4, 'Pembayaran', p.number, p.received_on, p.status, p.cash_amount,
           concat_ws('. ', p.method, 'PPh 23 dipotong: Rp ' || nullif(trunc(p.withholding_amount), 0),
                     'Bukti potong: ' || p.withholding_ref, 'Referensi bank: ' || p.bank_reference,
                     'Catatan: ' || p.note, 'Alasan ditolak: ' || p.reject_reason,
                     'Alasan dibalik: ' || p.reverse_reason),
           p.recorded_at, NULL
    FROM payments p
    UNION ALL
    SELECT 5, 'Kwitansi', r.number, r.issued_on, r.status, r.amount, '', r.issued_at, NULL
    FROM app.client_receipts r WHERE r.payment_id IN (SELECT id FROM payments)
    UNION ALL
    SELECT 6, 'Uang kembali', p.code, CAST(timezone('Asia/Jakarta', r.requested_at) AS date), r.status,
           r.amount, concat_ws('. ', 'Alasan: ' || r.reason, 'Referensi bank: ' || r.bank_reference),
           r.requested_at, NULL
    FROM app.client_refunds r JOIN projects p ON p.id = r.client_project_id
    ORDER BY part, written
    """
)


def _own(row: PersonRow) -> list[tuple[str, str | None]]:
    if isinstance(row, KopiCustomer):
        return [("Nama", row.name), ("Telepon", row.phone)]
    return [(label, getattr(row, name)) for name, label in _CLIENT_FIELDS]


async def copy_lines(session: AsyncSession, row: PersonRow) -> list[Sequence[Cell]]:
    since = row.created_at.astimezone(JAKARTA).date()
    lines: list[Sequence[Cell]] = [
        ("Data diri", None, since, f"{label}: {value}", None) for label, value in _own(row) if value
    ]
    lines.append(("Data diri", None, since, f"Tercatat sejak tanggal ini, {STATUS[row.status]}", None))
    statement = _CLIENT_LINES if isinstance(row, Client) else _KOPI_LINES
    for found in await session.execute(statement, {"person": row.id}):
        state = f"{found.which or ''}{STATUS.get(found.status, found.status)}"
        words = ". ".join(part for part in (state, found.words) if part)
        amount = None if found.amount is None else Decimal(found.amount)
        lines.append((found.section, found.number, found.day, words, amount))
    lines += [
        ("Tidak di file ini", None, None, f"{NOT_INCLUDED[left.code]}: {left.count}", None)
        for left in await remains(session, row)
        if left.code in NOT_INCLUDED
    ]
    return lines


def copy_filename(request_id: uuid.UUID, now: datetime) -> str:
    """Without a name: the file is saved and sent, and its name is seen by everybody on the way."""
    return f"salinan-data-{now.astimezone(JAKARTA):%Y%m%d}-{str(request_id)[:8]}.csv"


async def copy_csv(session: AsyncSession, row: PersonRow) -> bytes:
    return report_csv(HEADER, await copy_lines(session, row))
