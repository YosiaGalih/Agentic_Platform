"""The values a daily summary draft is filled with (docs/phase-5/DESIGN.md section 10, IMPLEMENTATION_PLAN.md
Task 15): each placeholder from one figure or list of the daily report, in whole rupiah, never from the
model."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from app.domains.kopi.drafts import summary_values
from app.domains.kopi.reports import (
    ChannelSales,
    CurrentStock,
    DailyReport,
    Figures,
    MethodTotal,
    ProductSales,
    StockLevel,
    StockUse,
    Summary,
)

ZERO = Figures(*(Decimal(0),) * 6)


def _figures(net: str, fee: str = "0", hpp: str = "0") -> Figures:
    return Figures(
        gross=Decimal(net),
        promo=Decimal(0),
        discount=Decimal(0),
        net=Decimal(net),
        platform_fee=Decimal(fee),
        hpp=Decimal(hpp),
    )


def _level(code: str, on_hand: str = "1") -> StockLevel:
    return StockLevel(
        item_code=code,
        item_name=code.title(),
        base_unit="PCS",
        on_hand=Decimal(on_hand),
        min_stock=Decimal(5),
    )


def _report(**overrides: Any) -> DailyReport:
    values: dict[str, Any] = {
        "business_unit_id": uuid.uuid4(),
        "business_date": date(2026, 12, 23),
        "status": "provisional",
        "summary": Summary(order_count=0, figures=ZERO),
        "by_product": (),
        "by_channel": (),
        "payments_by_method": (
            MethodTotal(
                method="TUNAI", expected=Decimal(0), counted=None, difference=None, verified_by_payout=None
            ),
        ),
        "cash_movements": (),
        "unpaid_orders": (),
        "refunds_completed": (),
        "waste": (),
        "adjustments": (),
        "current_stock": CurrentStock(
            as_of=datetime(2026, 12, 23, tzinfo=UTC), low_stock=(), negative_stock=()
        ),
    }
    return DailyReport(**(values | overrides))


def test_a_day_without_sales_is_named_in_words_and_zero_rupiah() -> None:
    assert summary_values(_report()) == {
        "jumlah_pesanan": "0",
        "penjualan_bersih": "Rp 0",
        "potongan_platform": "Rp 0",
        "hpp": "Rp 0",
        "laba_kotor": "Rp 0",
        "produk_terlaris": "tidak ada",
        "kanal_terbesar": "tidak ada",
        "selisih_kas": "belum ditutup",
        "stok_menipis": "tidak ada",
        "waste": "Rp 0",
    }


def test_hpp_and_profit_are_rounded_half_up_to_the_rupiah_and_a_loss_is_signed() -> None:
    report = _report(summary=Summary(order_count=3, figures=_figures("10000", fee="2000", hpp="8500.5000")))
    values = summary_values(report)
    assert (values["jumlah_pesanan"], values["penjualan_bersih"], values["potongan_platform"]) == (
        "3",
        "Rp 10.000",
        "Rp 2.000",
    )
    assert values["hpp"] == "Rp 8.501"  # 8500.5 rounds up
    assert values["laba_kotor"] == "-Rp 501"  # 10000 - 2000 - 8500.5 = -500.5


def test_the_best_seller_and_the_biggest_channel_break_ties_by_name() -> None:
    report = _report(
        by_product=(
            ProductSales("KOPI_SUSU", "Kopi Susu", 4, _figures("100000")),
            ProductSales("AMERICANO", "Americano", 4, _figures("80000")),
            ProductSales("LATTE", "Latte", 2, _figures("60000")),
        ),
        by_channel=(
            ChannelSales("PESAN_ANTAR", "Pesan Antar", 2, _figures("90000")),
            ChannelSales("LANGSUNG", "Langsung", 5, _figures("90000")),
        ),
    )
    values = summary_values(report)
    assert values["produk_terlaris"] == "Americano (4)"
    assert values["kanal_terbesar"] == "Langsung"


def test_the_cash_difference_says_short_or_over() -> None:
    def cash(difference: str | None) -> str:
        method = MethodTotal(
            method="TUNAI",
            expected=Decimal(50000),
            counted=None if difference is None else Decimal(50000) + Decimal(difference),
            difference=None if difference is None else Decimal(difference),
            verified_by_payout=None,
        )
        return summary_values(_report(payments_by_method=(method,)))["selisih_kas"]

    assert cash(None) == "belum ditutup"
    assert cash("0") == "Rp 0"
    assert cash("-2500") == "kurang Rp 2.500"
    assert cash("1000") == "lebih Rp 1.000"


def test_low_and_negative_stock_are_named_once_by_code_at_most_five() -> None:
    low = tuple(_level(code) for code in ("SUSU_OAT", "GELAS_12OZ", "KOPI", "SIRUP_AREN", "TUTUP"))
    negative = (_level("GELAS_16OZ", "-1"), _level("SEDOTAN", "-3"), _level("KOPI", "-2"))
    stock = CurrentStock(as_of=datetime(2026, 12, 23, tzinfo=UTC), low_stock=low, negative_stock=negative)
    assert summary_values(_report(current_stock=stock))["stok_menipis"] == (
        "Gelas_12Oz, Gelas_16Oz, Kopi, Sedotan, Sirup_Aren, dan 2 lainnya"
    )
    one = CurrentStock(
        as_of=datetime(2026, 12, 23, tzinfo=UTC), low_stock=(_level("KOPI"),), negative_stock=()
    )
    assert summary_values(_report(current_stock=one))["stok_menipis"] == "Kopi"
    # A cut list: the reader is told there is more, without a count the report cannot give.
    cut = summary_values(_report(current_stock=stock, truncated=("current_stock",)))
    assert cut["stok_menipis"].endswith(", dan lainnya")


def test_waste_is_summed_and_left_unfilled_when_its_list_was_cut() -> None:
    def use(value: str) -> StockUse:
        return StockUse(
            source="EXPIRED",
            item_code="SUSU_OAT",
            item_name="Susu Oat",
            base_unit="ML",
            quantity=Decimal(100),
            value=Decimal(value),
        )

    assert summary_values(_report(waste=(use("3200.4000"), use("1000.1000"))))["waste"] == "Rp 4.201"
    assert "waste" not in summary_values(_report(waste=(use("1"),), truncated=("waste",)))
