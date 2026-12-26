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


def grants_have_global(grants: Iterable[RoleGrant], permission: Permission) -> bool:
    if permission_scope(permission) is not PermissionScope.GLOBAL:
        raise ValueError(f"{permission} is not a GLOBAL permission")
    return any(g.scope_type is ScopeType.GLOBAL and permission in ROLES[g.role].permissions for g in grants)


def grants_hold_global_role(grants: Iterable[RoleGrant], role: RoleCode) -> bool:
    return any(g.role is role and g.scope_type is ScopeType.GLOBAL for g in grants)


def units_with(
    grants: Iterable[RoleGrant], active_business_unit_ids: frozenset[uuid.UUID], permission: Permission
) -> frozenset[uuid.UUID]:
    """Active business units in which ``grants`` confer the BUSINESS_UNIT ``permission``."""
    if permission_scope(permission) is not PermissionScope.BUSINESS_UNIT:
        raise ValueError(f"{permission} is not a BUSINESS_UNIT permission")
    units: set[uuid.UUID] = set()
    for grant in grants:
        if permission not in ROLES[grant.role].permissions:
            continue
        if grant.scope_type is ScopeType.GLOBAL:
            units |= active_business_unit_ids
        elif grant.business_unit_id in active_business_unit_ids:
            units.add(grant.business_unit_id)
    return frozenset(units)


@dataclass(frozen=True)
class Actor:
    """A user's effective permissions outside a request (e.g. re-checked by the agent worker)."""

    user_id: uuid.UUID
    grants: tuple[RoleGrant, ...]
    active_business_unit_ids: frozenset[uuid.UUID]

    def has_global(self, permission: Permission) -> bool:
        return grants_have_global(self.grants, permission)

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool:
        return business_unit_id in units_with(self.grants, self.active_business_unit_ids, permission)

    def holds_global_role(self, role: RoleCode) -> bool:
        return grants_hold_global_role(self.grants, role)


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    email: str
    display_name: str
    session: SessionInfo
    grants: tuple[RoleGrant, ...]
    active_business_unit_ids: frozenset[uuid.UUID]

    def actor(self) -> Actor:
        """The same permissions, for code that also serves people without a session."""
        return Actor(self.user_id, self.grants, self.active_business_unit_ids)

    # ---------------------------------------------------------------- permissions
    def has_global(self, permission: Permission) -> bool:
        """GLOBAL permissions are only conferred by GLOBAL grants."""
        return grants_have_global(self.grants, permission)

    def business_units_with(self, permission: Permission) -> frozenset[uuid.UUID]:
        return units_with(self.grants, self.active_business_unit_ids, permission)

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool:
        return business_unit_id in self.business_units_with(permission)

    def global_permissions(self) -> frozenset[Permission]:
        return frozenset(
            p for p in Permission if permission_scope(p) is PermissionScope.GLOBAL and self.has_global(p)
        )

    def holds_global_role(self, role: RoleCode) -> bool:
        return grants_hold_global_role(self.grants, role)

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

    def as_actor(self) -> Actor:
        return Actor(self.user_id, self.grants, self.active_business_unit_ids)


def effective_grants(grants: Iterable[RoleGrant], *, mfa_authenticated: bool) -> tuple[RoleGrant, ...]:
    """Drop grants of MFA-requiring roles when the session was not MFA-authenticated (fail closed)."""
    return tuple(g for g in grants if mfa_authenticated or not ROLES[g.role].requires_mfa)
