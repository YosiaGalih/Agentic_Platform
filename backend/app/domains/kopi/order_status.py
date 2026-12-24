"""The order state machine of KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 5.3).

``DRAFT`` and ``MENUNGGU_DISKON`` (a discount above the policy waits for another person) are drafts: their
lines change, and either can be confirmed or cancelled. A confirmed order is finished (``SELESAI``) or
cancelled; a finished or cancelled order never moves again (a refund corrects a finished one). Migration 0007
holds the same pairs in its guard trigger (``ORDER_MOVES``).
"""

from __future__ import annotations

from enum import StrEnum


class OrderStatus(StrEnum):
    DRAFT = "DRAFT"
    MENUNGGU_DISKON = "MENUNGGU_DISKON"
    DIKONFIRMASI = "DIKONFIRMASI"
    SELESAI = "SELESAI"
    DIBATALKAN = "DIBATALKAN"


DRAFT_STATUSES = frozenset({OrderStatus.DRAFT, OrderStatus.MENUNGGU_DISKON})

_MOVES: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.DRAFT: frozenset(
        {OrderStatus.MENUNGGU_DISKON, OrderStatus.DIKONFIRMASI, OrderStatus.DIBATALKAN}
    ),
    OrderStatus.MENUNGGU_DISKON: frozenset(
        {OrderStatus.DRAFT, OrderStatus.DIKONFIRMASI, OrderStatus.DIBATALKAN}
    ),
    OrderStatus.DIKONFIRMASI: frozenset({OrderStatus.SELESAI, OrderStatus.DIBATALKAN}),
    OrderStatus.SELESAI: frozenset(),
    OrderStatus.DIBATALKAN: frozenset(),
}


def can_transition(current: OrderStatus, target: OrderStatus) -> bool:
    return target in _MOVES[current]
