"""Access to Kopi records, shared by every Kopi service (docs/phase-5/DESIGN.md sections 9 and 11).

The rules of ``clients/units.py``, which this module calls:
* Kopi data lives only in units coded ``KOPI_RETAIL``: creating anything elsewhere is a 409
  ``NOT_A_KOPI_UNIT``.
* Reading a record needs its read permission in the record's unit; a missing record and another unit's record
  are the same ``NotFound``, and a principal without the permission anywhere gets an audited 403.
* Acting on a visible record needs the action's own permission in its unit, or it is an audited 403.
* A record that will change is locked ``FOR NO KEY UPDATE``. Every Kopi caller names the read permission.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.domains.clients import units as generic
from app.domains.clients.units import ClientRow as KopiRow
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import BusinessUnit

KOPI_UNIT_CODE = "KOPI_RETAIL"

__all__ = ["KOPI_UNIT_CODE", "KopiRow", "changeable", "require_kopi_unit", "require_permission", "visible"]


async def require_kopi_unit(session: AsyncSession, business_unit_id: uuid.UUID) -> None:
    code = (
        await session.execute(select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id))
    ).scalar_one_or_none()
    if code != KOPI_UNIT_CODE:
        raise Conflict("Kopi work belongs to the KOPI BUKA TUTUP unit.", code="NOT_A_KOPI_UNIT")


async def visible[Row: KopiRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    record_id: uuid.UUID,
    permission: Permission,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Row:
    return await generic.visible(
        session,
        principal,
        model,
        record_id,
        permission,
        authorizer=authorizer,
        action=action,
        for_update=for_update,
    )


async def require_permission(
    principal: Principal,
    row: KopiRow,
    permission: Permission,
    *,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> None:
    await generic.require_permission(
        principal, row, permission, resource_type=resource_type, authorizer=authorizer, action=action
    )


async def changeable[Row: KopiRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    record_id: uuid.UUID,
    permission: Permission,
    *,
    read: Permission,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> Row:
    return await generic.changeable(
        session,
        principal,
        model,
        record_id,
        permission,
        read=read,
        resource_type=resource_type,
        authorizer=authorizer,
        action=action,
    )
