"""The order state machine of KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 5.3; IMPLEMENTATION_PLAN.md
Task 8): every pair of statuses, legal or not."""

from __future__ import annotations

import itertools

import pytest
from app.domains.kopi.order_status import DRAFT_STATUSES, OrderStatus, can_transition

S = OrderStatus
LEGAL = {
    (S.DRAFT, S.MENUNGGU_DISKON),
    (S.MENUNGGU_DISKON, S.DRAFT),
    (S.DRAFT, S.DIKONFIRMASI),
    (S.MENUNGGU_DISKON, S.DIKONFIRMASI),
    (S.DRAFT, S.DIBATALKAN),
    (S.MENUNGGU_DISKON, S.DIBATALKAN),
    (S.DIKONFIRMASI, S.SELESAI),
    (S.DIKONFIRMASI, S.DIBATALKAN),
}


def test_the_statuses_are_the_five_of_the_design() -> None:
    assert [status.value for status in OrderStatus] == [
        "DRAFT",
        "MENUNGGU_DISKON",
        "DIKONFIRMASI",
        "SELESAI",
        "DIBATALKAN",
    ]
    assert frozenset({S.DRAFT, S.MENUNGGU_DISKON}) == DRAFT_STATUSES


@pytest.mark.parametrize(("current", "target"), list(itertools.product(OrderStatus, OrderStatus)))
def test_every_pair_of_statuses(current: OrderStatus, target: OrderStatus) -> None:
    assert can_transition(current, target) is ((current, target) in LEGAL)


def test_finished_and_cancelled_orders_never_move() -> None:
    for target in OrderStatus:
        assert not can_transition(S.SELESAI, target)
        assert not can_transition(S.DIBATALKAN, target)


def test_a_status_never_moves_to_itself() -> None:
    assert not any(can_transition(status, status) for status in OrderStatus)
