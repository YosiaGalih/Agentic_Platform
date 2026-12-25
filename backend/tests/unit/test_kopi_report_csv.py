"""The Kopi period report CSV (docs/phase-5/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 13): every
cell quoted, a text cell a spreadsheet would read as a formula gets a leading ``'``, a number the backend
computed is written as it is (a loss stays ``-5000``), HPP is rounded to whole rupiah, the caveat is last."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from app.domains.kopi.report_csv import CAVEAT, HEADER, PeriodCsvRow, period_csv
from app.domains.kopi.reports import gross_profit


def _row(**changes: object) -> PeriodCsvRow:
    values: dict[str, object] = {
        "business_date": date(2026, 12, 22),
        "product_code": "KOPI_SUSU",
        "product_name": "Kopi Susu Gula Aren",
        "channel_name": "Langsung",
        "quantity": 4,
        "gross": Decimal("116000"),
        "promo": Decimal("15000"),
        "discount": Decimal("6600"),
        "net": Decimal("94400"),
        "platform_fee": Decimal("7000"),
        "hpp": Decimal("44800.0000"),
        "gross_profit": Decimal("42600"),
    }
    values.update(changes)
    return PeriodCsvRow(**values)  # type: ignore[arg-type]


def _cells(content: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.removeprefix("\ufeff"), newline="")))


def test_the_header_rows_and_caveat_are_quoted() -> None:
    content = period_csv([_row()])
    assert content.startswith("\ufeff")
    assert HEADER == (
        "tanggal",
        "kode_produk",
        "nama_produk",
        "kanal",
        "jumlah",
        "penjualan_kotor",
        "promo",
        "diskon",
        "penjualan_bersih",
        "potongan_platform",
        "hpp",
        "laba_kotor",
    )
    lines = content.removeprefix("\ufeff").split("\r\n")
    assert lines[0] == ",".join(f'"{name}"' for name in HEADER)
    assert lines[1] == (
        '"2026-12-22","KOPI_SUSU","Kopi Susu Gula Aren","Langsung","4","116000","15000","6600","94400",'
        '"7000","44800","42600"'
    )
    assert lines[2] == f'"Catatan","{CAVEAT}"'
    assert lines[3] == ""
    assert CAVEAT == (
        "Laba kotor = penjualan bersih \u2212 potongan platform \u2212 HPP; "
        "belum dikurangi biaya operasional dan overhead."
    )


def test_a_formula_name_is_written_as_text_and_a_loss_stays_a_number() -> None:
    content = period_csv(
        [_row(product_name='=HYPERLINK("x")', channel_name="+Promo", gross_profit=Decimal("-5000"))]
    )
    assert '"\'=HYPERLINK(""x"")"' in content
    row = _cells(content)[1]
    assert (row[2], row[3], row[11]) == ('\'=HYPERLINK("x")', "'+Promo", "-5000")


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("-Diskon", "'-Diskon"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("  =1+1", "'  =1+1"),
        ("Kopi = enak", "Kopi = enak"),
    ],
)
def test_every_text_cell_is_guarded(text: str, written: str) -> None:
    row = _cells(period_csv([_row(product_name=text)]))[1]
    assert row[2] == written


def test_hpp_is_whole_rupiah_in_the_file() -> None:
    row = _cells(period_csv([_row(hpp=Decimal("17200.5000"), gross_profit=Decimal("10800"))]))[1]
    assert row[10] == "17201"


def test_no_rows_still_has_the_header_and_the_caveat() -> None:
    assert [row[0] for row in _cells(period_csv([]))] == ["tanggal", "Catatan"]


@pytest.mark.parametrize(
    ("net", "fee", "hpp", "profit"),
    [
        ("170900", "7000", "74800.0000", "89100"),
        ("10000", "0", "15000.0000", "-5000"),
        ("35000", "7000", "17200.4999", "10800"),
        ("35000", "7000", "17199.5000", "10801"),
        ("0", "0", "0", "0"),
    ],
)
def test_gross_profit_is_net_less_fee_less_hpp_to_the_rupiah(
    net: str, fee: str, hpp: str, profit: str
) -> None:
    assert gross_profit(Decimal(net), Decimal(fee), Decimal(hpp)) == Decimal(profit)
