"""The quote state machine (docs/phase-4/DESIGN.md section 5.3; plan Task 5)."""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime

import pytest
from app.core.errors import Conflict
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.quote_status import (
    NEW_VERSION_FROM,
    QUOTE_TRANSITIONS,
    QuoteStatus,
    is_expired,
    require_new_version,
    require_quote_transition,
    shown_status,
)

S = QuoteStatus
LEGAL = {
    (S.DRAFT, S.PENDING_APPROVAL),
    (S.DRAFT, S.WITHDRAWN),
    (S.PENDING_APPROVAL, S.APPROVED),
    (S.PENDING_APPROVAL, S.REJECTED),
    (S.PENDING_APPROVAL, S.WITHDRAWN),
    (S.APPROVED, S.SENT),
    (S.APPROVED, S.WITHDRAWN),
    (S.SENT, S.ACCEPTED),
    (S.SENT, S.DECLINED),
}


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.parametrize(("current", "target"), sorted(LEGAL))
def test_every_legal_move_passes(current: QuoteStatus, target: QuoteStatus) -> None:
    require_quote_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"), sorted(set(itertools.product(QuoteStatus, QuoteStatus)) - LEGAL)
)
def test_every_other_move_is_refused(current: QuoteStatus, target: QuoteStatus) -> None:
    with pytest.raises(Conflict) as refused:
        require_quote_transition(current, target)
    assert refused.value.code == "INVALID_QUOTE_TRANSITION"


def test_the_table_is_the_legal_set() -> None:
    assert {(a, b) for a, targets in QUOTE_TRANSITIONS.items() for b in targets} == LEGAL
    for final in (S.ACCEPTED, S.WITHDRAWN, S.DECLINED, S.REJECTED):
        assert QUOTE_TRANSITIONS[final] == frozenset()


@pytest.mark.parametrize("status", list(QuoteStatus))
def test_a_new_version_starts_from_a_submitted_open_or_answered_quote(status: QuoteStatus) -> None:
    allowed = {S.PENDING_APPROVAL, S.APPROVED, S.SENT, S.REJECTED, S.DECLINED}
    assert (status in NEW_VERSION_FROM) is (status in allowed)
    if status in allowed:
        require_new_version(status)
    else:
        with pytest.raises(Conflict) as refused:
            require_new_version(status)
        assert refused.value.code == "INVALID_QUOTE_TRANSITION"


@pytest.mark.parametrize(
    ("status", "valid_until", "today", "expired"),
    [
        (S.SENT, date(2026, 12, 31), date(2026, 12, 31), False),  # the last valid day
        (S.SENT, date(2026, 12, 31), date(2027, 1, 1), True),
        (S.APPROVED, date(2026, 12, 31), date(2027, 1, 1), True),
        (S.DRAFT, date(2026, 12, 31), date(2027, 1, 1), True),
        (S.ACCEPTED, date(2026, 12, 31), date(2027, 6, 1), False),  # accepted in time: stays accepted
    ],
)
def test_expiry_is_a_date_comparison(
    status: QuoteStatus, valid_until: date, today: date, expired: bool
) -> None:
    assert is_expired(status, valid_until, today) is expired


@pytest.mark.parametrize(
    ("now", "expired"),
    [
        (datetime(2026, 12, 31, 16, 30, tzinfo=UTC), False),  # 23.30 WIB on the last valid day
        (datetime(2026, 12, 31, 17, 30, tzinfo=UTC), True),  # 00.30 WIB on 1 January
    ],
)
def test_expiry_uses_the_jakarta_date(now: datetime, expired: bool) -> None:
    today = jakarta_today(FixedClock(now))
    assert is_expired(S.SENT, date(2026, 12, 31), today) is expired


@pytest.mark.parametrize(
    ("status", "shown"),
    [
        (S.DRAFT, "EXPIRED"),
        (S.PENDING_APPROVAL, "EXPIRED"),
        (S.APPROVED, "EXPIRED"),
        (S.SENT, "EXPIRED"),
        (S.ACCEPTED, "ACCEPTED"),
        (S.DECLINED, "DECLINED"),
        (S.REJECTED, "REJECTED"),
        (S.WITHDRAWN, "WITHDRAWN"),
    ],
)
def test_an_expired_open_quote_is_shown_as_expired(status: QuoteStatus, shown: str) -> None:
    assert shown_status(status, date(2026, 12, 31), date(2027, 1, 1)) == shown
    assert shown_status(status, date(2026, 12, 31), date(2026, 12, 31)) == status.value
