"""Which dates the overview compares (docs/phase-6/DESIGN.md section 5.3)."""

from __future__ import annotations

from datetime import date

import pytest
from app.domains.insights.overview import comparison_period


@pytest.mark.parametrize(
    ("month", "today", "expected"),
    [
        # The running month: the same dates of the month before.
        ((2026, 12), (2026, 12, 24), ((2026, 12, 1), (2026, 12, 24), (2026, 11, 1), (2026, 11, 24))),
        ((2027, 1), (2027, 1, 5), ((2027, 1, 1), (2027, 1, 5), (2026, 12, 1), (2026, 12, 5))),
        # The month before is shorter: up to its last day.
        ((2027, 3), (2027, 3, 31), ((2027, 3, 1), (2027, 3, 31), (2027, 2, 1), (2027, 2, 28))),
        ((2028, 3), (2028, 3, 30), ((2028, 3, 1), (2028, 3, 30), (2028, 2, 1), (2028, 2, 29))),
        # Its last day is over: both in full, as from the next day on.
        ((2027, 2), (2027, 2, 28), ((2027, 2, 1), (2027, 2, 28), (2027, 1, 1), (2027, 1, 31))),
        # A past month: both in full.
        ((2026, 11), (2026, 12, 24), ((2026, 11, 1), (2026, 11, 30), (2026, 10, 1), (2026, 10, 31))),
        ((2027, 2), (2027, 3, 1), ((2027, 2, 1), (2027, 2, 28), (2027, 1, 1), (2027, 1, 31))),
    ],
)
def test_the_running_month_is_compared_with_the_same_dates_and_a_past_one_in_full(
    month: tuple[int, int], today: tuple[int, int, int], expected: tuple[tuple[int, int, int], ...]
) -> None:
    assert comparison_period(date(*month, 1), date(*today)) == tuple(date(*day) for day in expected)


def test_a_month_that_has_not_begun_has_no_period() -> None:
    with pytest.raises(ValueError, match="not begun"):
        comparison_period(date(2027, 1, 1), date(2026, 12, 31))
