"""The day in words (docs/phase-6/DESIGN.md sections 5.3 and 19): fixed sentences filled from the daily
report, so the same report always reads the same and every figure in them is one of the report's."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from app.domains.kopi.costing import change_percent
from app.domains.kopi.daily_text import daily_text
from app.domains.kopi.reports import (
    FINAL,
    PROVISIONAL,
    CurrentStock,
    DailyReport,
    Figures,
    MethodTotal,
    StockLevel,
    Summary,
)

D = Decimal
ZERO = D(0)


def level(name: str, on_hand: str = "2", min_stock: str = "5") -> StockLevel:
    return StockLevel(name.upper().replace(" ", "_"), name, "PCS", D(on_hand), D(min_stock))


def stock(*low: str, negative: tuple[str, ...] = ()) -> CurrentStock:
    return CurrentStock(
        as_of=datetime(2026, 12, 24, 15, tzinfo=UTC),
        low_stock=tuple(level(name) for name in low),
        negative_stock=tuple(level(name, "-1") for name in negative),
    )


def methods(
    cash: str | None = "0", qris: str | None = "0", transfer: str | None = "0"
) -> tuple[MethodTotal, ...]:
    return tuple(
        MethodTotal(
            method,
            D(500_000),
            None if gap is None else D(500_000) + D(gap),
            None if gap is None else D(gap),
            None,
        )
        for method, gap in (("TUNAI", cash), ("QRIS", qris), ("TRANSFER", transfer), ("MARKETPLACE", None))
    )


def summary(net: str, orders: int) -> Summary:
    return Summary(orders, Figures(D(net), ZERO, ZERO, D(net), ZERO, ZERO))


REPORT = DailyReport(
    business_unit_id=uuid.UUID(int=1),
    business_date=date(2026, 12, 24),
    status=FINAL,
    summary=summary("2140000", 87),
    by_product=(),
    by_channel=(),
    payments_by_method=methods(cash="-15000"),
    cash_movements=(),
    unpaid_orders=(),
    refunds_completed=(),
    waste=(),
    adjustments=(),
    current_stock=stock("Susu segar"),
    average_net=D("1910714"),
)


def test_a_good_day() -> None:
    assert daily_text(REPORT) == (
        "Penjualan bersih Rp 2.140.000 dari 87 pesanan, 12% di atas rata-rata 7 hari. "
        "Kas kurang Rp 15.000. Susu segar di bawah minimum."
    )


@pytest.mark.parametrize(
    ("average", "ending"),
    [
        ("2675000", ", 20% di bawah rata-rata 7 hari."),
        ("2140000", ", sama dengan rata-rata 7 hari."),
        ("2145000", ", sama dengan rata-rata 7 hari."),  # 0.2 % below rounds to nothing
        (None, "."),
        ("0", "."),
    ],
)
def test_the_day_against_the_seven_before_it(average: str | None, ending: str) -> None:
    quiet = replace(
        REPORT,
        payments_by_method=methods(),
        current_stock=stock(),
        average_net=None if average is None else D(average),
    )
    assert daily_text(quiet) == f"Penjualan bersih Rp 2.140.000 dari 87 pesanan{ending}"


def test_an_open_day_starts_with_provisional_and_is_not_compared() -> None:
    """Half a day against seven whole ones would always read as a bad day."""
    open_day = replace(REPORT, status=PROVISIONAL, payments_by_method=methods(None, None, None))
    assert daily_text(open_day) == (
        "Sementara, hari belum ditutup. Penjualan bersih Rp 2.140.000 dari 87 pesanan. "
        "Susu segar di bawah minimum."
    )


def test_a_day_without_orders() -> None:
    empty = replace(
        REPORT, summary=summary("0", 0), payments_by_method=methods(), current_stock=stock(), average_net=D(9)
    )
    assert daily_text(empty) == "Tidak ada pesanan."


def test_every_counted_method_that_does_not_match_is_named() -> None:
    odd = replace(
        REPORT,
        payments_by_method=methods("5000", "-20000", "1250000"),
        current_stock=stock(),
        average_net=None,
    )
    assert daily_text(odd) == (
        "Penjualan bersih Rp 2.140.000 dari 87 pesanan. Kas lebih Rp 5.000. QRIS kurang Rp 20.000. "
        "Transfer lebih Rp 1.250.000."
    )


@pytest.mark.parametrize(
    ("low", "sentence"),
    [
        (("Susu segar", "Gula aren"), "Susu segar dan Gula aren di bawah minimum."),
        (("Susu segar", "Gula aren", "Cup"), "Susu segar, Gula aren, dan Cup di bawah minimum."),
        (("Susu", "Gula", "Cup", "Es", "Sedotan"), "Susu, Gula, Cup, dan 2 lainnya di bawah minimum."),
    ],
)
def test_three_low_items_are_named_and_the_rest_counted(low: tuple[str, ...], sentence: str) -> None:
    assert daily_text(replace(REPORT, current_stock=stock(*low))).endswith(
        f"Kas kurang Rp 15.000. {sentence}"
    )


def test_stock_below_zero_is_its_own_sentence() -> None:
    short = replace(REPORT, current_stock=stock("Cup", negative=("Susu oat",)))
    assert daily_text(short).endswith(
        "Stok Susu oat di bawah nol, catatannya perlu dicek. Cup di bawah minimum."
    )


def test_a_past_day_says_that_the_stock_is_todays() -> None:
    """The report knows the stock now, not that evening's."""
    past = replace(REPORT, is_today=False, current_stock=stock("Susu segar", negative=("Cup",)))
    assert daily_text(past).endswith(
        "Stok saat ini: Cup di bawah nol, catatannya perlu dicek; Susu segar di bawah minimum."
    )


@pytest.mark.parametrize(
    ("current", "previous", "percent"),
    [
        ("108", "100", 8),
        ("92", "100", -8),
        ("100.5", "100", 1),  # half away from zero, both ways
        ("99.5", "100", -1),
        ("100.49", "100", 0),
        ("0", "100", -100),
        ("350", "100", 250),
    ],
)
def test_change_in_whole_percent(current: str, previous: str, percent: int) -> None:
    assert change_percent(D(current), D(previous)) == percent


@pytest.mark.parametrize("previous", ["0", "-5"])
def test_no_percentage_against_nothing(previous: str) -> None:
    assert change_percent(D(100), D(previous)) is None
