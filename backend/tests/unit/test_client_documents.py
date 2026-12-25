"""Quote, invoice and receipt PDFs: text only, fonts from the repo, bounded pages, byte-stable output
(docs/phase-4/DESIGN.md sections 5.3, 5.7, 5.12 and 7; plan Task 4 and Review Focus 4)."""

from __future__ import annotations

import hashlib
import io
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from app.domains.clients import documents
from app.domains.clients.documents import (
    DP_NON_REFUNDABLE,
    E_METERAI_LABEL,
    MAX_PAGES,
    BankAccount,
    DocumentLine,
    DocumentTooLong,
    InvoiceDocument,
    Issuer,
    QuoteDocument,
    ReceiptDocument,
    render_invoice,
    render_quote,
    render_receipt,
)
from app.domains.clients.text import (
    ADDRESS_LINES_MAX,
    ADDRESS_MAX,
    BUSINESS_NAME_MAX,
    CLIENT_NOTE_LINES_MAX,
    CLIENT_NOTE_MAX,
    CONTACT_NAME_MAX,
    DISPLAY_NAME_MAX,
    EXCLUSIONS_LINES_MAX,
    EXCLUSIONS_MAX,
    ITEM_NAME_MAX,
    QUOTE_TITLE_MAX,
    SCOPE_LINES_MAX,
    SCOPE_MAX,
)
from pypdf import PdfReader

D = Decimal
FONTS = Path(documents.__file__).resolve().parent / "fonts"
SANDBOX_BOLD = Path(documents.__file__).resolve().parents[2] / "media_sandbox" / "fonts" / "NotoSans-Bold.ttf"
# The widest letter of Noto Sans Regular that the font has (a W with a circumflex), used for worst cases.
WIDE = "\u0174"

ISSUER = Issuer(
    business_name="Kopi Buka Tutup Studio",
    address="Jl. Melati No. 7\nBandung 40115",
    phone="+62 812 0000 0000",
    email="studio@example.test",
    npwp="0123456789012345",
)
BANK = BankAccount(
    bank_name="Bank Contoh Nusantara", account_number="1234567890", account_holder="Studio KBT"
)
LINES = (
    DocumentLine(
        name="Paket video promosi 30 detik",
        quantity=1,
        unit_price=D(1500000),
        line_total=D(1500000),
        revision_allowance=2,
    ),
)


def a_quote(**changes: object) -> QuoteDocument:
    doc = QuoteDocument(
        number="PNW/2026/0001",
        version_number=2,
        issued_on=date(2026, 12, 21),
        valid_until=date(2027, 1, 4),
        delivery_due=date(2027, 1, 15),
        issuer=ISSUER,
        bank=BANK,
        client_name="PT Klien Contoh",
        client_contact="Budi",
        title="Video promosi kafe",
        scope="Satu video 30 detik untuk Instagram.",
        exclusions="Sewa lokasi.",
        client_note="Terima kasih.",
        lines=LINES,
        subtotal=D(1500000),
        discount_percent=10,
        discount=D(150000),
        total=D(1350000),
        dp_percent=50,
        dp_amount=D(675000),
        final_amount=D(675000),
    )
    return replace(doc, **changes)  # type: ignore[arg-type]


def an_invoice(**changes: object) -> InvoiceDocument:
    doc = InvoiceDocument(
        number="INV/2026/0001",
        kind="DP",
        issued_on=date(2026, 12, 21),
        due_on=date(2026, 12, 28),
        issuer=ISSUER,
        bank=BANK,
        client_name="PT Klien Contoh",
        project_title="Video promosi kafe",
        quote_number="PNW/2026/0001",
        quote_version=2,
        lines=LINES,
        quote_total=D(1350000),
        dp_percent=50,
        amount_due=D(675000),
    )
    return replace(doc, **changes)  # type: ignore[arg-type]


def a_receipt(**changes: object) -> ReceiptDocument:
    doc = ReceiptDocument(
        number="KWT/2026/0001",
        received_on=date(2026, 12, 22),
        issuer=ISSUER,
        client_name="PT Klien Contoh",
        cash_amount=D(1350000),
        invoice_number="INV/2026/0001",
        project_title="Video promosi kafe",
    )
    return replace(doc, **changes)  # type: ignore[arg-type]


def text_of(pdf: bytes) -> str:
    """All page text with whitespace collapsed, so wrapped lines read as one sentence."""
    reader = PdfReader(io.BytesIO(pdf))
    return " ".join(" ".join(page.extract_text() or "" for page in reader.pages).split())


def pages_of(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


# Fonts ----------------------------------------------------------------------------------------------------


def test_the_bundled_fonts_are_the_recorded_noto_sans_release() -> None:
    for name, digest in documents.FONT_SHA256.items():
        assert hashlib.sha256((FONTS / name).read_bytes()).hexdigest() == digest
        assert digest in (documents.__doc__ or "")
    assert set(documents.FONT_SHA256) == {"NotoSans-Regular.ttf", "NotoSans-Bold.ttf"}
    # The same release as the render sandbox's font: its Bold is byte for byte the one here.
    assert (FONTS / "NotoSans-Bold.ttf").read_bytes() == SANDBOX_BOLD.read_bytes()
    assert (FONTS / "OFL.txt").read_text().startswith("Copyright 2022 The Noto Project Authors")


def test_a_changed_font_file_is_refused(tmp_path: Path) -> None:
    changed = tmp_path / "NotoSans-Regular.ttf"
    changed.write_bytes((FONTS / "NotoSans-Regular.ttf").read_bytes() + b"\0")
    with pytest.raises(RuntimeError, match="font"):
        documents.verified_font_bytes(changed, documents.FONT_SHA256["NotoSans-Regular.ttf"])


# Quote ----------------------------------------------------------------------------------------------------


def test_the_quote_prints_its_number_total_lines_and_bank_account() -> None:
    text = text_of(render_quote(a_quote()))
    for expected in (
        "PENAWARAN HARGA",
        "PNW/2026/0001",
        "Versi 2",
        "21 Desember 2026",
        "4 Januari 2027",
        "15 Januari 2027",
        "PT Klien Contoh",
        "Video promosi kafe",
        "Paket video promosi 30 detik",
        "Jatah revisi per video: 2",
        "Rp 1.500.000",
        "Diskon (10%)",
        "Rp 150.000",
        "Rp 1.350.000",
        "DP (50%)",
        "Rp 675.000",
        "satu juta tiga ratus lima puluh ribu rupiah",
        "Bank Contoh Nusantara",
        "1234567890",
        "Studio KBT",
        "NPWP 0123456789012345",
        "Satu video 30 detik untuk Instagram.",
        "Sewa lokasi.",
        "Terima kasih.",
    ):
        assert expected in text, expected


@pytest.mark.parametrize(("dp_percent", "printed"), [(50, True), (5, True), (0, False)])
def test_the_dp_sentence_is_printed_only_when_there_is_a_dp(dp_percent: int, printed: bool) -> None:
    dp = D(1350000) * dp_percent / 100
    doc = a_quote(
        dp_percent=dp_percent, dp_amount=dp.quantize(D(1)), final_amount=(D(1350000) - dp).quantize(D(1))
    )
    assert (DP_NON_REFUNDABLE in text_of(render_quote(doc))) is printed
    assert DP_NON_REFUNDABLE == "DP tidak dapat dikembalikan setelah produksi dimulai."


def test_no_discount_line_without_a_discount() -> None:
    doc = a_quote(
        discount_percent=0, discount=D(0), total=D(1500000), dp_amount=D(750000), final_amount=D(750000)
    )
    text = text_of(render_quote(doc))
    assert "Diskon" not in text
    assert "satu juta lima ratus ribu rupiah" in text


def test_markup_in_client_text_is_printed_literally_and_never_becomes_a_link() -> None:
    markup = '<a href="https://evil.example/x">klik</a> <b>tebal</b> &amp; <font color="red">'
    doc = a_quote(client_name=markup, scope=markup, title="<script>alert(1)</script>")
    pdf = render_quote(doc)
    text = text_of(pdf)
    assert markup in text
    assert "<script>alert(1)</script>" in text
    for forbidden in (
        b"/Annots",
        b"/URI",
        b"/JavaScript",
        b"/JS",
        b"/Launch",
        b"/EmbeddedFile",
        b"/OpenAction",
    ):
        assert forbidden not in pdf, forbidden


def test_review_focus_4_unknown_scripts_and_unbroken_text_still_make_a_bounded_pdf() -> None:
    # 株式会社 and an emoji are not in Noto Sans: their glyphs print empty, without an exception.
    doc = a_quote(client_name="株式会社 Contoh 🎬", scope=WIDE * SCOPE_MAX)
    pdf = render_quote(doc)
    assert pages_of(pdf) <= MAX_PAGES
    text = text_of(pdf)
    # The 4000 characters without a space are wrapped character by character, none dropped.
    assert text.count(WIDE) == SCOPE_MAX
    assert "Contoh" in text


def wide_runs(pdf: bytes) -> list[tuple[float, float]]:
    """(left, right) in points of every drawn run of ``WIDE`` characters, on any page."""
    runs: list[tuple[float, float]] = []

    def visit(text: str, cm: list[float], tm: list[float], font: object, size: float) -> None:
        if text.strip() and set(text.strip()) == {WIDE}:
            x = tm[4] * cm[0] + cm[4]
            runs.append((x, x + len(text.strip()) * WIDE_POINTS))

    for page in PdfReader(io.BytesIO(pdf)).pages:
        page.extract_text(visitor_text=visit)
    return runs


WIDE_POINTS = 8.37  # width of WIDE in Noto Sans Regular at 9 pt


def test_unbroken_text_is_wrapped_inside_the_page() -> None:
    runs = wide_runs(render_quote(a_quote(scope=WIDE * SCOPE_MAX)))
    assert len(runs) > SCOPE_MAX * WIDE_POINTS / 500  # many lines, not one run off the page
    page_width = 595.27
    assert all(left >= 50 - 0.5 and right <= page_width - 50 + 0.5 for left, right in runs)


def test_wrap_keeps_every_character_and_line_break() -> None:
    lines = documents.wrap(f"{WIDE * 300} kata biasa\n\nbaris baru", 200)
    wide = [line for line in lines if WIDE in line]
    assert len(wide) > 1
    assert "".join(wide) == WIDE * 300
    assert lines[-2:] == ["", "baris baru"]
    assert all(documents.wrap(line, 200) == [line] for line in lines if line)


def test_the_longest_quote_the_text_bounds_allow_fits_within_the_page_limit() -> None:
    def block(total: int, lines: int) -> str:
        per_line = total // lines - 1
        return "\n".join(WIDE * per_line for _ in range(lines))

    issuer = Issuer(
        business_name=WIDE * BUSINESS_NAME_MAX,
        address=block(ADDRESS_MAX, ADDRESS_LINES_MAX),
        phone="+62 812 0000 0000",
        email="a" * 60 + "@example.test",
        npwp="0123456789012345",
    )
    lines = tuple(
        DocumentLine(
            name=WIDE * ITEM_NAME_MAX,
            quantity=100,
            unit_price=D(100_000_000),
            line_total=D(10_000_000_000),
            revision_allowance=10,
        )
        for _ in range(50)
    )
    doc = a_quote(
        issuer=issuer,
        client_name=WIDE * DISPLAY_NAME_MAX,
        client_contact=WIDE * CONTACT_NAME_MAX,
        title=WIDE * QUOTE_TITLE_MAX,
        scope=block(SCOPE_MAX, SCOPE_LINES_MAX),
        exclusions=block(EXCLUSIONS_MAX, EXCLUSIONS_LINES_MAX),
        client_note=block(CLIENT_NOTE_MAX, CLIENT_NOTE_LINES_MAX),
        lines=lines,
        subtotal=D(10_000_000_000),
        discount=D(0),
        discount_percent=0,
        total=D(10_000_000_000),
        dp_amount=D(5_000_000_000),
        final_amount=D(5_000_000_000),
    )
    assert pages_of(render_quote(doc)) <= MAX_PAGES
    invoice = an_invoice(
        client_name=WIDE * DISPLAY_NAME_MAX,
        project_title=WIDE * QUOTE_TITLE_MAX,
        issuer=issuer,
        lines=lines,
        quote_total=D(10_000_000_000),
        amount_due=D(5_000_000_000),
    )
    assert pages_of(render_invoice(invoice)) <= MAX_PAGES


def test_a_document_past_the_page_limit_is_refused() -> None:
    with pytest.raises(DocumentTooLong):
        render_quote(a_quote(scope="baris\n" * 1000))


def test_the_same_quote_renders_to_the_same_bytes() -> None:
    assert render_quote(a_quote()) == render_quote(a_quote())
    assert render_invoice(an_invoice()) == render_invoice(an_invoice())
    assert render_receipt(a_receipt()) == render_receipt(a_receipt())
    assert render_quote(a_quote()) != render_quote(a_quote(total=D(1350001)))


def test_the_metadata_holds_only_the_document_title_and_number() -> None:
    for pdf, title in (
        (render_quote(a_quote()), "Penawaran PNW/2026/0001"),
        (render_invoice(an_invoice()), "Invoice INV/2026/0001"),
        (render_receipt(a_receipt()), "Kwitansi KWT/2026/0001"),
    ):
        info = PdfReader(io.BytesIO(pdf)).metadata
        assert info is not None
        assert info.get("/Title") == title
        for field in ("/Author", "/Creator", "/Subject", "/Keywords"):
            assert info.get(field, "") == "", field


def test_every_page_carries_the_document_number_and_its_page() -> None:
    pdf = render_quote(a_quote(scope="baris\n" * 150))
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) >= 2
    for number, page in enumerate(reader.pages, start=1):
        assert f"PNW/2026/0001 · Halaman {number}" in (page.extract_text() or "")


# Invoice --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "label"),
    [("DP", "Uang muka (DP 50%)"), ("FINAL", "Pelunasan (50%)"), ("ADDITIONAL", "Pekerjaan tambahan")],
)
def test_the_invoice_prints_what_is_due_by_when_and_where_to_pay(kind: str, label: str) -> None:
    text = text_of(render_invoice(an_invoice(kind=kind)))
    for expected in (
        "INVOICE",
        "INV/2026/0001",
        "21 Desember 2026",
        "28 Desember 2026",
        "PT Klien Contoh",
        "Video promosi kafe",
        "PNW/2026/0001 versi 2",
        "Rp 1.350.000",
        label,
        "Rp 675.000",
        "enam ratus tujuh puluh lima ribu rupiah",
        "Bank Contoh Nusantara",
        "1234567890",
    ):
        assert expected in text, expected


def test_an_invoice_of_an_unknown_kind_is_a_bug() -> None:
    with pytest.raises(ValueError, match="kind"):
        render_invoice(an_invoice(kind="REFUND"))


# Receipt --------------------------------------------------------------------------------------------------


def test_the_receipt_prints_the_amount_in_figures_and_words() -> None:
    text = text_of(render_receipt(a_receipt()))
    for expected in (
        "KWITANSI",
        "KWT/2026/0001",
        "Telah terima dari",
        "PT Klien Contoh",
        "Rp 1.350.000",
        "satu juta tiga ratus lima puluh ribu rupiah",
        "INV/2026/0001",
        "Video promosi kafe",
        "22 Desember 2026",
        "Kopi Buka Tutup Studio",
    ):
        assert expected in text, expected
    assert "PPh 23" not in text


def test_the_receipt_names_the_withholding_and_its_slip() -> None:
    text = text_of(render_receipt(a_receipt(withholding_amount=D(27000), withholding_reference="BP-0042")))
    assert "PPh 23 dipotong klien" in text
    assert "Rp 27.000" in text
    assert "BP-0042" in text


@pytest.mark.parametrize(("cash", "stamped"), [(D(5_000_001), True), (D(5_000_000), False), (D(1), False)])
def test_the_e_meterai_box_is_printed_only_above_five_million(cash: Decimal, stamped: bool) -> None:
    assert (E_METERAI_LABEL in text_of(render_receipt(a_receipt(cash_amount=cash)))) is stamped
    assert E_METERAI_LABEL == "e-meterai"


def test_a_fractional_amount_is_a_bug_not_a_document() -> None:
    with pytest.raises(ValueError, match="whole rupiah"):
        render_receipt(a_receipt(cash_amount=D("1000.50")))
