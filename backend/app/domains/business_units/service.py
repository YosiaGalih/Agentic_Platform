"""Business units visible to a principal."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select

from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.infrastructure.models import BusinessUnit


@dataclass(frozen=True)
class BusinessUnitView:
    id: uuid.UUID
    code: str
    name: str
    currency_code: str


async def units_by_id(uow: UnitOfWork, ids: frozenset[uuid.UUID]) -> dict[uuid.UUID, BusinessUnitView]:
    if not ids:
        return {}
    rows = (
        (
            await uow.session.execute(
                select(BusinessUnit).where(BusinessUnit.id.in_(ids)).order_by(BusinessUnit.code)
            )
        )
        .scalars()
        .all()
    )
    return {
        row.id: BusinessUnitView(id=row.id, code=row.code, name=row.name, currency_code=row.currency_code)
        for row in rows
    }


async def visible_units(uow: UnitOfWork, principal: Principal) -> list[BusinessUnitView]:
    units = await units_by_id(uow, principal.visible_business_unit_ids)
    return sorted(units.values(), key=lambda u: u.code)
