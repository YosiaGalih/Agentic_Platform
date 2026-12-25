"""The refund state machine of KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 5.5).

A refund is asked for (``REQUESTED``), then approved or rejected by the Owner before any money leaves; an
approved refund is paid out by hand and recorded (``COMPLETED``). A request, or an approval that was not paid
out after all, is cancelled. Rejected, completed and cancelled refunds never move again. Migration 0007 holds
the same pairs in its guard trigger and in the transition check (``REFUND_MOVES``).
"""

from __future__ import annotations

from enum import StrEnum


class RefundStatus(StrEnum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


# The refunds that hold part of the money received: no new refund or payment reversal may take it.
RESERVING = frozenset({RefundStatus.REQUESTED, RefundStatus.APPROVED, RefundStatus.COMPLETED})

_MOVES: dict[RefundStatus, frozenset[RefundStatus]] = {
    RefundStatus.REQUESTED: frozenset({RefundStatus.APPROVED, RefundStatus.REJECTED, RefundStatus.CANCELLED}),
    RefundStatus.APPROVED: frozenset({RefundStatus.COMPLETED, RefundStatus.CANCELLED}),
    RefundStatus.REJECTED: frozenset(),
    RefundStatus.COMPLETED: frozenset(),
    RefundStatus.CANCELLED: frozenset(),
}


def can_transition(current: RefundStatus, target: RefundStatus) -> bool:
    return target in _MOVES[current]
