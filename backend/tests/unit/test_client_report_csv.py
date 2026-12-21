"""The client report CSV (docs/phase-4/DESIGN.md section 5.14): every cell quoted, a text cell that a
spreadsheet would read as a formula (after leading spaces) gets a leading ``'``, money is a whole-rupiah
number written as it is."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from app.domains.clients.reports import report_csv


def _cells(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))


def test_every_cell_is_quoted_and_the_file_starts_with_a_bom() -> None:
    content = report_csv(("Klien", "Sisa"), [("Kedai Kopi", Decimal("1500000"))])
    assert content.startswith(b"\xef\xbb\xbf")
    assert content.decode("utf-8-sig") == '"Klien","Sisa"\r\n"Kedai Kopi","1500000"\r\n'


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ('=HYPERLINK("x")', '\'=HYPERLINK("x")'),
        ("+62 812", "'+62 812"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tcmd", "'\tcmd"),
        ("\rcmd", "'\rcmd"),
        ("  =1+1", "'  =1+1"),  # leading spaces do not hide a formula
        ("Kopi = enak", "Kopi = enak"),
        ("PT Maju", "PT Maju"),
        ("", ""),
    ],
)
def test_a_text_cell_that_reads_as_a_formula_is_prefixed(text: str, written: str) -> None:
    assert _cells(report_csv(("Nama",), [(text,)]))[1] == [written]


def test_money_counts_dates_and_blanks_are_written_as_they_are() -> None:
    row = (Decimal("-200000"), Decimal("9800000.00"), 3, date(2026, 11, 5), None)
    assert _cells(report_csv(("a", "b", "c", "d", "e"), [row]))[1] == [
        "-200000",
        "9800000",
        "3",
        "2026-11-05",
        "",
    ]


def test_money_that_is_not_whole_rupiah_is_refused() -> None:
    with pytest.raises(ValueError, match="whole rupiah"):
        report_csv(("a",), [(Decimal("1.50"),)])


def test_an_empty_report_is_its_header() -> None:
    assert _cells(report_csv(("Bulan", "Neto"), [])) == [["Bulan", "Neto"]]
