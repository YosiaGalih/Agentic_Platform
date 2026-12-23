"""The rules every stock movement obeys before it touches the database, and the receipt preview's cost-jump
boundary (docs/phase-5/DESIGN.md section 5.2; IMPLEMENTATION_PLAN.md Review Focus 1)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from app.domains.kopi.inventory import MovementInput, MovementKind, SourceType, check_move
from app.domains.kopi.receipts import cost_jump

ITEM = uuid.uuid4()


@pytest.mark.parametrize(
    ("kind", "source", "quantity", "unit_cost"),
    [
        (MovementKind.PENERIMAAN, SourceType.RECEIPT, Decimal(5), Decimal(10)),
        (MovementKind.WASTE, SourceType.WASTE, Decimal(-5), None),
        (MovementKind.PENYESUAIAN, SourceType.STOCK_COUNT, Decimal(-1), None),
        (MovementKind.PENYESUAIAN, SourceType.STOCK_COUNT, Decimal(1), Decimal(0)),
        (MovementKind.PEMBALIKAN, SourceType.ORDER_CANCEL, Decimal(2), Decimal(3)),
    ],
)
def test_a_movement_of_the_right_kind_sign_and_source_is_accepted(
    kind: MovementKind, source: SourceType, quantity: Decimal, unit_cost: Decimal | None
) -> None:
    check_move(MovementInput(ITEM, kind, quantity, unit_cost), source)


@pytest.mark.parametrize(
    ("kind", "source", "quantity", "unit_cost", "message"),
    [
        (MovementKind.PENERIMAAN, SourceType.WASTE, Decimal(5), Decimal(1), "come from"),
        (MovementKind.PENERIMAAN, SourceType.RECEIPT, Decimal(-5), Decimal(1), "adds stock"),
        (MovementKind.WASTE, SourceType.WASTE, Decimal(5), Decimal(1), "takes stock"),
        (MovementKind.PEMAKAIAN_PESANAN, SourceType.ORDER, Decimal(1), Decimal(1), "takes stock"),
        (MovementKind.WASTE, SourceType.WASTE, Decimal(0), None, "not zero"),
        (MovementKind.WASTE, SourceType.WASTE, Decimal("NaN"), None, "not zero"),
        (MovementKind.PENERIMAAN, SourceType.RECEIPT, Decimal(5), None, "unit cost"),
        (MovementKind.PENYESUAIAN, SourceType.STOCK_COUNT, Decimal(1), None, "unit cost"),
    ],
)
def test_a_wrong_movement_is_a_programming_error_refused_before_any_write(
    kind: MovementKind, source: SourceType, quantity: Decimal, unit_cost: Decimal | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        check_move(MovementInput(ITEM, kind, quantity, unit_cost), source)


@pytest.mark.parametrize(
    ("unit_cost", "avg_cost", "jump"),
    [
        (Decimal("60"), Decimal("20"), False),  # exactly three times
        (Decimal("60.000001"), Decimal("20"), True),
        (Decimal("200"), Decimal("18"), True),  # one zero too many
        (Decimal("7"), Decimal("21"), False),  # exactly a third
        (Decimal("6.999999"), Decimal("21"), True),
        (Decimal("0"), Decimal("21"), True),
        (Decimal("999"), Decimal("0"), False),  # a first delivery has nothing to compare with
        (Decimal("20"), Decimal("18"), False),
    ],
)
def test_the_preview_flags_a_unit_cost_beyond_three_times_or_a_third_of_the_average(
    unit_cost: Decimal, avg_cost: Decimal, jump: bool
) -> None:
    assert cost_jump(unit_cost, avg_cost) is jump
