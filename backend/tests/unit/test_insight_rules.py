"""The recommendation rules as pure functions (docs/phase-6/DESIGN.md section 5.3): exactly at its
threshold a rule fires, one step beyond it does not, and no facts give no recommendation."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from app.core.errors import ValidationFailed
from app.domains.insights.catalog import RULES, Level, RuleSetting, checked_threshold, default_setting
from app.domains.insights.rules import (
    BestSellerFact,
    BillFact,
    CalendarFact,
    CashCloseFact,
    ChannelMarginFact,
    FinanceMonthFact,
    InvoiceFact,
    MilestoneFact,
    MissedPostFact,
    OpenDayFact,
    PendingPaymentFact,
    PrivacyRequestFact,
    QuoteFact,
    ReadyItemFact,
    Recommendation,
    RejectedFact,
    ReviewFact,
    SlipFact,
    StockLevelFact,
    UnpaidPayoutFact,
    UnsentFact,
    WaitingCostFact,
    client_invoice_overdue,
    client_milestone_overdue,
    client_payment_unverified,
    client_quote_expiring,
    client_slip_missing,
    finance_bill_due,
    finance_cost_waiting,
    finance_loss,
    finance_no_costs,
    kopi_cash_short,
    kopi_day_not_closed,
    kopi_payout_late,
    kopi_stock_low,
    kopi_stock_negative,
    kopi_thin_margin,
    marketing_post_missed,
    marketing_week_empty,
    most_urgent,
    privacy_request_due,
    ranked,
    short_date,
    stock_best_seller,
    stock_ready_not_submitted,
    stock_rejected_open,
    stock_review_stale,
)

D = Decimal
UNIT = uuid.UUID(int=1)
ONE = uuid.UUID(int=11)
TWO = uuid.UUID(int=12)
TODAY = date(2026, 12, 25)

LINKS = re.compile(
    r"/kopi/(items|products)/[0-9a-f-]{36}|/kopi/day-close\?date=\d{4}-\d{2}-\d{2}|/kopi/(cash|payouts)"
    r"|/marketing\?(view=MISSED&)?unit=[0-9a-f-]{36}|/marketing/posts/[0-9a-f-]{36}"
    r"|/clients/(projects|quotes)/[0-9a-f-]{36}|/clients/payments|/stock/items/[0-9a-f-]{36}"
    r"|/finance/expenses/[0-9a-f-]{36}|/finance/expenses\?month=\d{4}-\d{2}&unit=[0-9a-f-]{36}"
    r"|/finance\?month=\d{4}-\d{2}|/privacy/[0-9a-f-]{36}"
)


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def level(**changes: Any) -> StockLevelFact:
    fact: dict[str, Any] = {
        "business_unit_id": UNIT,
        "item_id": ONE,
        "name": "Susu segar",
        "base_unit": "ML",
        "on_hand": D(2000),
        "min_stock": D(5000),
        "used_14_days": D(14000),
        "purchase_unit": "karton",
        "purchase_factor": D(1000),
    }
    return StockLevelFact(**(fact | changes))


def margin(**changes: Any) -> ChannelMarginFact:
    fact: dict[str, Any] = {
        "business_unit_id": UNIT,
        "product_id": ONE,
        "product_name": "Kopi Susu",
        "channel_id": TWO,
        "channel_name": "GoFood",
        "price": D(30000),
        "margin": D(5400),
    }
    return ChannelMarginFact(**(fact | changes))


def invoice(days_late: int, **changes: Any) -> InvoiceFact:
    fact: dict[str, Any] = {
        "business_unit_id": UNIT,
        "invoice_id": ONE,
        "number": "INV/2026/0012",
        "client_name": "PT Kopi Nusantara",
        "client_project_id": TWO,
        "outstanding": D("4500000.00"),
        "due_on": ago(days_late),
        "today": TODAY,
    }
    return InvoiceFact(**(fact | changes))


def quote(days_left: int, **changes: Any) -> QuoteFact:
    fact: dict[str, Any] = {
        "business_unit_id": UNIT,
        "quote_id": ONE,
        "number": "PNW/2026/0003",
        "client_name": "PT Kopi Nusantara",
        "total": D("12000000.00"),
        "valid_until": ago(-days_left),
        "today": TODAY,
    }
    return QuoteFact(**(fact | changes))


def milestone(days_late: int) -> MilestoneFact:
    return MilestoneFact(UNIT, ONE, "Draf pertama", TWO, "KP-2026-0001", ago(days_late), TODAY)


def slip(days: int) -> SlipFact:
    return SlipFact(UNIT, ONE, "INV/2026/0012", "PT Kopi Nusantara", D("90000.00"), ago(days), TODAY)


def pending(days: int) -> PendingPaymentFact:
    return PendingPaymentFact(
        UNIT, ONE, "INV/2026/0012", "PT Kopi Nusantara", D("4500000.00"), ago(days), TODAY
    )


def open_day(days: int) -> OpenDayFact:
    return OpenDayFact(UNIT, ago(days), 12, TODAY)


def payout(days: int, **changes: Any) -> UnpaidPayoutFact:
    fact: dict[str, Any] = {
        "business_unit_id": UNIT,
        "channel_id": ONE,
        "channel_name": "GoFood",
        "business_date": ago(days),
        "orders": 3,
        "amount": D("72000.00"),
        "today": TODAY,
    }
    return UnpaidPayoutFact(**(fact | changes))


def closes(*differences: int) -> list[CashCloseFact]:
    """Day closes, the newest first."""
    return [CashCloseFact(UNIT, ago(n + 1), D(value)) for n, value in enumerate(differences)]


def ready(days: int) -> ReadyItemFact:
    return ReadyItemFact(UNIT, ONE, "Barista tuang latte", ago(days), TODAY)


def review(days: int) -> ReviewFact:
    return ReviewFact(UNIT, TWO, ONE, "Barista tuang latte", "Adobe Stock", ago(days), TODAY)


def rejected(days: int) -> RejectedFact:
    return RejectedFact(UNIT, TWO, ONE, "Barista tuang latte", "Adobe Stock", ago(days), TODAY)


def seller(units: int) -> BestSellerFact:
    return BestSellerFact(UNIT, ONE, "Barista tuang latte", units)


def missed(days: int, post: uuid.UUID = ONE) -> MissedPostFact:
    return MissedPostFact(UNIT, post, "Es kopi susu sore", ago(days), TODAY)


def calendar(last: int | None, ahead: int | None) -> CalendarFact:
    """The last post ``last`` days ago, the next one ``ahead`` days from today."""
    return CalendarFact(
        UNIT,
        last_planned=None if last is None else ago(last),
        next_planned=None if ahead is None else ago(-ahead),
        today=TODAY,
    )


def due(days_left: int, unit: uuid.UUID | None = UNIT, kind: str = "SEWA") -> BillFact:
    return BillFact(unit, ONE, kind, D(1_500_000), ago(-days_left), TODAY)


def waiting(days: int, unit: uuid.UUID | None = UNIT) -> WaitingCostFact:
    return WaitingCostFact(unit, ONE, "JASA", D(3_000_000), ago(days), TODAY)


def month(result: int, *, costs: bool = True) -> FinanceMonthFact:
    return FinanceMonthFact(UNIT, date(2026, 11, 1), D(result), costs=costs)


def asked(days_left: int, kind: str = "HAPUS") -> PrivacyRequestFact:
    return PrivacyRequestFact(UNIT, ONE, kind, ago(-days_left), TODAY)


def ready_or_unsent(facts: Sequence[ReadyItemFact], days: int) -> list[Recommendation]:
    return stock_ready_not_submitted(facts, [], days)


# Rule, its threshold, the facts that fire at the threshold, and the facts one step beyond it.
AT_THRESHOLD: list[
    tuple[str, Callable[..., list[Recommendation]], int | None, Sequence[Any], Sequence[Any]]
] = [
    ("KOPI_STOCK_LOW", kopi_stock_low, 7, [level(on_hand=D(5000))], [level(on_hand=D("5000.001"))]),
    ("KOPI_STOCK_NEGATIVE", kopi_stock_negative, None, [level(on_hand=D("-0.001"))], [level(on_hand=D(0))]),
    ("KOPI_THIN_MARGIN", kopi_thin_margin, 30, [margin(margin=D("8999.9999"))], [margin(margin=D(9000))]),
    ("KOPI_DAY_NOT_CLOSED", kopi_day_not_closed, 1, [open_day(1)], [open_day(0)]),
    ("KOPI_CASH_SHORT", kopi_cash_short, 3, closes(-1, 0, -1, 500, -1), closes(-1, 0, -1, 500, 0)),
    ("KOPI_PAYOUT_LATE", kopi_payout_late, 14, [payout(14)], [payout(13)]),
    ("MARKETING_POST_MISSED", marketing_post_missed, 2, [missed(2)], [missed(1)]),
    ("MARKETING_WEEK_EMPTY", marketing_week_empty, 7, [calendar(1, 7)], [calendar(1, 6)]),
    ("CLIENT_INVOICE_OVERDUE", client_invoice_overdue, 1, [invoice(1)], [invoice(0)]),
    ("CLIENT_QUOTE_EXPIRING", client_quote_expiring, 3, [quote(3)], [quote(4)]),
    ("CLIENT_MILESTONE_OVERDUE", client_milestone_overdue, 1, [milestone(1)], [milestone(0)]),
    ("CLIENT_SLIP_MISSING", client_slip_missing, 30, [slip(30)], [slip(29)]),
    ("CLIENT_PAYMENT_UNVERIFIED", client_payment_unverified, 2, [pending(2)], [pending(1)]),
    ("STOCK_READY_NOT_SUBMITTED", ready_or_unsent, 7, [ready(7)], [ready(6)]),
    ("STOCK_REVIEW_STALE", stock_review_stale, 30, [review(30)], [review(29)]),
    ("STOCK_REJECTED_OPEN", stock_rejected_open, 14, [rejected(14)], [rejected(13)]),
    ("STOCK_BEST_SELLER", stock_best_seller, 3, [seller(3)], [seller(2)]),
    ("FINANCE_BILL_DUE", finance_bill_due, 3, [due(3)], [due(4)]),
    ("FINANCE_COST_WAITING", finance_cost_waiting, 1, [waiting(1)], [waiting(0)]),
    ("FINANCE_NO_COSTS", finance_no_costs, None, [month(0, costs=False)], [month(0)]),
    ("FINANCE_LOSS", finance_loss, None, [month(-1)], [month(0)]),
    ("PRIVACY_REQUEST_DUE", privacy_request_due, 1, [asked(1)], [asked(2)]),
]
CASES = [pytest.param(*case, id=case[0]) for case in AT_THRESHOLD]


def run(
    rule: Callable[..., list[Recommendation]], facts: Sequence[Any], threshold: int | None
) -> list[Recommendation]:
    return rule(facts) if threshold is None else rule(facts, threshold)


def test_the_catalog_is_the_table_of_the_design() -> None:
    expected = {
        "KOPI_STOCK_LOW": ("KOPI_RETAIL", "PENTING", 7, 1, 30),
        "KOPI_STOCK_NEGATIVE": ("KOPI_RETAIL", "PENTING", None, None, None),
        "KOPI_THIN_MARGIN": ("KOPI_RETAIL", "PERIKSA", 30, 0, 90),
        "KOPI_DAY_NOT_CLOSED": ("KOPI_RETAIL", "PENTING", 1, 1, 7),
        "KOPI_CASH_SHORT": ("KOPI_RETAIL", "PERIKSA", 3, 1, 7),
        "KOPI_PAYOUT_LATE": ("KOPI_RETAIL", "PERIKSA", 14, 1, 60),
        "MARKETING_POST_MISSED": ("KOPI_RETAIL", "PERIKSA", 2, 1, 14),
        "MARKETING_WEEK_EMPTY": ("KOPI_RETAIL", "IDE", 7, 1, 30),
        "CLIENT_INVOICE_OVERDUE": ("CLIENT_SERVICES", "PENTING", 1, 1, 60),
        "CLIENT_QUOTE_EXPIRING": ("CLIENT_SERVICES", "PERIKSA", 3, 0, 14),
        "CLIENT_MILESTONE_OVERDUE": ("CLIENT_SERVICES", "PENTING", 1, 1, 30),
        "CLIENT_SLIP_MISSING": ("CLIENT_SERVICES", "PERIKSA", 30, 1, 120),
        "CLIENT_PAYMENT_UNVERIFIED": ("CLIENT_SERVICES", "PENTING", 2, 1, 14),
        "STOCK_READY_NOT_SUBMITTED": ("STOCK_VIDEO", "PERIKSA", 7, 1, 60),
        "STOCK_REVIEW_STALE": ("STOCK_VIDEO", "PERIKSA", 30, 7, 120),
        "STOCK_REJECTED_OPEN": ("STOCK_VIDEO", "PERIKSA", 14, 1, 90),
        "STOCK_BEST_SELLER": ("STOCK_VIDEO", "IDE", 3, 1, 50),
        "FINANCE_BILL_DUE": ("COMPANY", "PENTING", 3, 0, 30),
        "FINANCE_COST_WAITING": ("COMPANY", "PENTING", 1, 0, 14),
        "FINANCE_NO_COSTS": ("COMPANY", "PERIKSA", None, None, None),
        "FINANCE_LOSS": ("COMPANY", "PERIKSA", None, None, None),
        "PRIVACY_REQUEST_DUE": ("COMPANY", "PENTING", 1, 0, 3),
    }
    assert {
        key: (spec.unit_code, spec.level.value, spec.default, spec.minimum, spec.maximum)
        for key, spec in RULES.items()
    } == expected
    assert all(key == spec.key for key, spec in RULES.items())
    assert {case[0] for case in AT_THRESHOLD} == set(RULES)


@pytest.mark.parametrize(("key", "rule", "threshold", "at", "beyond"), CASES)
def test_a_rule_fires_exactly_at_its_threshold(
    key: str,
    rule: Callable[..., list[Recommendation]],
    threshold: int | None,
    at: Sequence[Any],
    beyond: Sequence[Any],
) -> None:
    [found] = run(rule, at, threshold)
    assert (found.rule, found.level, found.business_unit_id) == (key, RULES[key].level, UNIT)
    assert run(rule, beyond, threshold) == []


@pytest.mark.parametrize(("key", "rule", "threshold", "at", "beyond"), CASES)
def test_no_facts_give_no_recommendation(
    key: str,
    rule: Callable[..., list[Recommendation]],
    threshold: int | None,
    at: Sequence[Any],
    beyond: Sequence[Any],
) -> None:
    assert run(rule, [], threshold) == []


@pytest.mark.parametrize(("key", "rule", "threshold", "at", "beyond"), CASES)
def test_every_link_matches_the_fixed_internal_patterns(
    key: str,
    rule: Callable[..., list[Recommendation]],
    threshold: int | None,
    at: Sequence[Any],
    beyond: Sequence[Any],
) -> None:
    [found] = run(rule, at, threshold)
    assert LINKS.fullmatch(found.link), found.link


def test_a_rule_threshold_outside_its_bounds_is_refused() -> None:
    assert checked_threshold("KOPI_THIN_MARGIN", 0) == 0
    assert checked_threshold("KOPI_THIN_MARGIN", 90) == 90
    assert checked_threshold("KOPI_STOCK_NEGATIVE", None) is None
    for rule, value in [
        ("KOPI_THIN_MARGIN", 91),
        ("KOPI_STOCK_LOW", 0),
        ("STOCK_BEST_SELLER", None),
        ("KOPI_STOCK_NEGATIVE", 1),
    ]:
        with pytest.raises(ValidationFailed):
            checked_threshold(rule, value)
    assert default_setting("KOPI_STOCK_LOW") == RuleSetting(enabled=True, threshold=7)


# ---------------------------------------------------------------------- stock of the coffee shop
def test_low_stock_suggests_whole_purchase_units() -> None:
    fact = StockLevelFact(
        UNIT,
        ONE,
        "Susu segar",
        "ML",
        on_hand=D("2000"),
        min_stock=D("5000"),
        used_14_days=D("14000"),
        purchase_unit="karton",
        purchase_factor=D("1000"),
    )
    [found] = kopi_stock_low([fact], days=7)
    assert found.title == "Susu segar di bawah minimum"
    assert found.detail == "Stok 2.000 ml, minimum 5.000 ml. Beli ± 5 karton."
    assert found.link == f"/kopi/items/{ONE}"


def test_the_use_of_a_new_item_is_averaged_over_the_days_it_was_there() -> None:
    """Over fourteen days, three days of use would suggest a fifth of what is needed."""
    [found] = kopi_stock_low([level(used_14_days=D(9000), days_seen=3)], 7)
    # 3000 ml a day is 21000 ml for seven days, and 2000 ml are left.
    assert found.detail.endswith("Beli ± 19 karton (dihitung dari 3 hari pemakaian).")
    [unused] = kopi_stock_low([level(used_14_days=D(0), days_seen=1)], 7)
    assert unused.detail.endswith("Beli ± 3 karton.")


def test_low_stock_buys_at_least_back_to_the_minimum() -> None:
    # Hardly used: seven days need 70 ml, so the minimum is the target, and part of a carton is a whole one.
    [found] = kopi_stock_low([level(on_hand=D(4100), used_14_days=D(140))], 7)
    assert found.detail.endswith("Beli ± 1 karton.")
    [at_minimum] = kopi_stock_low([level(on_hand=D(5000), used_14_days=D(0))], 7)
    assert (at_minimum.title, at_minimum.detail) == (
        "Susu segar tepat di batas minimum",
        "Stok 5.000 ml, minimum 5.000 ml. Beli ± 1 karton.",
    )


def test_stock_made_here_asks_for_a_batch_and_a_material_without_a_unit_for_its_amount() -> None:
    made = level(name="Cold brew", purchase_unit=None, purchase_factor=None, produced=True)
    loose = level(name="Gula aren", base_unit="GRAM", purchase_unit=None, purchase_factor=None)
    [batch] = kopi_stock_low([made], 7)
    assert batch.detail == "Stok 2.000 ml, minimum 5.000 ml. Buat batch baru."
    [amount] = kopi_stock_low([loose], 7)
    assert amount.detail == "Stok 2.000 gram, minimum 5.000 gram. Beli ± 5.000 gram."


def test_an_item_without_a_minimum_or_below_zero_is_not_low() -> None:
    assert kopi_stock_low([level(on_hand=D(0), min_stock=D(0))], 7) == []
    assert kopi_stock_low([level(on_hand=D(-1))], 7) == []  # its own rule says so
    [found] = kopi_stock_negative([level(on_hand=D("-1250.5"))])
    assert found.title == "Stok Susu segar minus"
    assert "-1.250,5 ml" in found.detail


# ---------------------------------------------------------------------- margin
def test_a_margin_exactly_at_the_threshold_is_fine() -> None:
    assert kopi_thin_margin([margin(margin=D(9000))], 30) == []
    [found] = kopi_thin_margin([margin()], 30)
    assert found.title == "Margin Kopi Susu di GoFood 18%"
    assert "30%" in found.detail
    assert found.subject_id == f"{ONE}:{TWO}"


def test_a_margin_just_below_the_threshold_is_not_shown_as_the_threshold() -> None:
    [found] = kopi_thin_margin([margin(margin=D(8999))], 30)  # 29.997 %
    assert found.title.endswith("29%")
    [loss] = kopi_thin_margin([margin(margin=D(-100))], 30)
    assert loss.title == "Kopi Susu di GoFood dijual rugi"


def test_a_product_without_a_price_or_cost_is_left_out() -> None:
    facts = [margin(price=None, margin=None), margin(margin=None), margin(price=D(0), margin=D(-5000))]
    assert kopi_thin_margin(facts, 30) == []


# ---------------------------------------------------------------------- coffee shop money
def test_cash_short_counts_only_the_last_seven_closes_and_names_the_newest() -> None:
    [found] = kopi_cash_short(closes(-5000, 0, -10000, 0, -2500, 700, 0, -99000), 3)
    assert found.title == "Kas kurang 3 kali dalam 7 tutup hari terakhir"
    assert found.amount == D(17500)
    assert "Rp 17.500" in found.detail
    assert (
        found.subject_id == ago(1).isoformat()
    )  # a new shortage is a new subject: dismissing hides this one
    assert kopi_cash_short(closes(0, 0, 0, 0, 0, 0, 0, -1), 1) == []


def test_late_payouts_are_grouped_by_channel_and_month() -> None:
    facts = [
        payout(20),  # 5 December
        payout(21, orders=2, amount=D(40000)),
        payout(40, orders=1, amount=D(9000)),  # November
        payout(3),
        payout(20, channel_id=TWO, channel_name="GrabFood"),
    ]
    found = {item.subject_id: item for item in kopi_payout_late(facts, 14)}
    assert set(found) == {f"{ONE}:2026-12", f"{ONE}:2026-11", f"{TWO}:2026-12"}
    december = found[f"{ONE}:2026-12"]
    assert (december.amount, december.age_days) == (D(112000), 21)
    assert december.title == "Pencairan GoFood bulan Desember 2026 belum tercatat"
    assert "5 pesanan" in december.detail
    assert "Rp 112.000" in december.detail


def test_a_payout_line_knows_since_when_its_newest_order_is_late() -> None:
    [found] = kopi_payout_late([payout(20), payout(24), payout(3)], 14)
    assert found.newest == ago(6)  # the order of 20 days ago became late 6 days ago


def test_an_open_day_links_to_the_close_of_that_date() -> None:
    [found] = kopi_day_not_closed([open_day(2)], 1)
    assert found.title == "Hari usaha 23 Des 2026 belum ditutup"
    assert found.detail == "12 transaksi tercatat pada tanggal itu."
    assert found.link == "/kopi/day-close?date=2026-12-23"
    assert (found.age_days, found.newest) == (2, ago(1))


def test_many_open_days_are_one_line_that_starts_with_the_oldest() -> None:
    other = uuid.UUID(int=9)
    facts = [open_day(2), open_day(40), open_day(1), OpenDayFact(other, ago(1), 5, TODAY)]
    [found, elsewhere] = kopi_day_not_closed(facts, 1)
    assert found.title == "3 hari usaha belum ditutup"
    assert found.detail == "Paling lama 15 Nov 2026. 36 transaksi tercatat pada hari-hari itu."
    assert found.link == "/kopi/day-close?date=2026-11-15"
    assert (found.age_days, found.newest) == (40, TODAY)
    assert elsewhere.business_unit_id == other


# ---------------------------------------------------------------------- client services
def test_an_overdue_invoice_says_how_late_and_how_much() -> None:
    [found] = client_invoice_overdue([invoice(9)], 1)
    assert found.title == "Tagihan INV/2026/0012 lewat 9 hari"
    assert found.detail == "Sisa Rp 4.500.000 dari PT Kopi Nusantara, jatuh tempo 16 Des 2026."
    assert (found.amount, found.age_days, found.link) == (D("4500000.00"), 9, f"/clients/projects/{TWO}")
    assert client_invoice_overdue([invoice(9, outstanding=D(0))], 1) == []


@pytest.mark.parametrize(
    ("days_left", "words"),
    [
        (2, "berakhir 2 hari lagi"),
        (1, "berakhir besok"),
        (0, "berakhir hari ini"),
        (-4, "sudah lewat 4 hari"),
    ],
)
def test_a_quote_says_when_it_ends(days_left: int, words: str) -> None:
    [found] = client_quote_expiring([quote(days_left)], 3)
    assert found.title == f"Penawaran PNW/2026/0003 {words}"
    assert found.link == f"/clients/quotes/{ONE}"


# ---------------------------------------------------------------------- stock video
def test_a_clip_nobody_submitted_is_not_called_ready_for_a_marketplace() -> None:
    """The facts know the rights and that metadata exists, not what each marketplace's checklist says."""
    [found] = stock_ready_not_submitted([ready(9)], [], 7)
    assert found.title == "“Barista tuang latte” belum diajukan ke marketplace"
    assert found.detail == (
        "Hak jual lengkap dan metadata sudah ada sejak 16 Des 2026. "
        "Cek checklist marketplace di halaman klip."
    )


@pytest.mark.parametrize(
    ("approved", "title", "detail"),
    [
        (
            True,
            "“Barista tuang latte” sudah disetujui untuk Adobe Stock, belum diunggah",
            "Disetujui 16 Des 2026. Unduh paketnya, unggah di portal marketplace, lalu catat statusnya.",
        ),
        (
            False,
            "“Barista tuang latte” menunggu persetujuan untuk Adobe Stock",
            "Diminta 16 Des 2026. Setujui atau tolak pengajuannya.",
        ),
    ],
)
def test_a_submission_that_never_reached_the_marketplace_says_where_it_waits(
    approved: bool, title: str, detail: str
) -> None:
    fact = UnsentFact(UNIT, TWO, ONE, "Barista tuang latte", "Adobe Stock", approved, ago(9), TODAY)
    [found] = stock_ready_not_submitted([], [fact], 7)
    assert (found.title, found.detail) == (title, detail)
    assert (found.subject_id, found.link, found.age_days) == (str(TWO), f"/stock/items/{ONE}", 9)
    assert stock_ready_not_submitted([], [fact], 10) == []


def test_only_the_five_best_sellers_are_shown() -> None:
    facts = [BestSellerFact(UNIT, uuid.UUID(int=100 + n), f"Klip {n}", 20 - n) for n in range(7)]
    found = stock_best_seller(facts, 3)
    assert [item.subject_id for item in found] == [str(uuid.UUID(int=100 + n)) for n in range(5)]
    assert found[0].title == "“Klip 0” termasuk paling laku"
    assert ranked(found) == found  # the best first, on the page too
    assert "20 unit" in found[0].detail


# ---------------------------------------------------------------------- order
def test_order_is_level_then_money_then_age() -> None:
    def item(rule: str, amount: D | None, age: int | None, subject: str = "x") -> Recommendation:
        return Recommendation(rule, RULES[rule].level, UNIT, subject, "t", "d", amount, age, "/kopi/cash")

    expected = [
        item("CLIENT_INVOICE_OVERDUE", D(900), 1),
        item("CLIENT_PAYMENT_UNVERIFIED", D(500), 9),
        item("CLIENT_INVOICE_OVERDUE", D(500), 2),
        item("KOPI_DAY_NOT_CLOSED", None, 4),
        item("CLIENT_MILESTONE_OVERDUE", None, 3),
        item("KOPI_STOCK_LOW", None, None),
        item("KOPI_STOCK_NEGATIVE", None, None),
        item("CLIENT_SLIP_MISSING", D(10_000_000), 90),
        item("STOCK_REVIEW_STALE", None, 40),
        item("STOCK_BEST_SELLER", None, None),
    ]
    assert ranked(reversed(expected)) == expected
    # What is equal in all of that stays as the rule gave it.
    same = [item("KOPI_STOCK_LOW", None, None, subject) for subject in ("b", "a", "c")]
    assert ranked(same) == same
    assert [level.value for level in Level] == ["PENTING", "PERIKSA", "IDE"]


def test_a_long_list_of_one_problem_leaves_room_for_the_others() -> None:
    def item(rule: str, subject: int, age: int | None = None) -> Recommendation:
        return Recommendation(rule, RULES[rule].level, UNIT, str(subject), "t", "d", None, age, "/kopi/cash")

    invoices = [item("CLIENT_INVOICE_OVERDUE", n, 100 - n) for n in range(60)]
    slips = [item("CLIENT_SLIP_MISSING", n, 100 - n) for n in range(3)]
    kept = most_urgent([*slips, *invoices], 50)
    assert kept == [*invoices[:47], *slips]
    assert most_urgent([*slips, *invoices[:10]], 50) == [*invoices[:10], *slips]


# ---------------------------------------------------------------------- the content calendar
def test_a_missed_post_is_named_and_several_are_one_line() -> None:
    """Somebody who stopped posting has one problem, not one a day."""
    [one] = marketing_post_missed([missed(3)], 2)
    assert (one.title, one.detail, one.link, one.age_days) == (
        "Kiriman belum tayang: Es kopi susu sore",
        "Direncanakan 22 Des 2026. Unggah, pindahkan tanggalnya, atau singkirkan.",
        f"/marketing/posts/{ONE}",
        3,
    )
    [many] = marketing_post_missed([missed(5), missed(3, TWO), missed(1, TWO)], 2)
    assert (many.title, many.detail, many.link, many.age_days, many.subject_id) == (
        "2 kiriman lewat tanggalnya dan belum tayang",
        "Paling lama direncanakan 20 Des 2026. Unggah, pindahkan tanggalnya, atau singkirkan.",
        f"/marketing?view=MISSED&unit={UNIT}",
        5,
        one.subject_id,
    )
    assert many.newest == ago(1)  # the later of the two began to count two days after its day


def test_an_empty_week_says_what_came_before_and_what_comes_after() -> None:
    [found] = marketing_week_empty([calendar(3, 9)], 7)
    assert found.title == "Belum ada kiriman untuk 7 hari ke depan"
    assert found.detail == "Kiriman terakhir direncanakan 22 Des 2026. Berikutnya baru 3 Jan 2027."
    assert (found.link, found.age_days, found.newest) == (f"/marketing?unit={UNIT}", 3, ago(2))
    [never] = marketing_week_empty([calendar(None, None)], 7)
    assert (never.detail, never.age_days, never.newest) == (
        "Ada kiriman di kalender, tetapi belum satu pun diberi tanggal.",
        None,
        None,
    )
    [ended] = marketing_week_empty([calendar(1, None)], 7)
    assert ended.detail == "Kiriman terakhir direncanakan 24 Des 2026."
    assert marketing_week_empty([calendar(1, 0)], 7) == []  # one goes out today


# ---------------------------------------------------------------------- finance
@pytest.mark.parametrize(
    ("days_left", "words"),
    [
        (3, "jatuh tempo 3 hari lagi"),
        (1, "jatuh tempo besok"),
        (0, "jatuh tempo hari ini"),
        (-2, "lewat 2 hari"),
    ],
)
def test_a_bill_says_when_it_is_due_and_not_whom_it_pays(days_left: int, words: str) -> None:
    [found] = finance_bill_due([due(days_left, None, "GAJI")], 3)
    assert found.title == f"Gaji Rp 1.500.000 {words}"
    assert found.detail == f"Jatuh tempo {short_date(ago(-days_left))}. Bayar, lalu catat pembayarannya."
    assert (found.business_unit_id, found.amount, found.age_days) == (None, D(1_500_000), max(-days_left, 0))
    assert found.link == f"/finance/expenses/{ONE}"


def test_a_cost_that_waits_is_named_to_who_decides() -> None:
    [found] = finance_cost_waiting([waiting(4)], 1)
    assert (found.title, found.detail) == (
        "Jasa Rp 3.000.000 menunggu keputusan Anda",
        "Dicatat 21 Des 2026. Selama menunggu, biaya ini belum dihitung di hasil.",
    )


def test_a_month_without_costs_and_a_month_with_a_loss() -> None:
    [without] = finance_no_costs([month(500, costs=False)])
    assert (without.title, without.link) == (
        "Biaya November 2026 belum dicatat",
        f"/finance/expenses?month=2026-11&unit={UNIT}",
    )
    [loss] = finance_loss([month(-1_928_300)])
    assert (loss.title, loss.amount, loss.link) == (
        "Hasil November 2026 minus Rp 1.928.300",
        D(1_928_300),
        "/finance?month=2026-11",
    )
    # Its own for each unit and month: putting one away hides neither the next month nor another unit.
    assert (without.subject_id, loss.subject_id) == (f"{UNIT}:2026-11", f"{UNIT}:2026-11")


# ---------------------------------------------------------------------- personal data
def test_a_request_about_personal_data_names_its_deadline_and_nobody() -> None:
    [late] = privacy_request_due([asked(-2, "SALINAN")], 1)
    assert late.title == "Permintaan salinan data lewat 2 hari"
    assert late.age_days == 2
    [today] = privacy_request_due([asked(0)], 1)
    assert today.title == "Permintaan penghapusan data jatuh tempo hari ini"
    assert "3 x 24 jam" in today.detail
