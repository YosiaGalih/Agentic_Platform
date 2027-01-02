"""Which units publish, and with which permissions (docs/phase-8/DESIGN.md section 5).

Stock Video keeps ``stock.read`` and ``stock.edit``; KOPI BUKA TUTUP has ``marketing.read`` and
``marketing.edit``. A permission counts only in its own unit: ``marketing.edit`` granted in the Stock unit
opens nothing there. Client Services publishes nothing. Otherwise the rules of ``stock/units.py``:

* Without either read permission anywhere the request is an audited 403, the same for every id. Otherwise a
  missing record and another unit's record are the same ``NotFound``.
* Acting on a visible record needs the action's permission in its unit, or it is an audited 403.
* A record that will change is locked ``FOR NO KEY UPDATE``."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound, PermissionDenied, ScopeDenied
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE, StockRow
from app.infrastructure.models import BusinessUnit


@dataclass(frozen=True)
class UnitRules:
    read: Permission
    edit: Permission


PUBLISHING_UNITS: Final[Mapping[str, UnitRules]] = MappingProxyType(
    {
        STOCK_UNIT_CODE: UnitRules(Permission.STOCK_READ, Permission.STOCK_EDIT),
        KOPI_UNIT_CODE: UnitRules(Permission.MARKETING_READ, Permission.MARKETING_EDIT),
    }
)


async def unit_code(session: AsyncSession, business_unit_id: uuid.UUID) -> str | None:
    code: str | None = await session.scalar(
        select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id)
    )
    return code


async def rules_of(session: AsyncSession, business_unit_id: uuid.UUID) -> UnitRules:
    """The permissions of a unit that publishes. Records of the others do not exist here."""
    rules = PUBLISHING_UNITS.get(await unit_code(session, business_unit_id) or "")
    if rules is None:
        raise NotFound()
    return rules


async def _own_units(session: AsyncSession, held: Mapping[str, frozenset[uuid.UUID]]) -> frozenset[uuid.UUID]:
    """Of the units where the person holds a unit kind's permission, those that are of that kind."""
    rows = await session.execute(
        select(BusinessUnit.id, BusinessUnit.code).where(
            BusinessUnit.id.in_(frozenset().union(*held.values()))
        )
    )
    return frozenset(id_ for id_, code in rows if id_ in held.get(code, ()))


async def require_writable_unit(
    session: AsyncSession,
    principal: Principal,
    business_unit_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
) -> None:
    """The person may write a new post in this unit. A unit that does not publish, or does not exist, is
    outside everybody's scope."""
    held = {code: principal.business_units_with(rules.edit) for code, rules in PUBLISHING_UNITS.items()}
    writable = await _own_units(session, held)
    if business_unit_id in writable:
        return
    rules = PUBLISHING_UNITS.get(await unit_code(session, business_unit_id) or "")
    raise await authorizer.deny(
        principal,
        action=action,
        reason="scope_denied" if writable else "permission_denied",
        error=ScopeDenied() if writable else PermissionDenied(),
        permission=Permission.MARKETING_EDIT if rules is None else rules.edit,
        business_unit_id=business_unit_id,
    )


async def readable_units(
    session: AsyncSession,
    principal: Principal,
    requested: uuid.UUID | None,
    *,
    authorizer: Authorizer,
    action: str,
) -> frozenset[uuid.UUID]:
    """The units whose posts and publications the person may read, narrowed to ``requested`` when given."""
    held = {code: principal.business_units_with(rules.read) for code, rules in PUBLISHING_UNITS.items()}
    if not any(held.values()):
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=Permission.MARKETING_READ,
        )
    readable = await _own_units(session, held)
    if requested is None:
        return readable
    if requested not in readable:
        raise await authorizer.deny(
            principal,
            action=action,
            reason="scope_denied",
            error=ScopeDenied(),
            business_unit_id=requested,
        )
    return frozenset({requested})


class UnitRow(Protocol):
    """A record of a unit, or of the whole company, which nobody holds by a role in one unit."""

    @property
    def id(self) -> uuid.UUID: ...

    @property
    def business_unit_id(self) -> uuid.UUID | None: ...


async def visible_row[Row: StockRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    row_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Row:
    readable = await readable_units(session, principal, None, authorizer=authorizer, action=action)
    entity: Any = model
    statement = select(entity).where(entity.id == row_id, entity.business_unit_id.in_(readable))
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    row: Row | None = (await session.execute(statement)).scalar_one_or_none()
    if row is None:
        raise NotFound()
    return row


async def require_in_unit(
    principal: Principal,
    row: UnitRow,
    *permissions: Permission,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> None:
    """One of ``permissions`` in the unit of the record; the first is the one a denial names."""
    unit = row.business_unit_id
    if unit is None or not any(principal.can_in_business_unit(held, unit) for held in permissions):
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=permissions[0],
            business_unit_id=unit,
            resource_type=resource_type,
            resource_id=str(row.id),
        )


async def changeable_row[Row: StockRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    row_id: uuid.UUID,
    permission: Permission | None = None,
    *,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> Row:
    """The record, locked, when the person may read it and holds ``permission`` in its unit (by default the
    unit's own edit permission)."""
    row = await visible_row(
        session, principal, model, row_id, authorizer=authorizer, action=action, for_update=True
    )
    needed = permission or (await rules_of(session, row.business_unit_id)).edit
    await require_in_unit(
        principal, row, needed, resource_type=resource_type, authorizer=authorizer, action=action
    )
    return row
