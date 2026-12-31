"""The moving average once a goods receipt is called off: what it would be if that receipt had never been
written (docs/phase-9/BUILD_RULINGS.md, ruling 33)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.domains.kopi.costing import Balance
from app.domains.kopi.inventory import MovementKind, Past, average_of

D = Decimal
IN, USED, SOLD_OFF = MovementKind.PENERIMAAN, MovementKind.PEMAKAIAN_PESANAN, MovementKind.WASTE
COUNTED, RETURNED = MovementKind.PENYESUAIAN, MovementKind.PEMBALIKAN


def past(kind: MovementKind, quantity: str, unit_cost: str = "0", source: str = "x") -> Past:
    return Past(kind=kind.value, quantity=D(quantity), unit_cost=D(unit_cost), source=source)


@pytest.mark.parametrize(
    ("start", "moves", "expected"),
    [
        pytest.param(("0", "0"), [], ("0", "0"), id="nothing else ever came in"),
        pytest.param(("100", "4"), [past(USED, "-30", "40")], ("70", "4"), id="use does not move it"),
        pytest.param(
            ("100", "4"),
            [past(SOLD_OFF, "-50", "22"), past(IN, "50", "6")],
            ("100", "5"),
            id="a later delivery is averaged with what was there before",
        ),
        pytest.param(("0", "0"), [past(USED, "-30", "40")], ("-30", "0"), id="stock that was never there"),
        pytest.param(
            ("10", "4"),
            [past(COUNTED, "5", "22")],
            ("15", "4"),
            id="what a count found is worth the average, not the wrong one",
        ),
        pytest.param(
            ("10", "4"),
            [past(USED, "-6", "22", source="order"), past(RETURNED, "6", "22", source="order")],
            ("10", "4"),
            id="what comes back from an order returns at what it left for",
        ),
        pytest.param(
            ("10", "4"),
            [past(RETURNED, "10", "6", source="an order before")],
            ("20", "5"),
            id="an order from before returns at its own cost",
        ),
    ],
)
def test_the_average_is_worked_out_again(
    start: tuple[str, str], moves: list[Past], expected: tuple[str, str]
) -> None:
    after = average_of(Balance(D(start[0]), D(start[1])), moves)
    assert (after.on_hand, after.avg_cost) == (D(expected[0]), D(expected[1]))
