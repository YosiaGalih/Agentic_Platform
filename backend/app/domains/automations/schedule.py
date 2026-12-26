"""When an automation is due. Times are Jakarta's (a fixed UTC+7); a period fires once.

A calendar schedule has a period per week or day. A period after a day close is opened by the shop closing its
day (``after_day_close``), so the calendar functions know none.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.domains.automations.registry import AfterDayClose, AutomationSpec, Weekly
from app.domains.clients.numbering import JAKARTA


@dataclass(frozen=True)
class Period:
    key: str  # 2026-W53, or 2026-12-25
    scheduled_at: datetime
    closes_at: datetime  # from here on it is too late


def latest_period(spec: AutomationSpec, now: datetime) -> Period | None:
    """The period that began last, open or over."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("a schedule needs an aware time")
    if isinstance(spec.schedule, AfterDayClose):
        return None
    step = _step(spec)
    today = now.astimezone(JAKARTA).date()
    if isinstance(spec.schedule, Weekly):
        today -= timedelta(days=(today.weekday() - spec.schedule.weekday) % 7)
    period = _period(spec, today)
    return period if period.scheduled_at <= now else _period(spec, today - step)


def next_period(spec: AutomationSpec, now: datetime) -> Period | None:
    """The period that begins next."""
    latest = latest_period(spec, now)
    if latest is None:
        return None
    return _period(spec, latest.scheduled_at.astimezone(JAKARTA).date() + _step(spec))


def due_period(spec: AutomationSpec, now: datetime, *, enabled_since: datetime) -> Period | None:
    """The period that is open now; none that began before the automation was switched on."""
    latest = latest_period(spec, now)
    if latest is None or latest.scheduled_at < enabled_since or now >= latest.closes_at:
        return None
    return latest


def after_day_close(spec: AutomationSpec, business_date: date, closed_at: datetime) -> Period:
    if not isinstance(spec.schedule, AfterDayClose):
        raise ValueError(f"{spec.key} does not wait for a day close")
    return Period(business_date.isoformat(), closed_at, closed_at + spec.schedule.window)


def _step(spec: AutomationSpec) -> timedelta:
    return timedelta(days=7 if isinstance(spec.schedule, Weekly) else 1)


def _period(spec: AutomationSpec, day: date) -> Period:
    schedule = spec.schedule
    if isinstance(schedule, AfterDayClose):
        raise ValueError(f"{spec.key} has no calendar")
    opens = datetime.combine(day, schedule.opens, JAKARTA)
    if isinstance(schedule, Weekly):
        year, week, _ = day.isocalendar()
        return Period(f"{year}-W{week:02d}", opens, opens + schedule.window)
    return Period(day.isoformat(), opens, datetime.combine(day, schedule.closes, JAKARTA))
