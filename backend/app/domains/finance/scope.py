"""Whose costs a person may see or write: those of units they hold the permission in, and those of the whole
company ("Bersama", no unit), which are for roles that hold for the whole company. Finance in every single
unit is not that: the next unit would be missing (docs/phase-9/DESIGN.md section 8). Row-level security asks
the same of the session (``app.sees_every_unit``)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, or_

from app.core.errors import PermissionDenied, ScopeDenied
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import ROLES, Permission, ScopeType
from app.domains.identity.principal import Principal


def holds_for_company(principal: Principal, permission: Permission) -> bool:
    return any(
        grant.scope_type is ScopeType.GLOBAL and permission in ROLES[grant.role].permissions
        for grant in principal.grants
    )


@dataclass(frozen=True)
class Scope:
    units: frozenset[uuid.UUID]
    company: bool

    def holds(self, unit: uuid.UUID | None) -> bool:
        return self.company if unit is None else unit in self.units

    def rows(self, unit_column: Any) -> ColumnElement[bool]:
        """The rows of these units, and those without one when the company's belong to it."""
        of_units: ColumnElement[bool] = unit_column.in_(self.units)
        return or_(of_units, unit_column.is_(None)) if self.company else of_units


async def scope_for(
    principal: Principal,
    permission: Permission,
    *,
    business_unit_id: uuid.UUID | None = None,
    company: bool = False,
    authorizer: Authorizer,
    action: str,
) -> Scope:
    """Everything the person holds ``permission`` for, or only one unit, or only the company's own. What they
    do not hold is an audited 403."""
    units = await authorizer.units_for(principal, permission, business_unit_id, action=action)
    if company:
        if not holds_for_company(principal, permission):
            raise await authorizer.deny(
                principal, action=action, reason="scope_denied", error=ScopeDenied(), permission=permission
            )
        return Scope(frozenset(), company=True)
    if business_unit_id is not None:
        return Scope(units, company=False)
    return Scope(units, company=holds_for_company(principal, permission))


async def require_on(
    principal: Principal,
    unit: uuid.UUID | None,
    permission: Permission,
    *,
    resource_type: str,
    resource_id: uuid.UUID | str,
    authorizer: Authorizer,
    action: str,
) -> None:
    """``permission`` for the unit of a record the person sees, or for the company, or an audited 403."""
    held = (
        holds_for_company(principal, permission)
        if unit is None
        else principal.can_in_business_unit(permission, unit)
    )
    if not held:
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=permission,
            business_unit_id=unit,
            resource_type=resource_type,
            resource_id=str(resource_id),
        )
