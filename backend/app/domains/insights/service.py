"""Recommendations over the three units and for the company as a whole, their snoozes and dismissals, and the
rule settings (docs/phase-6/DESIGN.md section 5.3, docs/phase-9/DESIGN.md section 5).

* ``recommendations`` reads the facts of every rule that is on, applies the rule, and leaves out what someone
  snoozed or dismissed. At most ``MAX_PER_UNIT`` of a unit are given, the most urgent of every rule first, and
  a unit that was cut is named. The page and the scheduler share it; it changes nothing.
* A snooze lasts ``SNOOZE_DAYS``, a dismissal ``DISMISS_DAYS`` with a reason. Both hold for one rule and one
  subject, for every Owner, and end by themselves, so no problem disappears for good. A line that stands for
  several problems (``newest``) comes back after a dismissal as soon as it holds one that is newer.
* Only the Owner reads or manages them (``insights.read``, ``insights.manage``, both global).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, NotFound, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.insights import rules
from app.domains.insights.catalog import (
    COMPANY,
    RULES,
    Level,
    RuleSetting,
    checked_threshold,
    default_setting,
)
from app.domains.insights.facts import clients as client_facts
from app.domains.insights.facts import finance as finance_facts
from app.domains.insights.facts import kopi as kopi_facts
from app.domains.insights.facts import marketing as marketing_facts
from app.domains.insights.facts import privacy as privacy_facts
from app.domains.insights.facts import stock as stock_facts
from app.domains.insights.rules import Recommendation, most_urgent, ranked
from app.domains.kopi.business_day import business_date, cutoff_hour
from app.domains.kopi.records import version_conflict
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE
from app.infrastructure.models import BusinessUnit, InsightDismissal, InsightRuleSetting

MAX_PER_UNIT = 50
SNOOZE_DAYS = 7
DISMISS_DAYS = 90


class DismissKind(StrEnum):
    SNOOZE = "SNOOZE"
    DISMISS = "DISMISS"


_LASTS = {
    DismissKind.SNOOZE: timedelta(days=SNOOZE_DAYS),
    DismissKind.DISMISS: timedelta(days=DISMISS_DAYS),
}


@dataclass(frozen=True)
class Recommendations:
    items: list[Recommendation]
    truncated_units: list[uuid.UUID | None]  # had more than MAX_PER_UNIT; None: the company
    codes: Mapping[uuid.UUID | None, str]  # of the units, and ``COMPANY`` for what belongs to none


@dataclass(frozen=True)
class RuleView:
    rule: str
    unit_code: str
    level: Level
    enabled: bool
    threshold: int | None
    default: int | None
    minimum: int | None
    maximum: int | None
    version: int  # 0 while nobody changed the rule


class _Enabled:
    """The rules that are on, and the threshold of each."""

    def __init__(self, settings: Mapping[str, RuleSetting]) -> None:
        self._thresholds = {rule: setting.threshold for rule, setting in settings.items() if setting.enabled}

    def __contains__(self, rule: str) -> bool:
        return rule in self._thresholds

    def at(self, rule: str) -> int:
        threshold = self._thresholds[rule]
        if threshold is None:
            raise LookupError(f"{rule} has no threshold")
        return threshold


async def _kopi(
    session: AsyncSession, unit: uuid.UUID, today: date, enabled: _Enabled
) -> list[Recommendation]:
    found: list[Recommendation] = []
    if "KOPI_STOCK_LOW" in enabled or "KOPI_STOCK_NEGATIVE" in enabled:
        levels = await kopi_facts.stock_levels(session, unit, today)
        if "KOPI_STOCK_LOW" in enabled:
            found += rules.kopi_stock_low(levels, enabled.at("KOPI_STOCK_LOW"))
        if "KOPI_STOCK_NEGATIVE" in enabled:
            found += rules.kopi_stock_negative(levels)
    if "KOPI_THIN_MARGIN" in enabled:
        margins = await kopi_facts.channel_margins(session, unit)
        found += rules.kopi_thin_margin(margins, enabled.at("KOPI_THIN_MARGIN"))
    if "KOPI_DAY_NOT_CLOSED" in enabled:
        days = await kopi_facts.open_days(session, unit, today)
        found += rules.kopi_day_not_closed(days, enabled.at("KOPI_DAY_NOT_CLOSED"))
    if "KOPI_CASH_SHORT" in enabled:
        closes = await kopi_facts.last_closes(session, unit)
        found += rules.kopi_cash_short(closes, enabled.at("KOPI_CASH_SHORT"))
    if "KOPI_PAYOUT_LATE" in enabled:
        payouts = await kopi_facts.unpaid_payouts(session, unit, today)
        found += rules.kopi_payout_late(payouts, enabled.at("KOPI_PAYOUT_LATE"))
    if "MARKETING_POST_MISSED" in enabled:
        missed = await marketing_facts.missed_posts(session, unit, today)
        found += rules.marketing_post_missed(missed, enabled.at("MARKETING_POST_MISSED"))
    if "MARKETING_WEEK_EMPTY" in enabled:
        planned = await marketing_facts.calendar(session, unit, today)
        found += rules.marketing_week_empty(planned, enabled.at("MARKETING_WEEK_EMPTY"))
    return found


async def _clients(
    session: AsyncSession, unit: uuid.UUID, today: date, enabled: _Enabled
) -> list[Recommendation]:
    found: list[Recommendation] = []
    if "CLIENT_INVOICE_OVERDUE" in enabled:
        invoices = await client_facts.overdue_invoices(session, unit, today)
        found += rules.client_invoice_overdue(invoices, enabled.at("CLIENT_INVOICE_OVERDUE"))
    if "CLIENT_QUOTE_EXPIRING" in enabled:
        quotes = await client_facts.sent_quotes(session, unit, today)
        found += rules.client_quote_expiring(quotes, enabled.at("CLIENT_QUOTE_EXPIRING"))
    if "CLIENT_MILESTONE_OVERDUE" in enabled:
        milestones = await client_facts.late_milestones(session, unit, today)
        found += rules.client_milestone_overdue(milestones, enabled.at("CLIENT_MILESTONE_OVERDUE"))
    if "CLIENT_SLIP_MISSING" in enabled:
        slips = await client_facts.payments_without_slip(session, unit, today)
        found += rules.client_slip_missing(slips, enabled.at("CLIENT_SLIP_MISSING"))
    if "CLIENT_PAYMENT_UNVERIFIED" in enabled:
        pending = await client_facts.unverified_payments(session, unit, today)
        found += rules.client_payment_unverified(pending, enabled.at("CLIENT_PAYMENT_UNVERIFIED"))
    return found


async def _stock(
    session: AsyncSession, unit: uuid.UUID, today: date, enabled: _Enabled
) -> list[Recommendation]:
    found: list[Recommendation] = []
    if "STOCK_READY_NOT_SUBMITTED" in enabled:
        ready = await stock_facts.ready_items(session, unit, today)
        unsent = await stock_facts.unsent_submissions(session, unit, today)
        found += rules.stock_ready_not_submitted(ready, unsent, enabled.at("STOCK_READY_NOT_SUBMITTED"))
    if "STOCK_REVIEW_STALE" in enabled:
        waiting = await stock_facts.undecided_submissions(session, unit, today)
        found += rules.stock_review_stale(waiting, enabled.at("STOCK_REVIEW_STALE"))
    if "STOCK_REJECTED_OPEN" in enabled:
        rejected = await stock_facts.open_rejections(session, unit, today)
        found += rules.stock_rejected_open(rejected, enabled.at("STOCK_REJECTED_OPEN"))
    if "STOCK_BEST_SELLER" in enabled:
        least = enabled.at("STOCK_BEST_SELLER")
        found += rules.stock_best_seller(await stock_facts.top_sellers(session, unit, today, least), least)
    return found


async def _finance(
    session: AsyncSession, unit: uuid.UUID | None, code: str, today: date, enabled: _Enabled
) -> list[Recommendation]:
    """The same for every unit, and the first two for the company as well: a company without shared costs is
    nothing strange, and it has no result."""
    found: list[Recommendation] = []
    if "FINANCE_BILL_DUE" in enabled:
        bills = await finance_facts.unpaid_bills(session, unit, today)
        found += rules.finance_bill_due(bills, enabled.at("FINANCE_BILL_DUE"))
    if "FINANCE_COST_WAITING" in enabled:
        waiting = await finance_facts.waiting_costs(session, unit, today)
        found += rules.finance_cost_waiting(waiting, enabled.at("FINANCE_COST_WAITING"))
    if unit is not None and ("FINANCE_NO_COSTS" in enabled or "FINANCE_LOSS" in enabled):
        month = await finance_facts.last_month(session, unit, code, today)
        if "FINANCE_NO_COSTS" in enabled:
            found += rules.finance_no_costs(month)
        if "FINANCE_LOSS" in enabled:
            found += rules.finance_loss(month)
    return found


async def _privacy(
    session: AsyncSession, unit: uuid.UUID, today: date, enabled: _Enabled
) -> list[Recommendation]:
    if "PRIVACY_REQUEST_DUE" not in enabled:
        return []
    asked = await privacy_facts.open_requests(session, unit, today)
    return rules.privacy_request_due(asked, enabled.at("PRIVACY_REQUEST_DUE"))


_Find = Callable[[AsyncSession, uuid.UUID, date, _Enabled], Awaitable[list[Recommendation]]]
_FIND: Mapping[str, _Find] = MappingProxyType(
    {
        KOPI_UNIT_CODE: _kopi,
        CLIENT_UNIT_CODE: _clients,
        STOCK_UNIT_CODE: _stock,
    }
)


def _setting(row: InsightRuleSetting) -> RuleSetting:
    """A stored threshold outside today's bounds (they moved in a release) falls back to the default."""
    spec = RULES[row.rule]
    try:
        return RuleSetting(row.enabled, checked_threshold(row.rule, row.threshold))
    except ValidationFailed:
        return RuleSetting(row.enabled, spec.default)


async def _stored(session: AsyncSession) -> dict[str, InsightRuleSetting]:
    rows = (await session.execute(select(InsightRuleSetting))).scalars()
    return {row.rule: row for row in rows if row.rule in RULES}


class _Hidden:
    """What someone snoozed or dismissed in one unit, as of now."""

    def __init__(self) -> None:
        self._snoozed: set[tuple[str, str]] = set()
        self._dismissed: dict[tuple[str, str], date] = {}  # the last date each was seen and dismissed

    def add(self, rule: str, subject_id: str, kind: str, day: date) -> None:
        key = (rule, subject_id)
        if kind == DismissKind.SNOOZE.value:
            self._snoozed.add(key)
        else:
            self._dismissed[key] = max(day, self._dismissed.get(key, day))

    def __contains__(self, item: Recommendation) -> bool:
        key = (item.rule, item.subject_id)
        if key in self._snoozed:
            return True
        dismissed = self._dismissed.get(key)
        return dismissed is not None and (item.newest is None or item.newest <= dismissed)


async def _hidden(session: AsyncSession, unit: uuid.UUID | None, now: datetime, cutoff: int) -> _Hidden:
    rows = await session.execute(
        select(
            InsightDismissal.rule,
            InsightDismissal.subject_id,
            InsightDismissal.kind,
            InsightDismissal.created_at,
        ).where(
            InsightDismissal.business_unit_id.is_(None)
            if unit is None
            else InsightDismissal.business_unit_id == unit,
            InsightDismissal.until_at > now,
        )
    )
    hidden = _Hidden()
    for row in rows:
        hidden.add(row.rule, row.subject_id, row.kind, business_date(row.created_at, cutoff))
    return hidden


async def recommendations(
    session: AsyncSession, *, units: Mapping[str, uuid.UUID], now: datetime
) -> Recommendations:
    """What needs a person in ``units`` (by code) and in the company as a whole at ``now``. What belongs to no
    unit is only there for a session that sees every unit."""
    stored = await _stored(session)
    enabled = _Enabled(
        {rule: _setting(stored[rule]) if rule in stored else default_setting(rule) for rule in RULES}
    )
    shown: list[Recommendation] = []
    truncated: list[uuid.UUID | None] = []

    async def show(unit: uuid.UUID | None, found: list[Recommendation], cutoff: int) -> None:
        hidden = await _hidden(session, unit, now, cutoff)
        open_ = [item for item in found if item not in hidden]
        if len(open_) > MAX_PER_UNIT:
            truncated.append(unit)
        shown.extend(most_urgent(open_, MAX_PER_UNIT))

    calendar_day = business_date(now, 0)  # finance goes by the calendar in every unit
    for code, find in _FIND.items():
        if code not in units:
            continue
        unit = units[code]
        # The date of a unit: the coffee shop's day ends some hours after midnight, the others' at midnight.
        cutoff = await cutoff_hour(session, unit) if code == KOPI_UNIT_CODE else 0
        found = await find(session, unit, business_date(now, cutoff), enabled)
        found += await _finance(session, unit, code, calendar_day, enabled)
        found += await _privacy(session, unit, calendar_day, enabled)
        await show(unit, found, cutoff)
    await show(None, await _finance(session, None, COMPANY, calendar_day, enabled), 0)
    return Recommendations(
        items=ranked(shown),
        truncated_units=truncated,
        codes={None: COMPANY} | {unit: code for code, unit in units.items()},
    )


async def active_units(session: AsyncSession) -> dict[str, uuid.UUID]:
    rows = await session.execute(
        select(BusinessUnit.code, BusinessUnit.id)
        .where(BusinessUnit.is_active.is_(True), BusinessUnit.code.in_(_FIND))
        .order_by(BusinessUnit.code)
    )
    return {row.code: row.id for row in rows}


def _view(rule: str, row: InsightRuleSetting | None) -> RuleView:
    spec = RULES[rule]
    setting = default_setting(rule) if row is None else _setting(row)
    return RuleView(
        rule=rule,
        unit_code=spec.unit_code,
        level=spec.level,
        enabled=setting.enabled,
        threshold=setting.threshold,
        default=spec.default,
        minimum=spec.minimum,
        maximum=spec.maximum,
        version=0 if row is None else row.version,
    )


class InsightService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(self, uow: UnitOfWork, principal: Principal) -> Recommendations:
        await self._authorizer.require_global(
            principal, Permission.INSIGHTS_READ, action="insights.recommendation.list"
        )
        session = uow.session
        return await recommendations(session, units=await active_units(session), now=self._clock.now())

    async def dismiss(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        rule: str,
        subject_id: str,
        kind: DismissKind,
        reason: str | None,
    ) -> datetime:
        """Hide one recommendation that is shown now; until when. Anything else is ``NotFound``."""
        await self._authorizer.require_global(
            principal, Permission.INSIGHTS_MANAGE, action="insights.dismiss"
        )
        if (reason is not None) != (kind is DismissKind.DISMISS):
            code = "required" if kind is DismissKind.DISMISS else "only_when_dismissed"
            raise ValidationFailed(field_errors=[FieldError(field="reason", code=code)])
        session, now = uow.session, self._clock.now()
        shown = await recommendations(session, units=await active_units(session), now=now)
        found = next(
            (item for item in shown.items if (item.rule, item.subject_id) == (rule, subject_id)), None
        )
        if found is None:
            raise NotFound()
        row = InsightDismissal(
            id=uuid.uuid4(),
            business_unit_id=found.business_unit_id,
            rule=rule,
            subject_id=subject_id,
            kind=kind.value,
            until_at=now + _LASTS[kind],
            reason=reason,
            dismissed_by=principal.user_id,
            created_at=now,
        )
        session.add(row)
        await session.flush()
        uow.record(
            AuditEvent(
                action="insights.dismissed",
                resource_type="insight_dismissal",
                resource_id=str(row.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=found.business_unit_id,
                metadata={
                    "rule": rule,
                    "subject_id": subject_id,
                    "kind": kind.value,
                    "until": row.until_at.isoformat(),
                },
            ),
        )
        return row.until_at

    async def rules(self, uow: UnitOfWork, principal: Principal) -> builtins.list[RuleView]:
        await self._authorizer.require_global(
            principal, Permission.INSIGHTS_READ, action="insights.rule.list"
        )
        stored = await _stored(uow.session)
        return [_view(rule, stored.get(rule)) for rule in RULES]

    async def set_rule(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        rule: str,
        enabled: bool,
        threshold: int | None,
        expected_version: int,
    ) -> RuleView:
        """Switch a rule on or off and move its threshold. Saving what it already says changes nothing."""
        await self._authorizer.require_global(
            principal, Permission.INSIGHTS_MANAGE, action="insights.rule.change"
        )
        if rule not in RULES:
            raise NotFound()
        wanted = RuleSetting(enabled, checked_threshold(rule, threshold))
        session, now = uow.session, self._clock.now()
        row = await session.get(InsightRuleSetting, rule, with_for_update=True, populate_existing=True)
        if expected_version != (0 if row is None else row.version):
            raise version_conflict()
        before = default_setting(rule) if row is None else _setting(row)
        if before == wanted:
            return _view(rule, row)
        values = {
            "enabled": wanted.enabled,
            "threshold": wanted.threshold,
            "updated_by": principal.user_id,
            "updated_at": now,
        }
        if row is None:
            added = insert(InsightRuleSetting).values(rule=rule, version=1, **values)
            first = await session.execute(
                added.on_conflict_do_nothing(index_elements=["rule"]).returning(InsightRuleSetting.rule)
            )
            if first.first() is None:  # another Owner saved it a moment ago
                raise version_conflict()
        else:
            await session.execute(
                update(InsightRuleSetting)
                .where(InsightRuleSetting.rule == rule)
                .values(version=row.version + 1, **values)
            )
        row = await session.get(InsightRuleSetting, rule, populate_existing=True)
        uow.record(
            AuditEvent(
                action="insights.rule.changed",
                resource_type="insight_rule",
                resource_id=rule,
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={
                    "from": {"enabled": before.enabled, "threshold": before.threshold},
                    "to": {"enabled": wanted.enabled, "threshold": wanted.threshold},
                },
            ),
        )
        return _view(rule, row)
