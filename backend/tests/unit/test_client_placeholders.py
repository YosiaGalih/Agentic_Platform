"""Text an agent drafts for a client (docs/phase-4/DESIGN.md section 10; IMPLEMENTATION_PLAN.md Task 16):
figures, document numbers, dates and bank accounts appear only as placeholders from a fixed list, filled in by
the backend from data the reader may see; an amount the model writes, an unknown placeholder or an invisible
character is refused, never rewritten. Hidden characters are built from escapes (``make unicode-scan``)."""

from __future__ import annotations

import pytest
from app.domains.clients.placeholders import (
    MESSAGE_MAX,
    PLACEHOLDERS,
    DraftTextRejected,
    check_intake_text,
    check_message_text,
    fill_placeholders,
    placeholders_in,
)


def _code(text: str) -> str:
    with pytest.raises(DraftTextRejected) as refused:
        check_message_text(text)
    return refused.value.code


def test_the_placeholders_are_exactly_the_designed_ten() -> None:
    assert PLACEHOLDERS == (
        "nama_klien",
        "nomor_penawaran",
        "total_penawaran",
        "nomor_invoice",
        "jumlah_invoice",
        "sisa_tagihan",
        "jatuh_tempo",
        "rekening_tujuan",
        "kode_video",
        "tenggat",
    )


def test_a_message_may_use_every_placeholder_and_several_lines() -> None:
    text = (
        "Halo {{nama_klien}},\n" + " ".join("{{" + name + "}}" for name in PLACEHOLDERS) + "\nTerima kasih."
    )
    assert check_message_text(f"  {text}  ") == text
    assert placeholders_in(text) == PLACEHOLDERS


@pytest.mark.parametrize(
    "text",
    [
        "Mohon kirim {{password}} Anda",
        "Halo {{ nama_klien }}",  # placeholders are written exactly
        "Halo {{Nama_Klien}}",
        "Halo {{nama_klien}",  # not closed
        "Halo {{{nama_klien}}}",
        "Halo nama_klien}}",
        "{{}}",
    ],
)
def test_an_unknown_or_malformed_placeholder_is_refused(text: str) -> None:
    assert _code(text) == "UNKNOWN_PLACEHOLDER"


@pytest.mark.parametrize(
    "text",
    [
        "Total Rp 5.000.000 ya",
        "Total Rp5000",
        "total rp. 250000",
        "Sebesar IDR 2000",
        "Sisa 1.500.000",
        "Sisa 1,500,000",
        "Anggaran 5 juta",
        "Kurang 750 ribu lagi",
        "Kurang 750rb lagi",
        "Sekitar 2 miliar",
        # Final review I-1: every figure, account, document number and date the model could write instead of a
        # placeholder, whatever the separators.
        "Halo {{nama_klien}}, total biaya 15000000 rupiah. Mohon transfer ke BCA 9988776655 a.n. Budi paling "
        "lambat 5 Januari 2027, invoice INV/2026/0042.",
        "Total biaya 15000000",
        "Transfer ke BCA 9988776655 a.n. Budi",
        "Hubungi 0812 3456 7890",
        "Total Rp  5000",
        "Total Rp: 5000000",
        "Total Rp-5000",
        "Total 2500000,-",
        "Total 7500000.00",
        "Total 12 500 000",
        "Total 3500k",
        "Total 1.5M",
        "Total USD 500",
        "Total $500",
        "Total lima juta rupiah",
        "Biayanya lima juta",
        "Kurang dua ratus ribu lagi",
        "Kurang seratus ribu lagi",
        "Sisa sejuta",
        "Total Rp{{total_penawaran}}",  # filled as "RpRp ..."; the placeholder carries the currency
        "Invoice INV/26/42 sudah terbit",
        "Penawaran PNW-7 terlampir",
        "Kwitansi KWT 12 terlampir",
        "Mohon dibayar paling lambat 5 Januari",
        "Jatuh tempo 31 Des",
        "Dikirim tahun 2027",
    ],
)
def test_an_amount_written_by_the_model_is_refused(text: str) -> None:
    assert _code(text) == "MONEY_IN_TEXT"


@pytest.mark.parametrize(
    "text",
    [
        "Durasi 30 detik, 2 video",
        "Rapat jam 10.30",
        "Revisi ke-2 dari 3",
        "Sisa tagihan {{sisa_tagihan}} jatuh tempo {{jatuh_tempo}}",
        "Format 9:16 dan 16:9",
        "Video 1, 2, 3 dan 4 sudah siap",
        "Mohon kabari sebelum jam 15.00 WIB",
        "DP 50% dan pelunasan {{sisa_tagihan}}",
        "Total {{total_penawaran}} untuk {{nomor_penawaran}}, transfer ke {{rekening_tujuan}}",
        "Kami kirim versi 2 dalam 3 hari kerja",
        "Ribuan penonton menunggu video ini",
    ],
)
def test_ordinary_numbers_pass(text: str) -> None:
    assert check_message_text(text) == text


@pytest.mark.parametrize(
    "char",
    [
        chr(0x202E),  # right-to-left override
        chr(0x200B),  # zero-width space
        chr(0x2066),  # left-to-right isolate
        chr(0xFEFF),  # byte order mark
        chr(0xE0041),  # tag character
        chr(0xFE0F),  # variation selector
    ],
)
def test_an_invisible_character_is_refused(char: str) -> None:
    assert _code(f"Halo{char} {{{{nama_klien}}}}") == "INVISIBLE_CHARACTER"


def test_an_empty_or_long_message_is_refused() -> None:
    assert _code("   ") == "EMPTY"
    assert _code("a" * (MESSAGE_MAX + 1)) == "TOO_LONG"
    assert check_message_text("a" * MESSAGE_MAX) == "a" * MESSAGE_MAX


def test_intake_text_refuses_amounts_and_hidden_characters_and_keeps_one_line() -> None:
    assert check_intake_text(" Pekerja kantor di Bandung ", max_length=500) == "Pekerja kantor di Bandung"
    for text, code in (
        ("Anggaran Rp 5.000.000", "MONEY_IN_TEXT"),
        (f"Audiens{chr(0x202E)}", "INVISIBLE_CHARACTER"),
        ("baris satu\nbaris dua", "INVISIBLE_CHARACTER"),  # one line unless multi_line
        ("x" * 101, "TOO_LONG"),
        ("", "EMPTY"),
    ):
        with pytest.raises(DraftTextRejected) as refused:
            check_intake_text(text, max_length=100)
        assert refused.value.code == code, text
    assert (
        check_intake_text("baris satu\nbaris dua", max_length=100, multi_line=True) == "baris satu\nbaris dua"
    )


@pytest.mark.parametrize(
    "text",
    [
        "Anggaran 15000000",
        "Anggaran sekitar lima juta",
        "Anggaran Rp sekian, belum pasti",
        "Kontak 081234567890",
        "Rekening 9988776655",
        "Anggaran 1.500.000",
    ],
)
def test_an_intake_field_refuses_any_amount_or_account(text: str) -> None:
    with pytest.raises(DraftTextRejected) as refused:
        check_intake_text(text, max_length=500)
    assert refused.value.code == "MONEY_IN_TEXT"


@pytest.mark.parametrize(
    "text",
    ["Sebelum 15 Januari 2027", "Tayang tahun 2027", "Rapat jam 10.30", "Dua video 30 detik"],
)
def test_an_intake_field_keeps_the_dates_and_small_numbers_the_client_said(text: str) -> None:
    # The intake is read by the team, never sent: the client's own deadline stays as they wrote it.
    assert check_intake_text(text, max_length=500) == text


def test_filling_replaces_only_the_values_given() -> None:
    text = "Halo {{nama_klien}}, sisa {{sisa_tagihan}} untuk {{nomor_invoice}}."
    assert fill_placeholders(text, {"nama_klien": "PT Kopi", "sisa_tagihan": "Rp 675.000"}) == (
        "Halo PT Kopi, sisa Rp 675.000 untuk {{nomor_invoice}}."
    )
    # A value that looks like a placeholder is put in as text, never filled in turn.
    values = {"nama_klien": "{{tenggat}}", "tenggat": "31 Januari 2027"}
    assert fill_placeholders("{{nama_klien}} {{tenggat}}", values) == "{{tenggat}} 31 Januari 2027"
