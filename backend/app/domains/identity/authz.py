"""Authorization decisions with audited denials (deny by default).

Denials are written to the audit log in their own transaction, because the request transaction that
triggered them is rolled back.
"""

from __future__ import annotations

import uuid

from app.core.errors import AppError, PermissionDenied, ScopeDenied
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal


class Authorizer:
    def __init__(self, audit: AuditWriter) -> None:
        self._audit = audit

    async def deny(
        self,
        principal: Principal,
        *,
        action: str,
        reason: str,
        error: AppError,
        permission: Permission | None = None,
        business_unit_id: uuid.UUID | None = None,
        resource_type: str = "api",
        resource_id: str | None = None,
    ) -> AppError:
        await self._audit.record_independent(
            AuditEvent(
                action="authz.denied",
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=Outcome.DENIED,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=business_unit_id,
                reason_code=reason,
                metadata={"attempted_action": action, "permission": permission.value if permission else None},
            )
        )
        return error

    async def require_global(self, principal: Principal, permission: Permission, *, action: str) -> None:
        if not principal.has_global(permission):
            raise await self.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=permission,
            )

    async def units_for(
        self, principal: Principal, permission: Permission, requested: uuid.UUID | None, *, action: str
    ) -> frozenset[uuid.UUID]:
        """Business units the principal may use ``permission`` in, narrowed to ``requested`` when given.

        An explicit request for a unit outside the principal's scope (or an unknown unit) is a
        ``SCOPE_DENIED``; holding the permission nowhere is a ``PERMISSION_DENIED``.
        """
        allowed = principal.business_units_with(permission)
        if not allowed:
            raise await self.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=permission,
            )
        if requested is None:
            return allowed
        if requested not in allowed:
            raise await self.deny(
                principal,
                action=action,
                reason="scope_denied",
                error=ScopeDenied(),
                permission=permission,
                business_unit_id=requested,
            )
        return frozenset({requested})
