"""User and role administration.

The API layer checks the caller's permission and step-up first; this service re-checks the invariants
that prevent privilege escalation, so they hold whichever entry point calls it:

* nobody changes their own account or roles;
* privileged roles (owner, administrator) - and users who hold them - are managed only with
  ``roles.assign_privileged``;
* ``global_only`` roles are granted with GLOBAL scope only, unit grants only for active units;
* the last active global Owner can neither be suspended nor lose the role;
* every role change or suspension revokes the target's sessions in the same transaction;
* status and role changes are serialised on a transaction-scoped advisory lock, so the last-Owner
  check cannot race and two administrators acting on each other cannot deadlock.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.clock import Clock
from app.core.errors import AppError, Conflict, FieldError, NotFound, PermissionDenied, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import ROLES, Permission, RoleCode, ScopeType
from app.domains.identity.principal import Principal
from app.domains.identity.sessions import RevokeReason, SessionService
from app.infrastructure.models import BusinessUnit, User, UserRole

USER_ADMIN_LOCK_KEY = 0x6B62_7455_7365_7273  # "kbtUsers"


@dataclass(frozen=True)
class GrantView:
    grant_id: uuid.UUID
    role: RoleCode
    role_name: str
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None


@dataclass(frozen=True)
class UserView:
    id: uuid.UUID
    email: str
    display_name: str
    status: str
    last_login_at: datetime | None
    created_at: datetime
    roles: tuple[GrantView, ...]


def _grant_view(row: UserRole) -> GrantView | None:
    try:
        role = RoleCode(row.role_code)
    except ValueError:
        return None
    return GrantView(
        grant_id=row.id,
        role=role,
        role_name=ROLES[role].name,
        scope_type=ScopeType(row.scope_type),
        business_unit_id=row.business_unit_id,
    )


class UserAdminService:
    def __init__(
        self, *, sessions: SessionService, authorizer: Authorizer, clock: Clock, issuer: str
    ) -> None:
        self._sessions = sessions
        self._authorizer = authorizer
        self._clock = clock
        self._issuer = issuer

    # ------------------------------------------------------------------ queries
    async def list_users(self, uow: UnitOfWork, *, limit: int = 500) -> list[UserView]:
        users = (
            (await uow.session.execute(select(User).order_by(func.lower(User.email)).limit(limit)))
            .scalars()
            .all()
        )
        return await self._views(uow, list(users))

    async def get_user_view(self, uow: UnitOfWork, user_id: uuid.UUID) -> UserView:
        return (await self._views(uow, [await self._get_user(uow, user_id)]))[0]

    async def _views(self, uow: UnitOfWork, users: list[User]) -> list[UserView]:
        grants: dict[uuid.UUID, list[GrantView]] = defaultdict(list)
        if users:
            rows = (
                (
                    await uow.session.execute(
                        select(UserRole)
                        .where(UserRole.user_id.in_([u.id for u in users]))
                        .order_by(UserRole.granted_at)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                view = _grant_view(row)
                if view is not None:
                    grants[row.user_id].append(view)
        return [
            UserView(
                id=u.id,
                email=u.email,
                display_name=u.display_name,
                status=u.status,
                last_login_at=u.last_login_at,
                created_at=u.created_at,
                roles=tuple(grants[u.id]),
            )
            for u in users
        ]

    async def _get_user(self, uow: UnitOfWork, user_id: uuid.UUID, *, for_update: bool = False) -> User:
        stmt = select(User).where(User.id == user_id)
        if for_update:
            stmt = stmt.with_for_update()
        user = (await uow.session.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise NotFound()
        return user

    # ------------------------------------------------------------------ guards
    async def _deny(self, actor: Principal, action: str, reason: str, target: uuid.UUID | None) -> AppError:
        return await self._authorizer.deny(
            actor,
            action=action,
            reason=reason,
            error=PermissionDenied(),
            resource_type="user",
            resource_id=str(target) if target else None,
        )

    async def _guard_target(self, uow: UnitOfWork, actor: Principal, target: User, action: str) -> None:
        if target.id == actor.user_id:
            raise await self._deny(actor, action, "self_modification", target.id)
        if await self._holds_privileged_role(uow, target.id) and not actor.has_global(
            Permission.ROLES_ASSIGN_PRIVILEGED
        ):
            raise await self._deny(actor, action, "privileged_target", target.id)

    async def _serialize(self, uow: UnitOfWork) -> None:
        await uow.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": USER_ADMIN_LOCK_KEY})

    async def _holds_privileged_role(self, uow: UnitOfWork, user_id: uuid.UUID) -> bool:
        privileged = [code.value for code, role in ROLES.items() if role.privileged]
        found = (
            await uow.session.execute(
                select(UserRole.id)
                .where(UserRole.user_id == user_id, UserRole.role_code.in_(privileged))
                .limit(1)
            )
        ).scalar_one_or_none()
        return found is not None

    async def _is_last_active_global_owner(self, uow: UnitOfWork, user_id: uuid.UUID) -> bool:
        # Callers hold the user-admin advisory lock; the owners' rows are locked as well (kbt_app may
        # lock ``users`` but not ``user_roles``) against writers that do not take it, e.g. login.
        owners = (
            (
                await uow.session.execute(
                    select(User.id)
                    .join(UserRole, UserRole.user_id == User.id)
                    .where(
                        UserRole.role_code == RoleCode.OWNER.value,
                        UserRole.scope_type == ScopeType.GLOBAL.value,
                        User.status == "ACTIVE",
                    )
                    .with_for_update(of=User)
                )
            )
            .scalars()
            .all()
        )
        return set(owners) == {user_id}

    # ------------------------------------------------------------------ commands
    async def invite(self, uow: UnitOfWork, actor: Principal, *, email: str, display_name: str) -> UserView:
        now = self._clock.now()
        existing = (
            await uow.session.execute(select(User.id).where(func.lower(User.email) == func.lower(email)))
        ).scalar_one_or_none()
        if existing is not None:
            raise Conflict("A user with this e-mail address already exists.")
        user = User(
            id=uuid.uuid4(),
            email=email,
            display_name=display_name,
            status="INVITED",
            identity_issuer=self._issuer,
            identity_subject=None,
            last_login_at=None,
            created_by=actor.user_id,
            created_at=now,
            updated_at=now,
        )
        uow.session.add(user)
        try:
            await uow.session.flush()
        except IntegrityError as exc:
            raise Conflict("A user with this e-mail address already exists.") from exc
        uow.record(self._event(actor, "user.invite", user.id))
        return (await self._views(uow, [user]))[0]

    async def suspend(self, uow: UnitOfWork, actor: Principal, user_id: uuid.UUID) -> UserView:
        await self._serialize(uow)
        user = await self._get_user(uow, user_id, for_update=True)
        await self._guard_target(uow, actor, user, "user.suspend")
        if user.status == "SUSPENDED":
            raise Conflict("The user is already suspended.")
        if await self._is_last_active_global_owner(uow, user.id):
            raise Conflict("The last active Owner cannot be suspended.")
        user.status = "SUSPENDED"
        user.updated_at = self._clock.now()
        revoked = await self._sessions.revoke_all_for_user(uow.session, user.id, RevokeReason.USER_SUSPENDED)
        uow.record(self._event(actor, "user.suspend", user.id, {"revoked_sessions": revoked}))
        return (await self._views(uow, [user]))[0]

    async def reactivate(self, uow: UnitOfWork, actor: Principal, user_id: uuid.UUID) -> UserView:
        await self._serialize(uow)
        user = await self._get_user(uow, user_id, for_update=True)
        await self._guard_target(uow, actor, user, "user.reactivate")
        if user.status != "SUSPENDED":
            raise Conflict("Only suspended users can be reactivated.")
        user.status = "ACTIVE" if user.identity_subject else "INVITED"
        user.updated_at = self._clock.now()
        uow.record(self._event(actor, "user.reactivate", user.id, {"status": user.status}))
        return (await self._views(uow, [user]))[0]

    async def revoke_sessions(self, uow: UnitOfWork, actor: Principal, user_id: uuid.UUID) -> int:
        user = await self._get_user(uow, user_id)
        await self._guard_target(uow, actor, user, "auth.session.revoke")
        revoked = await self._sessions.revoke_all_for_user(uow.session, user.id, RevokeReason.ADMIN_REVOKED)
        uow.record(
            self._event(actor, "auth.session.revoke", user.id, {"revoked_sessions": revoked, "scope": "all"})
        )
        return revoked

    async def grant_role(
        self,
        uow: UnitOfWork,
        actor: Principal,
        user_id: uuid.UUID,
        *,
        role: RoleCode,
        scope_type: ScopeType,
        business_unit_id: uuid.UUID | None,
    ) -> GrantView:
        definition = ROLES[role]
        if definition.privileged and not actor.has_global(Permission.ROLES_ASSIGN_PRIVILEGED):
            raise await self._deny(actor, "rbac.role.grant", "privileged_role", user_id)
        if scope_type is ScopeType.GLOBAL and business_unit_id is not None:
            raise ValidationFailed(
                field_errors=[FieldError(field="business_unit_id", code="must_be_null_for_global")]
            )
        if scope_type is ScopeType.BUSINESS_UNIT:
            if definition.global_only:
                raise ValidationFailed(
                    field_errors=[FieldError(field="scope_type", code="role_requires_global_scope")]
                )
            if business_unit_id is None or not await self._is_active_unit(uow, business_unit_id):
                raise ValidationFailed(
                    field_errors=[FieldError(field="business_unit_id", code="unknown_business_unit")]
                )

        await self._serialize(uow)
        user = await self._get_user(uow, user_id, for_update=True)
        await self._guard_target(uow, actor, user, "rbac.role.grant")
        duplicate = (
            await uow.session.execute(
                select(UserRole.id).where(
                    UserRole.user_id == user.id,
                    UserRole.role_code == role.value,
                    UserRole.business_unit_id.is_not_distinct_from(business_unit_id),
                )
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise Conflict("The user already holds this role in this scope.")
        grant = UserRole(
            id=uuid.uuid4(),
            user_id=user.id,
            role_code=role.value,
            scope_type=scope_type.value,
            business_unit_id=business_unit_id,
            granted_by=actor.user_id,
            granted_at=self._clock.now(),
        )
        uow.session.add(grant)
        try:
            await uow.session.flush()
        except IntegrityError as exc:
            raise Conflict("The user already holds this role in this scope.") from exc
        revoked = await self._sessions.revoke_all_for_user(uow.session, user.id, RevokeReason.ROLE_CHANGED)
        uow.record(
            self._event(
                actor,
                "rbac.role.grant",
                user.id,
                {
                    "grant_id": str(grant.id),
                    "role": role.value,
                    "scope_type": scope_type.value,
                    "business_unit_id": str(business_unit_id) if business_unit_id else None,
                    "revoked_sessions": revoked,
                },
                business_unit_id=business_unit_id,
            )
        )
        return GrantView(
            grant_id=grant.id,
            role=role,
            role_name=definition.name,
            scope_type=scope_type,
            business_unit_id=business_unit_id,
        )

    async def revoke_role(
        self, uow: UnitOfWork, actor: Principal, user_id: uuid.UUID, grant_id: uuid.UUID
    ) -> None:
        await self._serialize(uow)
        user = await self._get_user(uow, user_id, for_update=True)
        grant = (
            await uow.session.execute(
                select(UserRole).where(UserRole.id == grant_id, UserRole.user_id == user.id)
            )
        ).scalar_one_or_none()
        if grant is None:
            raise NotFound()
        try:
            role = RoleCode(grant.role_code)
        except ValueError:
            role = None
        if (role is None or ROLES[role].privileged) and not actor.has_global(
            Permission.ROLES_ASSIGN_PRIVILEGED
        ):
            raise await self._deny(actor, "rbac.role.revoke", "privileged_role", user.id)
        await self._guard_target(uow, actor, user, "rbac.role.revoke")
        if (
            role is RoleCode.OWNER
            and grant.scope_type == ScopeType.GLOBAL.value
            and user.status == "ACTIVE"
            and await self._is_last_active_global_owner(uow, user.id)
        ):
            raise Conflict("The last active Owner cannot lose the Owner role.")
        await uow.session.delete(grant)
        await uow.session.flush()
        revoked = await self._sessions.revoke_all_for_user(uow.session, user.id, RevokeReason.ROLE_CHANGED)
        uow.record(
            self._event(
                actor,
                "rbac.role.revoke",
                user.id,
                {
                    "grant_id": str(grant.id),
                    "role": grant.role_code,
                    "scope_type": grant.scope_type,
                    "business_unit_id": str(grant.business_unit_id) if grant.business_unit_id else None,
                    "revoked_sessions": revoked,
                },
                business_unit_id=grant.business_unit_id,
            )
        )

    async def _is_active_unit(self, uow: UnitOfWork, business_unit_id: uuid.UUID) -> bool:
        found = (
            await uow.session.execute(
                select(BusinessUnit.id).where(
                    BusinessUnit.id == business_unit_id, BusinessUnit.is_active.is_(True)
                )
            )
        ).scalar_one_or_none()
        return found is not None

    def _event(
        self,
        actor: Principal,
        action: str,
        target: uuid.UUID,
        metadata: dict[str, object] | None = None,
        *,
        business_unit_id: uuid.UUID | None = None,
    ) -> AuditEvent:
        return AuditEvent(
            action=action,
            resource_type="user",
            resource_id=str(target),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=actor.user_id,
            actor_session_id=actor.session.id,
            business_unit_id=business_unit_id,
            metadata=metadata or {},
        )
