"""The performance report CSV (docs/phase-3/DESIGN.md sections 5.9 and 7; IMPLEMENTATION_PLAN.md Task 11):
text cells that a spreadsheet would read as a formula get a leading ``'``; amounts stay numbers."""

from __future__ import annotations

import csv
import io

import pytest
from app.domains.stock.reports import ReportRow, report_csv

HEADER = ["Kunci", "Nama", "Mata uang", "Bruto", "Potongan", "Neto", "Unit", "Baris"]


def row(**overrides: object) -> ReportRow:
    values: dict[str, object] = {
        "key": "adobe_stock",
        "label": "Adobe Stock",
        "currency": "USD",
        "gross": "12.3400",
        "withholding": None,
        "net": "-0.7000",
        "units": 3,
        "lines": 2,
    }
    values.update(overrides)
    return ReportRow(**values)  # type: ignore[arg-type]


def parsed(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))


def test_the_csv_starts_with_a_bom_and_quotes_every_cell() -> None:
    content = report_csv([row()])
    assert content.startswith(b"\xef\xbb\xbf")
    assert content.decode("utf-8-sig").splitlines() == [
        ",".join(f'"{cell}"' for cell in HEADER),
        '"adobe_stock","Adobe Stock","USD","12.3400","","-0.7000","3","2"',
    ]


def test_an_empty_report_is_the_header_alone() -> None:
    assert parsed(report_csv([])) == [HEADER]


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_a_text_cell_that_starts_like_a_formula_gets_a_quote_mark(prefix: str) -> None:
    title = f'{prefix}HYPERLINK("http://contoh.invalid","klik")'
    [_, cells] = parsed(report_csv([row(key=f"{prefix}k", label=title)]))
    assert cells[:2] == [f"'{prefix}k", f"'{title}"]


def test_amounts_stay_numbers_and_missing_values_stay_empty() -> None:
    [_, cells] = parsed(report_csv([row(key=None, label="Belum dicocokkan", gross="-1.0000", net=None)]))
    assert cells == ["", "Belum dicocokkan", "USD", "-1.0000", "", "", "3", "2"]


def test_an_amount_that_is_not_a_decimal_is_refused() -> None:
    with pytest.raises(ValueError, match="amount"):
        report_csv([row(gross="=1+1")])
