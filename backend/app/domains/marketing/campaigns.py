"""Campaigns of KOPI BUKA TUTUP (docs/phase-8/DESIGN.md section 4): a goal, a period, what it was planned to
cost, the promo it goes with; and beside them its posts, how they did, what was spent and what was sold.

* Who reads marketing or its costs in the unit sees the campaign: Finance records costs and reads no posts.
  What it costs is shown only with ``marketing.costs.read``, posts and numbers only with ``marketing.read``,
  sales only with ``kopi.reports.read``; otherwise that part is absent, never zero.
* Sales are the figures of the Kopi report for the period up to today. They stand beside the costs and prove
  nothing: the application cannot know who bought because of a campaign, and says so on the page.
* A campaign is put away and brought back, never deleted. While it is away it does not change, but a cost that
  was forgotten can still be recorded."""

from __future__ import annotations

import enum
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, ScopeDenied, ValidationFailed
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.finance.ledger import ExpenseStatus
from app.domains.finance.limits import COST_MAX, FIRST_DAY
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.records import event, version_conflict
from app.domains.kopi.reports import period_summary
from app.domains.kopi.text import clean_name
from app.domains.kopi.units import require_kopi_unit
from app.domains.marketing.calendar import PostRow, posts_of_campaign
from app.domains.marketing.readings import Numbers, Totals, newest_of, totals_of
from app.domains.publishing.units import require_in_unit
from app.domains.publishing.views import Person
from app.infrastructure.models import Campaign, Expense, KopiChannel, KopiChannelPromo, SocialPost

RESOURCE_TYPE: Final = "campaign"
NAME_MAX: Final = 120
GOAL_MAX: Final = 300
AHEAD: Final = timedelta(days=2 * 366)
PERIOD_MAX: Final = timedelta(days=365)
LIST_LIMIT: Final = 100
_NULLABLE: Final = frozenset({"promo_id", "planned_cost"})
_READ: Final = (Permission.MARKETING_READ, Permission.MARKETING_COSTS_READ)


class Phase(enum.StrEnum):
    UPCOMING = "UPCOMING"
    RUNNING = "RUNNING"
    ENDED = "ENDED"


def phase_of(campaign: Campaign, today: date) -> Phase:
    if today < campaign.starts_on:
        return Phase.UPCOMING
    return Phase.RUNNING if today <= campaign.ends_on else Phase.ENDED


@dataclass(frozen=True)
class CampaignRow:
    campaign: Campaign
    phase: Phase
    post_count: int | None  # for who reads marketing
    planned_cost: Decimal | None  # for who may know what campaigns cost
    spent: Decimal | None
    waiting: Decimal | None  # above the limit, not decided yet, and not in what was spent


@dataclass(frozen=True)
class CampaignPage:
    items: Sequence[CampaignRow]
    truncated: bool


@dataclass(frozen=True)
class Promo:
    id: uuid.UUID
    channel_name: str
    promo_percent: int
    starts_on: date
    ends_on: date
    ended: bool


@dataclass(frozen=True)
class CampaignPost:
    row: PostRow
    numbers: Numbers | None  # of the newest reading


@dataclass(frozen=True)
class Sales:
    start: date
    end: date
    order_count: int
    net: Decimal


@dataclass(frozen=True)
class CampaignDetail:
    row: CampaignRow
    promo: Promo | None
    posts: list[CampaignPost] | None
    posts_truncated: bool
    totals: Totals | None
    sales: Sales | None
    created_by: Person
    updated_by: Person


# ---------------------------------------------------------------------- access, shared with ``costs.py``
async def campaign_units(
    principal: Principal,
    requested: uuid.UUID | None,
    *permissions: Permission,
    authorizer: Authorizer,
    action: str,
) -> frozenset[uuid.UUID]:
    """Where the person holds one of ``permissions``, narrowed to ``requested`` when given. Nowhere: an
    audited 403, the same for every id."""
    held: frozenset[uuid.UUID] = frozenset().union(
        *(principal.business_units_with(permission) for permission in permissions)
    )
    if not held:
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=permissions[0],
        )
    if requested is None:
        return held
    if requested not in held:
        raise await authorizer.deny(
            principal, action=action, reason="scope_denied", error=ScopeDenied(), business_unit_id=requested
        )
    return frozenset({requested})


async def visible_campaign(
    session: AsyncSession,
    principal: Principal,
    campaign_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Campaign:
    units = await campaign_units(principal, None, *_READ, authorizer=authorizer, action=action)
    statement = select(Campaign).where(Campaign.id == campaign_id, Campaign.business_unit_id.in_(units))
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    campaign: Campaign | None = await session.scalar(statement)
    if campaign is None:
        raise NotFound()
    return campaign


@dataclass(frozen=True)
class Costs:
    spent: Decimal = Decimal(0)
    waiting: Decimal = Decimal(0)


async def costs_of(session: AsyncSession, campaign_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Costs]:
    """What is booked, and what waits for a decision. What was taken back is below zero, so one sum is what is
    left."""

    def total(status: ExpenseStatus) -> ColumnElement[Decimal]:
        return func.coalesce(func.sum(Expense.amount).filter(Expense.status == status.value), 0)

    rows = await session.execute(
        select(Expense.campaign_id, total(ExpenseStatus.BOOKED), total(ExpenseStatus.WAITING))
        .where(Expense.campaign_id.in_(campaign_ids))
        .group_by(Expense.campaign_id)
    )
    found = {id_: Costs(spent, waiting) for id_, spent, waiting in rows if id_ is not None}
    return {id_: found.get(id_, Costs()) for id_ in campaign_ids}


# ---------------------------------------------------------------------- what a person writes
def _clean(name: str, value: Any) -> Any:
    if name == "name":
        return clean_name(value, field=name, max_length=NAME_MAX)
    if name == "goal":
        return clean_name(value, field=name, max_length=GOAL_MAX)
    if name == "planned_cost" and value > COST_MAX:
        raise ValidationFailed(field_errors=[FieldError(field=name, code="OUT_OF_RANGE")])
    return value


def clean_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    refused: list[FieldError] = []
    for name, value in values.items():
        if value is None:
            if name not in _NULLABLE:
                refused.append(FieldError(field=name, code="null_not_allowed"))
            cleaned[name] = None
            continue
        try:
            cleaned[name] = _clean(name, value)
        except ValidationFailed as error:
            refused += error.field_errors or []
    if refused:
        raise ValidationFailed(field_errors=refused)
    return cleaned


def check_days(starts_on: date, ends_on: date, today: date) -> None:
    if not FIRST_DAY <= starts_on <= today + AHEAD:
        raise ValidationFailed(field_errors=[FieldError(field="starts_on", code="OUT_OF_RANGE")])
    if not timedelta(0) <= ends_on - starts_on <= PERIOD_MAX:
        raise ValidationFailed(field_errors=[FieldError(field="ends_on", code="OUT_OF_RANGE")])


class CampaignService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    # ------------------------------------------------------------------ reading
    async def list(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID | None, archived: bool
    ) -> CampaignPage:
        """The last to start first."""
        session = uow.session
        units = await campaign_units(
            principal,
            business_unit_id,
            *_READ,
            authorizer=self._authorizer,
            action="marketing.campaign.list",
        )
        away = Campaign.archived_at.is_not(None) if archived else Campaign.archived_at.is_(None)
        found = (
            await session.scalars(
                select(Campaign)
                .where(Campaign.business_unit_id.in_(units), away)
                .order_by(Campaign.starts_on.desc(), Campaign.created_at.desc(), Campaign.id)
                .limit(LIST_LIMIT + 1)
            )
        ).all()
        return CampaignPage(
            items=await self._rows(session, principal, found[:LIST_LIMIT]), truncated=len(found) > LIST_LIMIT
        )

    async def get(self, uow: UnitOfWork, principal: Principal, campaign_id: uuid.UUID) -> CampaignDetail:
        campaign = await visible_campaign(
            uow.session,
            principal,
            campaign_id,
            authorizer=self._authorizer,
            action="marketing.campaign.get",
        )
        return await self._detail(uow.session, principal, campaign)

    # ------------------------------------------------------------------ writing
    async def create(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, fields: Mapping[str, Any]
    ) -> CampaignDetail:
        session, now = uow.session, self._clock.now()
        await self._authorizer.units_for(
            principal, Permission.MARKETING_EDIT, business_unit_id, action="marketing.campaign.create"
        )
        await require_kopi_unit(session, business_unit_id)
        cleaned = clean_fields(fields)
        check_days(cleaned["starts_on"], cleaned["ends_on"], jakarta_today(self._clock))
        await self._require_promo(session, business_unit_id, cleaned.get("promo_id"))
        campaign = Campaign(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            currency_code="IDR",
            archived_at=None,
            created_by=principal.user_id,
            updated_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
            **{"promo_id": None, "planned_cost": None} | cleaned,
        )
        session.add(campaign)
        await session.flush()
        self._record(uow, principal, campaign, "created")
        return await self._detail(session, principal, campaign)

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        campaign_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> CampaignDetail:
        """Changes the fields that were sent, and no others."""
        session = uow.session
        campaign = await self._changeable(
            session, principal, campaign_id, expected_version, "marketing.campaign.update"
        )
        if not changes:
            raise ValidationFailed(field_errors=[FieldError(field="body", code="no_changes")])
        if campaign.archived_at is not None:
            raise Conflict("This campaign was put away. Bring it back first.", code="CAMPAIGN_ARCHIVED")
        cleaned = clean_fields(changes)
        if {"starts_on", "ends_on"} & set(cleaned):
            check_days(
                cleaned.get("starts_on", campaign.starts_on),
                cleaned.get("ends_on", campaign.ends_on),
                jakarta_today(self._clock),
            )
        if cleaned.get("promo_id") != campaign.promo_id:
            await self._require_promo(session, campaign.business_unit_id, cleaned.get("promo_id"))
        changed = sorted(name for name, value in cleaned.items() if getattr(campaign, name) != value)
        if changed:
            for name in changed:
                setattr(campaign, name, cleaned[name])
            await self._changed(uow, principal, campaign, "updated", changed=changed)
        return await self._detail(session, principal, campaign)

    async def archive(
        self, uow: UnitOfWork, principal: Principal, campaign_id: uuid.UUID, *, expected_version: int
    ) -> CampaignDetail:
        campaign = await self._changeable(
            uow.session, principal, campaign_id, expected_version, "marketing.campaign.archive"
        )
        if campaign.archived_at is not None:
            raise Conflict("This campaign was put away already.", code="CAMPAIGN_ARCHIVED")
        campaign.archived_at = self._clock.now()
        await self._changed(uow, principal, campaign, "archived")
        return await self._detail(uow.session, principal, campaign)

    async def restore(
        self, uow: UnitOfWork, principal: Principal, campaign_id: uuid.UUID, *, expected_version: int
    ) -> CampaignDetail:
        campaign = await self._changeable(
            uow.session, principal, campaign_id, expected_version, "marketing.campaign.restore"
        )
        if campaign.archived_at is None:
            raise Conflict("This campaign was not put away.", code="CAMPAIGN_NOT_ARCHIVED")
        campaign.archived_at = None
        await self._changed(uow, principal, campaign, "restored")
        return await self._detail(uow.session, principal, campaign)

    # ------------------------------------------------------------------ helpers
    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        campaign_id: uuid.UUID,
        expected_version: int,
        action: str,
    ) -> Campaign:
        campaign = await visible_campaign(
            session, principal, campaign_id, authorizer=self._authorizer, action=action, for_update=True
        )
        await require_in_unit(
            principal,
            campaign,
            Permission.MARKETING_EDIT,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if campaign.version != expected_version:
            raise version_conflict()
        return campaign

    async def _require_promo(
        self, session: AsyncSession, unit: uuid.UUID, promo_id: uuid.UUID | None
    ) -> None:
        if promo_id is None:
            return
        found = await session.scalar(
            select(KopiChannelPromo.id).where(
                KopiChannelPromo.id == promo_id, KopiChannelPromo.business_unit_id == unit
            )
        )
        if found is None:
            raise ValidationFailed(field_errors=[FieldError(field="promo_id", code="NOT_FOUND")])

    def _record(
        self, uow: UnitOfWork, principal: Principal, campaign: Campaign, step: str, **metadata: Any
    ) -> None:
        uow.record(
            event(
                principal,
                action=f"marketing.campaign.{step}",
                resource_type=RESOURCE_TYPE,
                resource_id=campaign.id,
                business_unit_id=campaign.business_unit_id,
                metadata={"version": campaign.version} | metadata,
            )
        )

    async def _changed(
        self, uow: UnitOfWork, principal: Principal, campaign: Campaign, step: str, **metadata: Any
    ) -> None:
        campaign.version += 1
        campaign.updated_by = principal.user_id
        campaign.updated_at = self._clock.now()
        await uow.session.flush()
        self._record(uow, principal, campaign, step, **metadata)

    async def _rows(
        self, session: AsyncSession, principal: Principal, campaigns: Collection[Campaign]
    ) -> Sequence[CampaignRow]:
        ids, today = [campaign.id for campaign in campaigns], jakarta_today(self._clock)
        costs = await costs_of(session, ids)
        counted = await session.execute(
            select(SocialPost.campaign_id, func.count())
            .where(SocialPost.campaign_id.in_(ids), SocialPost.discarded_at.is_(None))
            .group_by(SocialPost.campaign_id)
        )
        posts: dict[uuid.UUID | None, int] = dict(counted.all())
        rows = []
        for campaign in campaigns:
            unit = campaign.business_unit_id
            sees_posts = principal.can_in_business_unit(Permission.MARKETING_READ, unit)
            sees_costs = principal.can_in_business_unit(Permission.MARKETING_COSTS_READ, unit)
            rows.append(
                CampaignRow(
                    campaign=campaign,
                    phase=phase_of(campaign, today),
                    post_count=posts.get(campaign.id, 0) if sees_posts else None,
                    planned_cost=campaign.planned_cost if sees_costs else None,
                    spent=costs[campaign.id].spent if sees_costs else None,
                    waiting=costs[campaign.id].waiting if sees_costs else None,
                )
            )
        return rows

    async def _detail(
        self, session: AsyncSession, principal: Principal, campaign: Campaign
    ) -> CampaignDetail:
        [row] = await self._rows(session, principal, [campaign])
        names = await user_names(session, {campaign.created_by, campaign.updated_by})
        posts, truncated, totals = None, False, None
        if row.post_count is not None:
            found, truncated = await posts_of_campaign(session, campaign.id, self._clock.now())
            numbers = await newest_of(session, [one.post.id for one in found])
            posts = [CampaignPost(one, numbers.get(one.post.id)) for one in found]
            totals = await totals_of(session, campaign.id)
        return CampaignDetail(
            row=row,
            promo=await self._promo(session, campaign),
            posts=posts,
            posts_truncated=truncated,
            totals=totals,
            sales=await self._sales(session, principal, campaign),
            created_by=Person(campaign.created_by, names.get(campaign.created_by, "")),
            updated_by=Person(campaign.updated_by, names.get(campaign.updated_by, "")),
        )

    async def _promo(self, session: AsyncSession, campaign: Campaign) -> Promo | None:
        if campaign.promo_id is None:
            return None
        promo, channel_name = (
            await session.execute(
                select(KopiChannelPromo, KopiChannel.name)
                .join(KopiChannel, KopiChannel.id == KopiChannelPromo.channel_id)
                .where(KopiChannelPromo.id == campaign.promo_id)
            )
        ).one()
        return Promo(
            id=promo.id,
            channel_name=channel_name,
            promo_percent=promo.promo_percent,
            starts_on=promo.starts_on,
            ends_on=promo.ends_on,
            ended=promo.status == "ENDED" or promo.ends_on < jakarta_today(self._clock),
        )

    async def _sales(self, session: AsyncSession, principal: Principal, campaign: Campaign) -> Sales | None:
        """None before the first day, and for who does not read the Kopi report."""
        unit = campaign.business_unit_id
        if not principal.can_in_business_unit(Permission.KOPI_REPORTS_READ, unit):
            return None
        last = min(campaign.ends_on, await current_business_date(session, unit, self._clock))
        if last < campaign.starts_on:
            return None
        summary = await period_summary(session, unit, campaign.starts_on, last)
        return Sales(campaign.starts_on, last, summary.order_count, summary.figures.net)
