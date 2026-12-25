"""The refund state machine of KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 5.5; IMPLEMENTATION_PLAN.md
Task 10): every pair of statuses, legal or not."""

from __future__ import annotations

import itertools

import pytest
from app.domains.kopi.refund_status import RefundStatus, can_transition

S = RefundStatus
LEGAL = {
    (S.REQUESTED, S.APPROVED),
    (S.REQUESTED, S.REJECTED),
    (S.REQUESTED, S.CANCELLED),
    (S.APPROVED, S.COMPLETED),
    (S.APPROVED, S.CANCELLED),
}


def test_the_statuses_are_the_five_of_the_design() -> None:
    assert [status.value for status in RefundStatus] == [
        "REQUESTED",
        "APPROVED",
        "REJECTED",
        "COMPLETED",
        "CANCELLED",
    ]


@pytest.mark.parametrize(("current", "target"), list(itertools.product(RefundStatus, RefundStatus)))
def test_every_pair_of_statuses(current: RefundStatus, target: RefundStatus) -> None:
    assert can_transition(current, target) is ((current, target) in LEGAL)


def test_decided_and_finished_refunds_never_move_back() -> None:
    for final in (S.REJECTED, S.COMPLETED, S.CANCELLED):
        assert not any(can_transition(final, target) for target in RefundStatus)


def test_the_money_leaves_only_after_an_approval() -> None:
    assert [current for current in RefundStatus if can_transition(current, S.COMPLETED)] == [S.APPROVED]
