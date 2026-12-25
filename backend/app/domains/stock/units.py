"""Access to stock records, shared by every stock service (docs/phase-3/DESIGN.md sections 9 and 11).

* Stock data lives only in units coded ``STOCK_VIDEO``: creating anything elsewhere is a 409
  ``NOT_A_STOCK_UNIT`` (the unit itself is in the principal's scope, so naming it reveals nothing).
* Reading a record needs its read permission (``stock.read``, or ``stock.royalties.read`` for royalties) in
  the record's unit. Without it anywhere the request is an audited ``PERMISSION_DENIED`` (the same answer for
  every id); otherwise a missing record and another unit's record are the same ``NotFound``.
* Acting on a visible record needs the action's own permission in its unit, or it is an audited 403.
* A record that will change is locked ``FOR NO KEY UPDATE`` (rows that reference it only take
  ``KEY SHARE``), so the changes of one record happen one at a time.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound, PermissionDenied
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import BusinessUnit, Task

STOCK_UNIT_CODE = "STOCK_VIDEO"


class StockRow(Protocol):
    @property
    def id(self) -> uuid.UUID: ...

    @property
    def business_unit_id(self) -> uuid.UUID: ...


async def require_stock_unit(session: AsyncSession, business_unit_id: uuid.UUID) -> None:
    code = (
        await session.execute(select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id))
    ).scalar_one_or_none()
    if code != STOCK_UNIT_CODE:
        raise Conflict("Stock work belongs to the Stock Video unit.", code="NOT_A_STOCK_UNIT")


async def visible_stock_row[Row: StockRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    row_id: uuid.UUID,
    *,
    read: Permission,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Row:
    readable = await authorizer.units_for(principal, read, None, action=action)
    entity: Any = model
    statement = select(entity).where(entity.id == row_id, entity.business_unit_id.in_(readable))
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    row: Row | None = (await session.execute(statement)).scalar_one_or_none()
    if row is None:
        raise NotFound()
    return row


async def require_stock_permission(
    principal: Principal,
    row: StockRow,
    permission: Permission,
    *,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> None:
    if not principal.can_in_business_unit(permission, row.business_unit_id):
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=permission,
            business_unit_id=row.business_unit_id,
            resource_type=resource_type,
            resource_id=str(row.id),
        )


async def changeable_stock_row[Row: StockRow](
    session: AsyncSession,
    principal: Principal,
    model: type[Row],
    row_id: uuid.UUID,
    permission: Permission,
    *,
    read: Permission,
    resource_type: str,
    authorizer: Authorizer,
    action: str,
) -> Row:
    """The record, locked, when the principal may read it and holds ``permission`` in its unit."""
    row = await visible_stock_row(
        session, principal, model, row_id, read=read, authorizer=authorizer, action=action, for_update=True
    )
    await require_stock_permission(
        principal, row, permission, resource_type=resource_type, authorizer=authorizer, action=action
    )
    return row


async def require_task(
    session: AsyncSession, principal: Principal, business_unit_id: uuid.UUID, task_id: uuid.UUID
) -> None:
    """A task the principal can read, in the record's unit; another unit's task and a missing one are the same
    ``NotFound``."""
    task = None
    if principal.can_in_business_unit(Permission.TASKS_READ, business_unit_id):
        task = (
            await session.execute(
                select(Task.id).where(Task.id == task_id, Task.business_unit_id == business_unit_id)
            )
        ).scalar_one_or_none()
    if task is None:
        raise NotFound()
