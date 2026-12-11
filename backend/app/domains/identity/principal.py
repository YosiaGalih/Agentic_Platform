"""The authenticated actor of a request and its effective, scoped permissions (deny by default)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from app.domains.identity.policy import (
    ROLES,
    Permission,
    PermissionScope,
    RoleCode,
    ScopeType,
    permission_scope,
)
from app.infrastructure.db import RlsContext


@dataclass(frozen=True)
class RoleGrant:
    grant_id: uuid.UUID
    role: RoleCode
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None


@dataclass(frozen=True)
class SessionInfo:
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    auth_time: datetime
    mfa_authenticated: bool


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    email: str
    display_name: str
    session: SessionInfo
    grants: tuple[RoleGrant, ...]
    active_business_unit_ids: frozenset[uuid.UUID]

    # ---------------------------------------------------------------- permissions
    def has_global(self, permission: Permission) -> bool:
        """GLOBAL permissions are only conferred by GLOBAL grants."""
        if permission_scope(permission) is not PermissionScope.GLOBAL:
            raise ValueError(f"{permission} is not a GLOBAL permission")
        return any(
            g.scope_type is ScopeType.GLOBAL and permission in ROLES[g.role].permissions for g in self.grants
        )

    def business_units_with(self, permission: Permission) -> frozenset[uuid.UUID]:
        if permission_scope(permission) is not PermissionScope.BUSINESS_UNIT:
            raise ValueError(f"{permission} is not a BUSINESS_UNIT permission")
        units: set[uuid.UUID] = set()
        for grant in self.grants:
            if permission not in ROLES[grant.role].permissions:
                continue
            if grant.scope_type is ScopeType.GLOBAL:
                units |= self.active_business_unit_ids
            elif grant.business_unit_id in self.active_business_unit_ids:
                units.add(grant.business_unit_id)
        return frozenset(units)

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool:
        return business_unit_id in self.business_units_with(permission)

    def global_permissions(self) -> frozenset[Permission]:
        return frozenset(
            p for p in Permission if permission_scope(p) is PermissionScope.GLOBAL and self.has_global(p)
        )

    def holds_global_role(self, role: RoleCode) -> bool:
        return any(g.role is role and g.scope_type is ScopeType.GLOBAL for g in self.grants)

    # ---------------------------------------------------------------- scope
    @property
    def visible_business_unit_ids(self) -> frozenset[uuid.UUID]:
        """Every unit the user holds any role in: the RLS boundary for this principal."""
        units: set[uuid.UUID] = set()
        for grant in self.grants:
            if grant.scope_type is ScopeType.GLOBAL:
                units |= self.active_business_unit_ids
            elif grant.business_unit_id in self.active_business_unit_ids:
                units.add(grant.business_unit_id)
        return frozenset(units)

    def rls_context(self) -> RlsContext:
        return RlsContext(user_id=self.user_id, business_unit_ids=self.visible_business_unit_ids)


def effective_grants(grants: Iterable[RoleGrant], *, mfa_authenticated: bool) -> tuple[RoleGrant, ...]:
    """Drop grants of MFA-requiring roles when the session was not MFA-authenticated (fail closed)."""
    return tuple(g for g in grants if mfa_authenticated or not ROLES[g.role].requires_mfa)
