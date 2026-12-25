"""The business day of KOPI BUKA TUTUP (docs/phase-5/IMPLEMENTATION_PLAN.md, Global Constraints): WIB (a fixed
UTC+7) minus the unit's cut-off hour, so a sale at 01.30 still belongs to the evening before."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from app.domains.kopi.business_day import DEFAULT_CUTOFF_HOUR, business_date


@pytest.mark.parametrize(
    ("now", "day"),
    [
        (datetime(2026, 12, 23, 18, 30, tzinfo=UTC), date(2026, 12, 23)),  # 01.30 WIB on the 24th
        (datetime(2026, 12, 23, 20, 59, 59, tzinfo=UTC), date(2026, 12, 23)),
        (datetime(2026, 12, 23, 21, 0, tzinfo=UTC), date(2026, 12, 24)),  # 04.00 WIB starts the 24th
        (datetime(2026, 12, 23, 3, 0, tzinfo=UTC), date(2026, 12, 23)),  # 10.00 WIB
    ],
)
def test_business_date_with_the_default_cutoff(now: datetime, day: date) -> None:
    assert DEFAULT_CUTOFF_HOUR == 4
    assert business_date(now, DEFAULT_CUTOFF_HOUR) == day


def test_business_date_with_no_cutoff_is_the_wib_date() -> None:
    assert business_date(datetime(2026, 12, 23, 17, 0, tzinfo=UTC), 0) == date(2026, 12, 24)
    assert business_date(datetime(2026, 12, 23, 16, 59, 59, tzinfo=UTC), 0) == date(2026, 12, 23)


@pytest.mark.parametrize("hour", [-1, 7, 24])
def test_the_cutoff_is_zero_to_six(hour: int) -> None:
    with pytest.raises(ValueError, match="cut-off hour"):
        business_date(datetime(2026, 12, 23, 12, 0, tzinfo=UTC), hour)


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="aware time"):
        business_date(datetime(2026, 12, 23, 12, 0), 4)  # noqa: DTZ001 - the refusal is the point
