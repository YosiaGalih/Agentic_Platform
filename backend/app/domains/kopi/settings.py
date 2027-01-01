"""The settings of a Kopi unit (docs/phase-5/DESIGN.md section 5.1): the hour (WIB) before which work still
belongs to the previous business day. A unit that never saved its settings has the default (4).

Reading needs ``kopi.catalog.read`` and changing ``kopi.catalog.manage`` in the unit. Each change is audited
``kopi.settings.changed`` with the old and the new hour; saving the same hour changes and records nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, text

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import DEFAULT_CUTOFF_HOUR, MAX_CUTOFF_HOUR, business_date
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import KopiSettings

RESOURCE_TYPE = "kopi_settings"


@dataclass(frozen=True)
class SettingsView:
    business_unit_id: uuid.UUID
    day_cutoff_hour: int
    business_date: date


class KopiSettingsService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def get(self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID) -> SettingsView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.settings.get"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        row = await uow.session.get(KopiSettings, business_unit_id)
        return self._view(business_unit_id, DEFAULT_CUTOFF_HOUR if row is None else row.day_cutoff_hour)

    async def update(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, *, day_cutoff_hour: int
    ) -> SettingsView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, business_unit_id, action="kopi.settings.update"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        if isinstance(day_cutoff_hour, bool) or not 0 <= day_cutoff_hour <= MAX_CUTOFF_HOUR:
            raise ValidationFailed(field_errors=[FieldError(field="day_cutoff_hour", code="out_of_range")])
        session = uow.session
        # One change at a time per unit, so the audited old value is the one replaced.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"kopi-settings:{business_unit_id}"},
        )
        row = (
            await session.execute(
                select(KopiSettings)
                .where(KopiSettings.business_unit_id == business_unit_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        old = DEFAULT_CUTOFF_HOUR if row is None else row.day_cutoff_hour
        if old != day_cutoff_hour:
            now = self._clock.now()
            if business_date(now, old) != business_date(now, day_cutoff_hour):
                # Between midnight and the later of the two hours: the running day would become another one,
                # which may be closed already or has given out its numbers.
                raise Conflict(
                    "The business day is turning. Change the hour in the morning.", code="DAY_IS_TURNING"
                )
            if row is None:
                session.add(
                    KopiSettings(
                        business_unit_id=business_unit_id,
                        day_cutoff_hour=day_cutoff_hour,
                        updated_by=principal.user_id,
                        updated_at=now,
                        version=1,
                    )
                )
            else:
                row.day_cutoff_hour = day_cutoff_hour
                row.updated_by = principal.user_id
                row.updated_at = now
                row.version += 1
            await session.flush()
            uow.record(
                AuditEvent(
                    action="kopi.settings.changed",
                    resource_type=RESOURCE_TYPE,
                    resource_id=str(business_unit_id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session.id,
                    business_unit_id=business_unit_id,
                    metadata={"day_cutoff_hour": {"old": str(old), "new": str(day_cutoff_hour)}},
                )
            )
        return self._view(business_unit_id, day_cutoff_hour)

    def _view(self, business_unit_id: uuid.UUID, hour: int) -> SettingsView:
        return SettingsView(
            business_unit_id=business_unit_id,
            day_cutoff_hour=hour,
            business_date=business_date(self._clock.now(), hour),
        )
