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


def test_filling_replaces_only_the_values_given() -> None:
    text = "Halo {{nama_klien}}, sisa {{sisa_tagihan}} untuk {{nomor_invoice}}."
    assert fill_placeholders(text, {"nama_klien": "PT Kopi", "sisa_tagihan": "Rp 675.000"}) == (
        "Halo PT Kopi, sisa Rp 675.000 untuk {{nomor_invoice}}."
    )
    # A value that looks like a placeholder is put in as text, never filled in turn.
    values = {"nama_klien": "{{tenggat}}", "tenggat": "31 Januari 2027"}
    assert fill_placeholders("{{nama_klien}} {{tenggat}}", values) == "{{tenggat}} 31 Januari 2027"
