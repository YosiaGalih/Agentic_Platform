"""When an automation is due, in Jakarta time (docs/phase-6/DESIGN.md section 5.4)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from app.domains.automations.registry import AUTOMATIONS
from app.domains.automations.schedule import (
    Period,
    after_day_close,
    due_period,
    latest_period,
    next_period,
)

WEEKLY = AUTOMATIONS["stock_weekly_ideas"]
MORNING = AUTOMATIONS["morning_recommendations"]
SUMMARY = AUTOMATIONS["kopi_daily_summary"]
LONG_AGO = datetime(2024, 1, 1, tzinfo=UTC)


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_weekly_ideas_open_monday_eight_wib_for_twenty_four_hours() -> None:
    monday = Period("2026-W53", at("2026-12-28T01:00:00+00:00"), at("2026-12-29T01:00:00+00:00"))
    assert due_period(WEEKLY, at("2026-12-28T00:59:59+00:00"), enabled_since=LONG_AGO) is None
    assert due_period(WEEKLY, at("2026-12-28T01:00:00+00:00"), enabled_since=LONG_AGO) == monday
    assert due_period(WEEKLY, at("2026-12-29T00:59:59+00:00"), enabled_since=LONG_AGO) == monday
    assert due_period(WEEKLY, at("2026-12-29T01:00:00+00:00"), enabled_since=LONG_AGO) is None


@pytest.mark.parametrize(
    ("moment", "key"),
    [
        ("2026-12-28T08:00:00+07:00", "2026-W53"),
        ("2027-01-04T08:00:00+07:00", "2027-W01"),
        ("2024-12-30T08:00:00+07:00", "2025-W01"),
    ],
)
def test_the_iso_week_is_right_around_new_year(moment: str, key: str) -> None:
    due = due_period(WEEKLY, at(moment), enabled_since=LONG_AGO)
    assert due is not None
    assert due.key == key


def test_morning_opens_seven_to_noon_wib() -> None:
    today = Period("2026-12-25", at("2026-12-25T00:00:00+00:00"), at("2026-12-25T05:00:00+00:00"))
    assert due_period(MORNING, at("2026-12-24T23:59:59+00:00"), enabled_since=LONG_AGO) is None
    assert due_period(MORNING, at("2026-12-25T00:00:00+00:00"), enabled_since=LONG_AGO) == today
    assert due_period(MORNING, at("2026-12-25T04:59:59+00:00"), enabled_since=LONG_AGO) == today
    assert due_period(MORNING, at("2026-12-25T05:00:00+00:00"), enabled_since=LONG_AGO) is None


def test_enabling_after_the_schedule_does_not_fire_for_the_past() -> None:
    """Also when the window is still open: what is switched on at ten starts tomorrow."""
    ten = at("2026-12-25T10:00:00+07:00")
    assert due_period(MORNING, ten, enabled_since=ten) is None
    assert due_period(MORNING, ten + timedelta(hours=21), enabled_since=ten) is not None
    assert due_period(MORNING, ten, enabled_since=at("2026-12-25T07:00:00+07:00")) is not None


def test_the_latest_period_is_known_after_it_closed() -> None:
    """So that a schedule the application slept through is recorded as missed."""
    sunday = at("2027-01-03T23:00:00+07:00")
    weekly, morning = latest_period(WEEKLY, sunday), latest_period(MORNING, sunday)
    assert weekly is not None
    assert morning is not None
    assert (weekly.key, morning.key) == ("2026-W53", "2027-01-03")
    assert weekly.closes_at < sunday


def test_the_next_period_is_the_one_not_begun() -> None:
    before, after = at("2026-12-28T07:59:59+07:00"), at("2026-12-28T08:00:00+07:00")
    first, second = next_period(WEEKLY, before), next_period(WEEKLY, after)
    assert first is not None
    assert second is not None
    assert (first.key, second.key) == ("2026-W53", "2027-W01")
    morning = next_period(MORNING, at("2026-12-31T07:00:00+07:00"))
    assert morning is not None
    assert morning.scheduled_at == at("2027-01-01T07:00:00+07:00")


def test_a_day_close_opens_its_own_period_for_three_days() -> None:
    closed_at = at("2026-12-26T01:30:00+07:00")
    period = after_day_close(SUMMARY, date(2026, 12, 25), closed_at)
    assert period == Period("2026-12-25", closed_at, closed_at + timedelta(days=3))
    # Nothing in the calendar says when a shop closes its day.
    assert due_period(SUMMARY, closed_at, enabled_since=LONG_AGO) is None
    assert latest_period(SUMMARY, closed_at) is None
    assert next_period(SUMMARY, closed_at) is None
    with pytest.raises(ValueError, match="day close"):
        after_day_close(MORNING, date(2026, 12, 25), closed_at)


def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        latest_period(MORNING, datetime(2026, 12, 25, 7))  # noqa: DTZ001
