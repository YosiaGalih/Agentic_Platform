"""Marketplaces of a Stock Video unit (docs/phase-3/DESIGN.md sections 6 and 9).

* Every marketplace with a rule set in code is listed; one without a row is disabled (fail closed). Each
  shows its current rule set version, the date its values were checked against the official pages, and
  ``stale`` once that is more than 180 days ago: the rules may have changed and want checking again.
* ``stock.read`` lists them; ``stock.platforms.manage`` (Owner, Administrator) enables or disables one. A rule
  set that is not ``enableable`` (its official category list is unverified) cannot be enabled
  (409 ``PLATFORM_RULES_UNVERIFIED``); disabling is always allowed. Only units coded ``STOCK_VIDEO`` have
  marketplaces (409 ``NOT_A_STOCK_UNIT``).
* A change is audited (``stock.platform.enabled`` / ``.disabled``); setting the state it already has changes
  nothing and records nothing.
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.units import require_stock_unit
from app.infrastructure.models import StockPlatform

STALE_AFTER = timedelta(days=180)
RESOURCE_TYPE = "stock_platform"


@dataclass(frozen=True)
class PlatformView:
    key: PlatformKey
    enabled: bool
    enableable: bool
    rule_set_version: str
    verified_at: date
    stale: bool
    updated_by_id: uuid.UUID | None
    updated_by_name: str | None
    updated_at: datetime | None


async def enabled_platforms(session: AsyncSession, business_unit_id: uuid.UUID) -> set[PlatformKey]:
    """The unit's enabled marketplaces (a marketplace without a row is disabled)."""
    rows = await session.execute(
        select(StockPlatform.platform_key).where(
            StockPlatform.business_unit_id == business_unit_id, StockPlatform.is_enabled.is_(True)
        )
    )
    known = {key.value for key in PlatformKey}
    return {PlatformKey(key) for (key,) in rows if key in known}


class PlatformService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID
    ) -> list[PlatformView]:
        await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="stock.platform.list"
        )
        await require_stock_unit(uow.session, business_unit_id)
        rows = {
            row.platform_key: row
            for row in (
                await uow.session.execute(
                    select(StockPlatform).where(StockPlatform.business_unit_id == business_unit_id)
                )
            ).scalars()
        }
        return await self._views(uow.session, rows)

    async def set_enabled(
        self,
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID,
        key: PlatformKey,
        *,
        enabled: bool,
    ) -> PlatformView:
        await self._authorizer.units_for(
            principal, Permission.STOCK_PLATFORMS_MANAGE, business_unit_id, action="stock.platform.set"
        )
        await require_stock_unit(uow.session, business_unit_id)
        rules = RULE_SETS[key]
        if enabled and not rules.enableable:
            raise Conflict(
                "This marketplace's rules are not verified yet; it cannot be enabled.",
                code="PLATFORM_RULES_UNVERIFIED",
            )
        session = uow.session
        now = self._clock.now()
        row = await self._locked(session, business_unit_id, key)
        changed = False
        if row is None and enabled:
            # The first enabling makes the row; ON CONFLICT lets the second of two at once find it instead.
            created = (
                await session.execute(
                    insert(StockPlatform)
                    .values(
                        business_unit_id=business_unit_id,
                        platform_key=key.value,
                        is_enabled=True,
                        updated_by=principal.user_id,
                        updated_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["business_unit_id", "platform_key"])
                    .returning(StockPlatform.platform_key)
                )
            ).first()
            changed = created is not None
            row = await self._locked(session, business_unit_id, key)
        if row is not None and not changed and row.is_enabled != enabled:
            row.is_enabled = enabled
            row.updated_by = principal.user_id
            row.updated_at = now
            await session.flush()
            changed = True
        if changed:
            uow.record(
                AuditEvent(
                    action="stock.platform.enabled" if enabled else "stock.platform.disabled",
                    resource_type=RESOURCE_TYPE,
                    resource_id=key.value,
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session.id,
                    business_unit_id=business_unit_id,
                    metadata={"rule_set_version": rules.version},
                )
            )
        return (await self._views(session, {} if row is None else {key.value: row}, only=key))[0]

    @staticmethod
    async def _locked(
        session: AsyncSession, business_unit_id: uuid.UUID, key: PlatformKey
    ) -> StockPlatform | None:
        return (
            await session.execute(
                select(StockPlatform)
                .where(
                    StockPlatform.business_unit_id == business_unit_id,
                    StockPlatform.platform_key == key.value,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    async def _views(
        self, session: AsyncSession, rows: dict[str, StockPlatform], *, only: PlatformKey | None = None
    ) -> builtins.list[PlatformView]:
        names = await user_names(session, {row.updated_by for row in rows.values()})
        today = self._clock.now().date()
        views = []
        for key in PlatformKey:
            if only is not None and key is not only:
                continue
            rules = RULE_SETS[key]
            row = rows.get(key.value)
            views.append(
                PlatformView(
                    key=key,
                    enabled=bool(row and row.is_enabled),
                    enableable=rules.enableable,
                    rule_set_version=rules.version,
                    verified_at=rules.verified_at,
                    stale=today - rules.verified_at > STALE_AFTER,
                    updated_by_id=None if row is None else row.updated_by,
                    updated_by_name=None if row is None else names.get(row.updated_by, ""),
                    updated_at=None if row is None else row.updated_at,
                )
            )
        return views
