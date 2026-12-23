"""The deterministic Kopi costing and money rules (docs/phase-5/DESIGN.md section 6), with table cases and a
seeded property test."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest
from app.domains.kopi.costing import (
    Balance,
    CostingRejected,
    Discount,
    adjusted_avg,
    allocate,
    batch_quantity,
    difference,
    expected_cash,
    issue,
    issue_quantity,
    needs_discount_approval,
    price_order,
    production_unit_cost,
    racik_hpp,
    receive,
    to_base,
    unit_cost,
    unit_margin,
    usage,
)

D = Decimal
NONE = Discount("NONE", D(0))


@pytest.mark.parametrize(
    ("start", "incoming", "result"),
    [
        ((D(1000), D("0.200000")), (D(1000), D("0.250000")), (D(2000), D("0.225000"))),
        ((D(1), D(0)), (D(2), D(1)), (D(3), D("0.666667"))),
        ((D(-120), D("30.000000")), (D(1000), D("32.000000")), (D(880), D("32.000000"))),
        ((D(0), D(0)), (D(5), D("7.5")), (D(5), D("7.500000"))),
    ],
)
def test_receive_moves_the_average(
    start: tuple[Decimal, Decimal], incoming: tuple[Decimal, Decimal], result: tuple[Decimal, Decimal]
) -> None:
    after = receive(Balance(*start), *incoming)
    assert (after.on_hand, after.avg_cost) == result
    assert str(after.avg_cost) == str(result[1].quantize(D("0.000001")))  # six places


def test_issue_values_at_the_average_and_may_go_negative() -> None:
    after, value = issue(Balance(D(2000), D("0.225")), D(18))
    assert (after.on_hand, after.avg_cost, value) == (D(1982), D("0.225"), D("-4.0500"))
    assert str(value) == "-4.0500"
    after, value = issue(Balance(D(10), D(2)), D(25))
    assert (after.on_hand, after.avg_cost, str(value)) == (D(-15), D(2), "-50.0000")


@pytest.mark.parametrize("bad", [D(0), D(-1)])
def test_movements_need_a_positive_quantity(bad: Decimal) -> None:
    with pytest.raises(ValueError, match="positive"):
        receive(Balance(D(0), D(0)), bad, D(1))
    with pytest.raises(ValueError, match="positive"):
        issue(Balance(D(0), D(0)), bad)


def test_unit_cost_and_base_quantity() -> None:
    assert str(unit_cost(D(250000), D(1000))) == "250.000000"
    assert str(unit_cost(D(10000), D(3))) == "3333.333333"
    assert str(to_base(D(12), D(1000))) == "12000.000"
    assert str(production_unit_cost(D(30000), D(1150))) == "26.086957"


def test_a_batch_count_scales_a_recipe_quantity_to_three_places() -> None:
    assert str(batch_quantity(D(1000), D("0.5"))) == "500.000"
    assert str(batch_quantity(D("1200"), D("2.25"))) == "2700.000"
    assert str(batch_quantity(D("0.333"), D("1.5"))) == "0.500"  # 0.4995, half up
    assert str(batch_quantity(D("0.001"), D("0.01"))) == "0.000"
    for bad in (D(0), D(-1), D("NaN")):
        with pytest.raises(ValueError, match="batch count"):
            batch_quantity(D(1), bad)


KOPI_SUSU = {"KOPI": D(18), "SAPI": D(150), "SIRUP": D(20), "G12": D(1)}
BESAR = {"KOPI": D(8), "SAPI": D(60), "G12": D(-1), "G16": D(1)}
OAT = {"SAPI": D(-150), "OAT": D(150)}
AVERAGES = {"KOPI": D(250), "SAPI": D(20), "OAT": D(32), "SIRUP": D(15), "G16": D(1000)}


def test_usage_adds_the_selected_options_and_drops_zero_lines() -> None:
    assert usage(KOPI_SUSU, [BESAR, OAT]) == {
        "KOPI": D(26),
        "SAPI": D(60),
        "OAT": D(150),
        "SIRUP": D(20),
        "G16": D(1),
    }
    assert "G12" not in usage(KOPI_SUSU, [BESAR, OAT])  # the small cup is swapped out, not used at 0


def test_usage_never_goes_below_zero() -> None:
    with pytest.raises(CostingRejected) as refused:
        usage({"SIRUP": D(20)}, [{"SIRUP": D(-10)}, {"SIRUP": D(-15)}])
    assert refused.value.code == "OPTION_USAGE_NEGATIVE"


def test_racik_hpp_with_and_without_waste() -> None:
    used = usage(KOPI_SUSU, [BESAR, OAT])
    assert str(racik_hpp(used, D(0), AVERAGES)) == "13800.0000"
    assert str(racik_hpp(used, D(5), AVERAGES)) == "14490.0000"
    assert str(issue_quantity(D(18), D(10), 2)) == "39.600"


def test_a_what_if_average_changes_the_hpp() -> None:
    raised = {**AVERAGES, "OAT": adjusted_avg(AVERAGES["OAT"], 25)}
    assert str(raised["OAT"]) == "40.000000"
    assert str(racik_hpp(usage(KOPI_SUSU, [BESAR, OAT]), D(0), raised)) == "15000.0000"
    assert str(adjusted_avg(D("0.333333"), -50)) == "0.166667"


def test_price_order_with_a_percent_discount() -> None:
    totals = price_order(
        [(D(33000), 2), (D(85000), 1)], promo_percent=0, discount=Discount("PERSEN", D(10)), fee_percent=D(0)
    )
    assert (totals.subtotal, totals.promo, totals.discount, totals.total, totals.platform_fee) == (
        D(151000),
        D(0),
        D(15100),
        D(135900),
        D(0),
    )
    assert [line.discount for line in totals.lines] == [D(6600), D(8500)]
    assert [line.net for line in totals.lines] == [D(59400), D(76500)]


def test_price_order_with_a_channel_promo_and_fee() -> None:
    totals = price_order([(D(25000), 2)], promo_percent=30, discount=NONE, fee_percent=D(20))
    assert (totals.subtotal, totals.promo, totals.total, totals.platform_fee) == (
        D(50000),
        D(15000),
        D(35000),
        D(7000),
    )
    totals = price_order(
        [(D(22333), 1)], promo_percent=15, discount=Discount("PERSEN", D(10)), fee_percent=D(20)
    )
    assert (totals.promo, totals.discount, totals.total, totals.platform_fee) == (
        D(3350),
        D(1898),
        D(17085),
        D(3417),
    )
    line = totals.lines[0]
    assert (line.line_total, line.promo, line.discount, line.net, line.platform_fee) == (
        D(22333),
        D(3350),
        D(1898),
        D(17085),
        D(3417),
    )


def test_a_rupiah_discount_is_at_most_what_is_left() -> None:
    totals = price_order(
        [(D(25000), 2)], promo_percent=30, discount=Discount("RUPIAH", D(35000)), fee_percent=D(0)
    )
    assert totals.total == D(0)
    with pytest.raises(CostingRejected) as refused:
        price_order(
            [(D(25000), 2)], promo_percent=30, discount=Discount("RUPIAH", D(36000)), fee_percent=D(0)
        )
    assert refused.value.code == "DISCOUNT_TOO_LARGE"


@pytest.mark.parametrize(
    "discount",
    [
        Discount("PERSEN", D(0)),
        Discount("PERSEN", D(101)),
        Discount("PERSEN", D("10.5")),
        Discount("RUPIAH", D(0)),
        Discount("RUPIAH", D("100.50")),
        Discount("NONE", D(5)),
    ],
)
def test_bad_discounts_are_refused(discount: Discount) -> None:
    with pytest.raises(ValueError, match="discount"):
        price_order([(D(25000), 2)], promo_percent=0, discount=discount, fee_percent=D(0))


@pytest.mark.parametrize(
    ("lines", "promo", "refusal"),
    [
        ([], 0, "1 to 50 lines"),
        ([(D(0), 1)], 0, "unit price"),
        ([(D("1000.5"), 1)], 0, "unit price"),
        ([(D(1000), 0)], 0, "line quantity"),
        ([(D(1000), 1000)], 0, "line quantity"),
        ([(D(1), 1)], 91, "promo"),
    ],
)
def test_bad_orders_are_refused(lines: list[tuple[Decimal, int]], promo: int, refusal: str) -> None:
    with pytest.raises(ValueError, match=refusal):
        price_order(lines, promo_percent=promo, discount=NONE, fee_percent=D(0))


def test_an_order_above_the_money_bound_is_refused() -> None:
    with pytest.raises(CostingRejected) as refused:
        price_order([(D(10_000_000), 999)] * 11, promo_percent=0, discount=NONE, fee_percent=D(0))
    assert refused.value.code == "ORDER_TOO_LARGE"


def test_discount_approval_against_the_policy() -> None:
    lines = [(D(33000), 2), (D(85000), 1)]

    def needs(discount: Discount) -> bool:
        totals = price_order(lines, promo_percent=0, discount=discount, fee_percent=D(0))
        return needs_discount_approval(totals, 10, discount=discount)

    assert needs(Discount("PERSEN", D(10))) is False
    assert needs(Discount("PERSEN", D(11))) is True
    assert needs(Discount("RUPIAH", D(15100))) is False
    assert needs(Discount("RUPIAH", D(15101))) is True
    assert needs(NONE) is False


def test_a_percent_within_the_policy_never_needs_approval_because_of_rounding() -> None:
    # 10 % of 18985 is 1898.5, rounded up to 1899: above 10 % of what is left, yet the cashier entered 10 %.
    discount = Discount("PERSEN", D(10))
    totals = price_order([(D(18985), 1)], promo_percent=0, discount=discount, fee_percent=D(0))
    assert totals.discount == D(1899)
    assert needs_discount_approval(totals, 10, discount=discount) is False
    rupiah = Discount("RUPIAH", D(1899))
    assert needs_discount_approval(
        price_order([(D(18985), 1)], promo_percent=0, discount=rupiah, fee_percent=D(0)), 10, discount=rupiah
    )


def test_allocate_by_largest_remainder() -> None:
    assert allocate(D(100), [D(1), D(1), D(1)]) == [D(34), D(33), D(33)]
    assert allocate(D(0), [D(5), D(5)]) == [D(0), D(0)]
    assert allocate(D(7), [D(0), D(0)]) == [D(7), D(0)]
    assert allocate(D(15100), [D(66000), D(85000)]) == [D(6600), D(8500)]
    with pytest.raises(ValueError, match="at least one line"):
        allocate(D(1), [])


def test_day_close_cash_and_difference() -> None:
    expected = expected_cash(D(200000), D(465000), D(22000), D(60000), D(0), D(300000))
    assert expected == D(283000)
    assert difference(expected, D(280000)) == D(-3000)


def test_unit_margin_after_the_platform_fee() -> None:
    assert str(unit_margin(D(25000), D(20), D("13800"))) == "6200.0000"
    assert str(unit_margin(D(22333), D("12.5"), D("8600.1234"))) == "10940.8766"  # fee 2791.625 -> 2792


def test_costing_properties_hold_over_a_thousand_random_cases() -> None:
    rng = random.Random(20261223)  # a seeded generator: the property test is reproducible
    for _ in range(1000):
        # Allocation keeps every rupiah.
        amount = D(rng.randint(0, 5_000_000))
        weights = [D(rng.randint(0, 200_000)) for _ in range(rng.randint(1, 8))]
        shares = allocate(amount, weights)
        assert sum(shares, D(0)) == amount
        assert all(share >= 0 for share in shares)

        # A priced order never goes below zero and its parts add up.
        lines = [(D(rng.randint(1, 500_000)), rng.randint(1, 20)) for _ in range(rng.randint(1, 6))]
        kind = rng.choice(["NONE", "PERSEN", "RUPIAH"])
        value = (
            D(0)
            if kind == "NONE"
            else D(rng.randint(1, 100))
            if kind == "PERSEN"
            else D(rng.randint(1, 1000))
        )
        totals = price_order(
            lines,
            promo_percent=rng.randint(0, 90),
            discount=Discount(kind, value),  # type: ignore[arg-type]
            fee_percent=D(rng.randint(0, 5000)) / 100,
        )
        assert totals.total == totals.subtotal - totals.promo - totals.discount >= 0
        assert sum((line.net for line in totals.lines), D(0)) == totals.total
        assert sum((line.platform_fee for line in totals.lines), D(0)) == totals.platform_fee

        # The moving average never goes negative; from no stock it is the incoming cost.
        balance = Balance(D(rng.randint(-50, 50)), D(rng.randint(0, 100_000)) / 1000)
        cost = D(rng.randint(0, 100_000_000)) / 1_000_000
        after = receive(balance, D(rng.randint(1, 10_000)), cost)
        assert after.avg_cost >= 0
        if balance.on_hand <= 0:
            assert after.avg_cost == cost.quantize(D("0.000001"))

    # A run that never goes below zero values its stock at the average, within the rounding: each
    # movement's value is rounded to 4 places (<= 0.00005) and each new average to 6 (<= 0.0000005 per unit
    # then on hand), and an issue never takes back the error of an earlier average.
    for _ in range(200):
        balance, total, bound = Balance(D(0), D(0)), D(0), D(0)
        for _ in range(rng.randint(1, 30)):
            if balance.on_hand > 0 and rng.random() < 0.5:
                quantity = D(rng.randint(1, int(balance.on_hand)))
                balance, value = issue(balance, quantity)
                total += value
            else:
                quantity, cost = D(rng.randint(1, 1000)), D(rng.randint(1, 50_000_000)) / 1_000_000
                total += (quantity * cost).quantize(D("0.0001"))
                balance = receive(balance, quantity, cost)
            bound += D("0.0001") + balance.on_hand * D("0.000001")
        assert abs(total - balance.on_hand * balance.avg_cost) <= bound
