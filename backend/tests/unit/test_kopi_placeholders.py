"""The daily summary an agent drafts for KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 10,
IMPLEMENTATION_PLAN.md Task 15): figures appear only as one of ten placeholders, filled in by the backend from
the daily report with the reader's permissions; any digit, amount, unknown placeholder or invisible character
the model writes is refused, never rewritten. Hidden characters and non-Latin digits are built from escapes
(``make unicode-scan``)."""

from __future__ import annotations

import pytest
from app.domains.clients.placeholders import MONEY_PATTERN, DraftTextRejected
from app.domains.kopi.placeholders import (
    PLACEHOLDERS,
    SUMMARY_MAX,
    SUMMARY_MAX_LINES,
    check_summary_text,
    fill_summary,
)


def _code(text: str) -> str:
    with pytest.raises(DraftTextRejected) as refused:
        check_summary_text(text)
    return refused.value.code


def test_the_placeholders_are_exactly_the_designed_ten() -> None:
    assert PLACEHOLDERS == (
        "jumlah_pesanan",
        "penjualan_bersih",
        "potongan_platform",
        "hpp",
        "laba_kotor",
        "produk_terlaris",
        "kanal_terbesar",
        "selisih_kas",
        "stok_menipis",
        "waste",
    )


def test_a_summary_with_placeholders_on_several_lines_is_kept_as_written() -> None:
    text = (
        "Hari ini ada {{jumlah_pesanan}} pesanan, penjualan bersih {{penjualan_bersih}}.\n"
        "Produk terlaris {{produk_terlaris}} lewat {{kanal_terbesar}}; selisih kas {{selisih_kas}}.\n"
        "Stok menipis: {{stok_menipis}}. Waste {{waste}}, HPP {{hpp}}, laba kotor {{laba_kotor}}."
    )
    assert check_summary_text(f"  {text}\n") == text


@pytest.mark.parametrize(
    "text",
    [
        "Penjualan naik 20% dari kemarin.",
        "Penjualan bersih Rp 1.500.000 hari ini.",
        "Pesanan ke-3 terlambat.",
        "Laba kotor sekitar lima juta.",
        "Penjualan mencapai 750rb.",
        "Kasir mencatat 2 refund.",
    ],
)
def test_any_figure_outside_a_placeholder_is_refused(text: str) -> None:
    assert _code(text) == "MONEY_IN_TEXT"


def test_digits_of_any_script_are_refused() -> None:
    arabic_indic = "\u0661\u0665\u0660\u0660"  # 1500 in Arabic-Indic digits
    devanagari = "\u0967\u0968"
    assert _code(f"Penjualan {arabic_indic} hari ini.") == "MONEY_IN_TEXT"
    assert _code(f"Pesanan {devanagari} masuk.") == "MONEY_IN_TEXT"


@pytest.mark.parametrize(
    "text",
    [
        "Omzet \u2460\u2461 juta hari ini.",  # circled digits (No)
        "Laba \u00bd dari kemarin.",  # vulgar fraction (No)
        "Terjual \u2167 gelas.",  # roman numeral eight (Nl)
        "\u3285 pesanan masuk.",  # circled ideograph six (No)
        "Terjual \u4e09\u5341 gelas.",  # CJK numerals (Lo with a numeric value)
    ],
)
def test_numerals_that_are_not_decimal_digits_are_refused(text: str) -> None:
    """Review I-1: ``\\d`` matches decimal digits only; any character with a numeric value is a figure."""
    assert _code(text) == "MONEY_IN_TEXT"


@pytest.mark.parametrize(
    "text",
    [
        "Penjualan naik dua puluh persen.",
        "Terjual seratus pesanan.",
        "Pesanan kanal antar ada sepuluh.",
        "Separuh pesanan lewat kanal antar.",
        "Margin turun beberapa persen.",
        "Tiga produk habis sebelum siang.",
        "Duabelas gelas terjual lewat kanal antar.",  # written as one word
        "Penjualan naik sekian % dari kemarin.",
    ],
)
def test_number_words_and_percentages_are_refused(text: str) -> None:
    """Review I-1: a count or a percentage written in words is a figure the report does not vouch for."""
    assert _code(text) == "MONEY_IN_TEXT"


def test_salah_satu_ordinals_and_words_that_contain_number_words_are_kept() -> None:
    text = (
        "Salah satu kanal, {{kanal_terbesar}}, memimpin; kedua kanal lain sepi.\n"
        "Pertama kali stok {{stok_menipis}} menipis; pelanggan setia datang lagi."
    )
    assert check_summary_text(text) == text


def test_a_currency_word_without_digits_is_refused() -> None:
    assert _code("Penjualan bersih beberapa rupiah lebih tinggi.") == "MONEY_IN_TEXT"


@pytest.mark.parametrize(
    "text",
    [
        "Kata sandi {{password}}.",
        "Penjualan {{Penjualan_Bersih}}.",
        "Penjualan {{ penjualan_bersih }}.",
        "Penjualan {{penjualan_bersih}.",
        "Penjualan {{{penjualan_bersih}}}.",
        "Total {{total_penawaran}}.",
    ],
)
def test_a_placeholder_outside_the_list_or_malformed_is_refused(text: str) -> None:
    assert _code(text) == "UNKNOWN_PLACEHOLDER"


@pytest.mark.parametrize("hidden", ["\u202e", "\u200b", "\u2066", "\ufeff", "\u0007"])
def test_invisible_and_bidi_characters_are_refused(hidden: str) -> None:
    assert _code(f"Hari yang ramai{hidden}.") == "INVISIBLE_CHARACTER"


def test_empty_long_and_too_many_lines_are_refused() -> None:
    assert _code("   \n  ") == "EMPTY"
    assert _code("a" * (SUMMARY_MAX + 1)) == "TOO_LONG"
    check_summary_text("a" * SUMMARY_MAX)
    many = "\n".join(["Hari ramai."] * (SUMMARY_MAX_LINES + 1))
    assert _code(many) == "TOO_LONG"
    check_summary_text("\n".join(["Hari ramai."] * SUMMARY_MAX_LINES))


def test_money_pattern_is_public_for_the_kopi_filter() -> None:
    assert MONEY_PATTERN.search("Rp 5")
    assert MONEY_PATTERN.search("lima juta")
    assert not MONEY_PATTERN.search("hari yang ramai")


def test_fill_puts_values_in_as_text_once() -> None:
    text = "Penjualan {{penjualan_bersih}}, terlaris {{produk_terlaris}}."
    filled = fill_summary(text, {"penjualan_bersih": "Rp 192.000", "produk_terlaris": "{{hpp}} (3)"})
    assert filled == "Penjualan Rp 192.000, terlaris {{hpp}} (3)."
