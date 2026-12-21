"""Quote, invoice and receipt PDFs (docs/phase-4/DESIGN.md sections 5.3, 5.7, 5.12 and 7).

Every piece of text, trusted or not, is drawn as a plain string on a reportlab canvas (``drawString``),
wrapped with ``simpleSplit`` and, where a word is wider than its column, character by character. No
``Paragraph`` or platypus (their markup reads tags and links), no links, JavaScript or attachments. The canvas
is ``invariant``, so the same document always gives the same bytes, and the metadata holds only the
document's title and number. A document longer than ``MAX_PAGES`` is refused (``DocumentTooLong``); the text
bounds of ``clients.text`` keep every real document well below it.

Fonts: Noto Sans Regular and Bold, the hinted TTFs of the notofonts/latin-greek-cyrillic release
NotoSans-v2.015 (the Bold is byte for byte the render sandbox's font), SIL Open Font License 1.1
(fonts/OFL.txt):

- NotoSans-Regular.ttf  SHA-256 478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823
- NotoSans-Bold.ttf     SHA-256 1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913

Both are checked against these digests before their first use. Characters they lack (CJK, emoji) print as
empty glyphs, never as an error.

Amounts arrive computed (``pricing.py``, in the database transaction); this module only prints them.
"""

from __future__ import annotations

import hashlib
import io
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Final, Literal

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.domains.clients.pricing import format_rupiah
from app.domains.clients.terbilang import terbilang

MAX_PAGES: Final = 10
DP_NON_REFUNDABLE: Final = "DP tidak dapat dikembalikan setelah produksi dimulai."
E_METERAI_LABEL: Final = "e-meterai"
E_METERAI_ABOVE: Final = Decimal(
    5_000_000
)  # cash received above this needs a Rp 10.000 stamp duty (UU 10/2020)
FONT_SHA256: Final = {
    "NotoSans-Regular.ttf": "478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823",
    "NotoSans-Bold.ttf": "1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913",
}

InvoiceKind = Literal["DP", "FINAL", "ADDITIONAL"]

_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGULAR = "KBT-NotoSans"
_BOLD = "KBT-NotoSans-Bold"
_MONTHS = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)  # fmt: skip
# reportlab keeps per-document font state in shared objects: one render at a time.
_RENDER_LOCK = threading.Lock()

_PAGE_WIDTH, _PAGE_HEIGHT = A4
_LEFT = 50.0
_RIGHT = _PAGE_WIDTH - 50.0
_WIDTH = _RIGHT - _LEFT
_TOP = _PAGE_HEIGHT - 50.0
_BOTTOM = 60.0
_FOOTER_Y = 36.0
_BODY = 9.0
_SMALL = 8.0
_LEADING = 12.0
_SMALL_LEADING = 10.5

# Line table: number, item (wrapped), quantity, unit price and line total (right-aligned).
_COL_ITEM = _LEFT + 20
_COL_QTY_RIGHT = _LEFT + 305
_COL_PRICE_RIGHT = _LEFT + 407
_ITEM_WIDTH = _COL_QTY_RIGHT - 28 - _COL_ITEM
# Totals: labels from here, amounts right-aligned at _RIGHT.
_TOTALS_LABEL = _LEFT + 260
# Label and value rows (receipt, references): values start here.
_VALUE_X = _LEFT + 120


class DocumentTooLong(Exception):
    """The document would need more than ``MAX_PAGES`` pages."""


@dataclass(frozen=True)
class Issuer:
    """The active document profile of the business unit (``client_document_profiles``)."""

    business_name: str
    address: str | None
    phone: str | None
    email: str | None
    npwp: str | None


@dataclass(frozen=True)
class BankAccount:
    bank_name: str
    account_number: str
    account_holder: str


@dataclass(frozen=True)
class DocumentLine:
    """One quote line as stored; ``revision_allowance`` is set for the lines that make videos."""

    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    revision_allowance: int | None = None


@dataclass(frozen=True)
class QuoteDocument:
    number: str
    version_number: int
    issued_on: date
    valid_until: date
    delivery_due: date | None
    issuer: Issuer
    bank: BankAccount
    client_name: str
    client_contact: str | None
    title: str
    scope: str | None
    exclusions: str | None
    client_note: str | None
    lines: tuple[DocumentLine, ...]
    subtotal: Decimal
    discount_percent: int
    discount: Decimal
    total: Decimal
    dp_percent: int
    dp_amount: Decimal
    final_amount: Decimal


@dataclass(frozen=True)
class InvoiceDocument:
    number: str
    kind: InvoiceKind
    issued_on: date
    due_on: date
    issuer: Issuer
    bank: BankAccount
    client_name: str
    project_title: str
    quote_number: str
    quote_version: int
    lines: tuple[DocumentLine, ...]
    quote_total: Decimal
    dp_percent: int
    amount_due: Decimal


@dataclass(frozen=True)
class ReceiptDocument:
    number: str
    received_on: date
    issuer: Issuer
    client_name: str
    cash_amount: Decimal
    invoice_number: str
    project_title: str
    withholding_amount: Decimal = Decimal(0)
    withholding_reference: str | None = None


def verified_font_bytes(path: Path, sha256: str) -> bytes:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"font file {path.name} does not match its recorded SHA-256")
    return data


@cache
def _register_fonts() -> None:
    for name, file in ((_REGULAR, "NotoSans-Regular.ttf"), (_BOLD, "NotoSans-Bold.ttf")):
        data = verified_font_bytes(_FONT_DIR / file, FONT_SHA256[file])
        pdfmetrics.registerFont(TTFont(name, io.BytesIO(data)))


def long_date(value: date) -> str:
    """``21 Desember 2026``."""
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}"


def _font(bold: bool) -> str:
    return _BOLD if bold else _REGULAR


def _width(text: str, *, bold: bool = False, size: float = _BODY) -> float:
    return float(pdfmetrics.stringWidth(text, _font(bold), size))


def _break_word(line: str, width: float, *, bold: bool, size: float) -> list[str]:
    """A line still wider than its column (a word without spaces), split character by character."""
    if _width(line, bold=bold, size=size) <= width:
        return [line]
    pieces: list[str] = []
    current = ""
    for character in line:
        if current and _width(current + character, bold=bold, size=size) > width:
            pieces.append(current)
            current = character
        else:
            current += character
    pieces.append(current)
    return pieces


def wrap(text: str, width: float, *, bold: bool = False, size: float = _BODY) -> list[str]:
    """Lines of at most ``width`` points; the text's own line breaks are kept, blank lines included."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        for line in simpleSplit(paragraph, _font(bold), size, width):
            lines.extend(_break_word(line, width, bold=bold, size=size))
    return lines


class _Writer:
    """A top-down cursor over A4 pages, with a footer on every page and the page limit."""

    def __init__(self, title: str, number: str) -> None:
        self._buffer = io.BytesIO()
        self.canvas = Canvas(self._buffer, pagesize=A4, invariant=1, pageCompression=1)
        self.canvas.setTitle(f"{title} {number}")
        for setter in (self.canvas.setAuthor, self.canvas.setCreator, self.canvas.setSubject):
            setter("")
        self.canvas.setKeywords("")
        self.number = number
        self.page = 1
        self.y = _TOP
        self.on_new_page: Callable[[], None] | None = None
        self._footer()

    def _footer(self) -> None:
        self.draw(_LEFT, _FOOTER_Y, f"{self.number} · Halaman {self.page}", size=7.5)

    def new_page(self) -> None:
        if self.page >= MAX_PAGES:
            raise DocumentTooLong(f"{self.number} needs more than {MAX_PAGES} pages")
        self.canvas.showPage()
        self.page += 1
        self.y = _TOP
        self._footer()
        if self.on_new_page is not None:
            self.on_new_page()

    def need(self, height: float) -> None:
        if self.y - height < _BOTTOM:
            self.new_page()

    def draw(
        self,
        x: float,
        baseline: float,
        text: str,
        *,
        bold: bool = False,
        size: float = _BODY,
        right: bool = False,
    ) -> None:
        self.canvas.setFont(_font(bold), size)
        if right:
            self.canvas.drawRightString(x, baseline, text)
        else:
            self.canvas.drawString(x, baseline, text)

    def line(
        self,
        text: str,
        *,
        x: float = _LEFT,
        bold: bool = False,
        size: float = _BODY,
        leading: float = _LEADING,
    ) -> None:
        self.need(leading)
        self.draw(x, self.y - size, text, bold=bold, size=size)
        self.y -= leading

    def paragraph(
        self,
        text: str,
        *,
        x: float = _LEFT,
        width: float = _WIDTH,
        bold: bool = False,
        size: float = _BODY,
        leading: float = _LEADING,
    ) -> None:
        for piece in wrap(text, width, bold=bold, size=size):
            self.line(piece, x=x, bold=bold, size=size, leading=leading)

    def labelled(self, label: str, value: str, *, bold: bool = False) -> None:
        """``label`` in the left column, ``value`` wrapped in the right one."""
        pieces = wrap(value, _RIGHT - _VALUE_X, bold=bold) or [""]
        for index, piece in enumerate(pieces):
            self.need(_LEADING)
            if index == 0:
                self.draw(_LEFT, self.y - _BODY, label)
            self.draw(_VALUE_X, self.y - _BODY, piece, bold=bold)
            self.y -= _LEADING

    def amount(self, label: str, value: Decimal, *, bold: bool = False) -> None:
        self.need(_LEADING)
        self.draw(_TOTALS_LABEL, self.y - _BODY, label, bold=bold)
        self.draw(_RIGHT, self.y - _BODY, format_rupiah(value), bold=bold, right=True)
        self.y -= _LEADING

    def gap(self, height: float) -> None:
        self.y -= height

    def rule(self, *, thin: bool = False) -> None:
        self.need(8)
        self.canvas.setLineWidth(0.4 if thin else 0.8)
        self.canvas.line(_LEFT, self.y - 3, _RIGHT, self.y - 3)
        self.y -= 8

    def heading(self, text: str) -> None:
        self.gap(6)
        self.need(2 * _LEADING)  # never a heading alone at the foot of a page
        self.line(text, bold=True)

    def finish(self) -> bytes:
        self.canvas.save()
        return self._buffer.getvalue()


def _header(writer: _Writer, title: str, issuer: Issuer, facts: Sequence[str]) -> None:
    """The issuer on the left, the document's title, number and dates on the right (first page only)."""
    left_width = 270.0
    top = writer.y
    y = top
    for piece in wrap(issuer.business_name, left_width, bold=True, size=13):
        writer.draw(_LEFT, y - 13, piece, bold=True, size=13)
        y -= 16
    details = [issuer.address, issuer.phone, issuer.email, f"NPWP {issuer.npwp}" if issuer.npwp else None]
    for detail in details:
        for piece in wrap(detail or "", left_width, size=8.5) if detail else []:
            writer.draw(_LEFT, y - 8.5, piece, size=8.5)
            y -= 11
    right_y = top
    writer.draw(_RIGHT, right_y - 15, title, bold=True, size=15, right=True)
    right_y -= 20
    for fact in facts:
        writer.draw(_RIGHT, right_y - _BODY, fact, right=True)
        right_y -= _LEADING
    writer.y = min(y, right_y) - 4
    writer.rule()


def _recipient(writer: _Writer, client_name: str, contact: str | None) -> None:
    writer.line("Kepada:")
    writer.paragraph(client_name, bold=True)
    if contact:
        writer.paragraph(f"u.p. {contact}")


def _line_table(writer: _Writer, lines: Sequence[DocumentLine]) -> None:
    def head() -> None:
        writer.need(_LEADING + 8)
        baseline = writer.y - _BODY
        writer.draw(_LEFT, baseline, "No", bold=True)
        writer.draw(_COL_ITEM, baseline, "Item", bold=True)
        writer.draw(_COL_QTY_RIGHT, baseline, "Jml", bold=True, right=True)
        writer.draw(_COL_PRICE_RIGHT, baseline, "Harga satuan", bold=True, right=True)
        writer.draw(_RIGHT, baseline, "Jumlah", bold=True, right=True)
        writer.y -= _LEADING
        writer.rule(thin=True)

    head()
    writer.on_new_page = head
    try:
        for number, line in enumerate(lines, start=1):
            names = wrap(line.name, _ITEM_WIDTH)
            notes = (
                []
                if line.revision_allowance is None
                else [f"Jatah revisi per video: {line.revision_allowance}"]
            )
            height = len(names) * _LEADING + len(notes) * _SMALL_LEADING + 3
            writer.need(height)
            baseline = writer.y - _BODY
            writer.draw(_LEFT, baseline, str(number))
            writer.draw(_COL_QTY_RIGHT, baseline, str(line.quantity), right=True)
            writer.draw(_COL_PRICE_RIGHT, baseline, format_rupiah(line.unit_price), right=True)
            writer.draw(_RIGHT, baseline, format_rupiah(line.line_total), right=True)
            for name in names:
                writer.draw(_COL_ITEM, writer.y - _BODY, name)
                writer.y -= _LEADING
            for note in notes:
                writer.draw(_COL_ITEM, writer.y - _SMALL, note, size=_SMALL)
                writer.y -= _SMALL_LEADING
            writer.y -= 3
    finally:
        writer.on_new_page = None
    writer.rule(thin=True)


def _bank(writer: _Writer, bank: BankAccount) -> None:
    writer.heading("Pembayaran ke")
    writer.labelled("Bank", bank.bank_name)
    writer.labelled("No. rekening", bank.account_number)
    writer.labelled("Atas nama", bank.account_holder)


def _section(writer: _Writer, title: str, text: str | None) -> None:
    if text:
        writer.heading(title)
        writer.paragraph(text)


def _render_quote(doc: QuoteDocument) -> bytes:
    writer = _Writer("Penawaran", doc.number)
    _header(
        writer,
        "PENAWARAN HARGA",
        doc.issuer,
        [f"No. {doc.number}", f"Versi {doc.version_number}", f"Tanggal {long_date(doc.issued_on)}"],
    )
    _recipient(writer, doc.client_name, doc.client_contact)
    writer.heading("Pekerjaan")
    writer.paragraph(doc.title)
    writer.gap(4)
    _line_table(writer, doc.lines)
    writer.amount("Subtotal", doc.subtotal)
    if doc.discount_percent:
        writer.amount(f"Diskon ({doc.discount_percent}%)", doc.discount)
    writer.amount("Total", doc.total, bold=True)
    if doc.dp_percent:
        writer.amount(f"DP ({doc.dp_percent}%)", doc.dp_amount)
        writer.amount(f"Pelunasan ({100 - doc.dp_percent}%)", doc.final_amount)
    writer.gap(4)
    writer.labelled("Terbilang", terbilang(doc.total))
    if doc.delivery_due is not None:
        writer.labelled("Tenggat pengiriman", long_date(doc.delivery_due))
    writer.labelled("Berlaku sampai", long_date(doc.valid_until))
    _section(writer, "Lingkup pekerjaan", doc.scope)
    _section(writer, "Pengecualian", doc.exclusions)
    _section(writer, "Catatan", doc.client_note)
    if doc.dp_percent:
        writer.heading("Syarat")
        writer.paragraph(DP_NON_REFUNDABLE)
    _bank(writer, doc.bank)
    return writer.finish()


def _invoice_label(doc: InvoiceDocument) -> str:
    if doc.kind == "DP":
        return f"Uang muka (DP {doc.dp_percent}%)"
    if doc.kind == "FINAL":
        return f"Pelunasan ({100 - doc.dp_percent}%)"
    if doc.kind == "ADDITIONAL":
        return "Pekerjaan tambahan"
    raise ValueError(f"unknown invoice kind {doc.kind!r}")


def _render_invoice(doc: InvoiceDocument) -> bytes:
    label = _invoice_label(doc)
    writer = _Writer("Invoice", doc.number)
    _header(
        writer,
        "INVOICE",
        doc.issuer,
        [f"No. {doc.number}", f"Tanggal {long_date(doc.issued_on)}", f"Jatuh tempo {long_date(doc.due_on)}"],
    )
    _recipient(writer, doc.client_name, None)
    writer.gap(6)
    writer.labelled("Proyek", doc.project_title)
    writer.labelled("Penawaran", f"{doc.quote_number} versi {doc.quote_version}")
    writer.gap(6)
    _line_table(writer, doc.lines)
    writer.amount("Total penawaran", doc.quote_total)
    writer.amount(label, doc.amount_due, bold=True)
    writer.gap(4)
    writer.labelled("Jumlah tagihan", format_rupiah(doc.amount_due), bold=True)
    writer.labelled("Terbilang", terbilang(doc.amount_due))
    writer.labelled("Jatuh tempo", long_date(doc.due_on))
    _bank(writer, doc.bank)
    return writer.finish()


def _render_receipt(doc: ReceiptDocument) -> bytes:
    amount = format_rupiah(doc.cash_amount)
    writer = _Writer("Kwitansi", doc.number)
    _header(writer, "KWITANSI", doc.issuer, [f"No. {doc.number}", f"Tanggal {long_date(doc.received_on)}"])
    writer.gap(6)
    writer.labelled("Telah terima dari", doc.client_name, bold=True)
    writer.labelled("Uang sejumlah", amount, bold=True)
    writer.labelled("Terbilang", terbilang(doc.cash_amount))
    writer.labelled("Untuk pembayaran", f"Invoice {doc.invoice_number} — {doc.project_title}")
    if doc.withholding_amount:
        slip = f" (bukti potong {doc.withholding_reference})" if doc.withholding_reference else ""
        writer.labelled("PPh 23 dipotong klien", format_rupiah(doc.withholding_amount) + slip)
    writer.gap(18)
    signer = wrap(doc.issuer.business_name, 200, bold=True)
    block = 4 * _LEADING + 50 + len(signer) * _LEADING
    writer.need(block)
    top = writer.y
    sign_x = _RIGHT - 200
    writer.draw(sign_x, top - _BODY, long_date(doc.received_on))
    writer.draw(sign_x, top - _BODY - _LEADING, "Penerima,")
    if doc.cash_amount > E_METERAI_ABOVE:
        box_top = top - 2 * _LEADING
        writer.canvas.setLineWidth(0.6)
        writer.canvas.setDash(3, 2)
        writer.canvas.rect(sign_x - 110, box_top - 60, 90, 60)
        writer.canvas.setDash()
        writer.draw(
            sign_x - 65 - _width(E_METERAI_LABEL, size=_SMALL) / 2, box_top - 33, E_METERAI_LABEL, size=_SMALL
        )
    y = top - 2 * _LEADING - 50
    for piece in signer:
        writer.draw(sign_x, y - _BODY, piece, bold=True)
        y -= _LEADING
    writer.y = y
    return writer.finish()


def _render(render: Callable[[], bytes]) -> bytes:
    _register_fonts()
    with _RENDER_LOCK:
        return render()


def render_quote(doc: QuoteDocument) -> bytes:
    return _render(lambda: _render_quote(doc))


def render_invoice(doc: InvoiceDocument) -> bytes:
    return _render(lambda: _render_invoice(doc))


def render_receipt(doc: ReceiptDocument) -> bytes:
    return _render(lambda: _render_receipt(doc))
