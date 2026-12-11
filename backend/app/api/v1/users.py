"""User and role administration (GLOBAL permissions; changes require a fresh MFA step-up)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.deps import ServicesDep, UowDep, require_global, require_privileged
from app.api.v1.schemas import (
    RevokedCount,
    RoleGrantCreate,
    RoleGrantOut,
    RoleList,
    RoleOut,
    UserInvite,
    UserList,
    UserOut,
)
from app.domains.identity.admin import GrantView, UserView
from app.domains.identity.policy import ROLES, Permission
from app.domains.identity.principal import Principal

router = APIRouter(tags=["users"])

Reader = Annotated[Principal, Depends(require_global(Permission.USERS_READ))]
Manager = Annotated[Principal, Depends(require_privileged(Permission.USERS_MANAGE))]
RoleAssigner = Annotated[Principal, Depends(require_privileged(Permission.ROLES_ASSIGN))]


def _grant(g: GrantView) -> RoleGrantOut:
    return RoleGrantOut(
        grant_id=g.grant_id,
        role=g.role,
        role_name=g.role_name,
        scope_type=g.scope_type,
        business_unit_id=g.business_unit_id,
    )


def _user(u: UserView) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        display_name=u.display_name,
        status=u.status,
        last_login_at=u.last_login_at,
        created_at=u.created_at,
        roles=[_grant(g) for g in u.roles],
    )


@router.get("/roles", response_model=RoleList)
async def list_roles(_: Reader) -> RoleList:
    return RoleList(
        items=[
            RoleOut(
                code=r.code,
                name=r.name,
                description=r.description,
                requires_mfa=r.requires_mfa,
                global_only=r.global_only,
                privileged=r.privileged,
                permissions=sorted(p.value for p in r.permissions),
            )
            for r in ROLES.values()
        ]
    )


@router.get("/users", response_model=UserList)
async def list_users(_: Reader, services: ServicesDep, uow: UowDep) -> UserList:
    return UserList(items=[_user(u) for u in await services.users.list_users(uow)])


@router.post("/users", status_code=201, response_model=UserOut)
async def invite_user(body: UserInvite, actor: Manager, services: ServicesDep, uow: UowDep) -> UserOut:
    user = await services.users.invite(uow, actor, email=body.email, display_name=body.display_name)
    await uow.commit()
    return _user(user)


@router.post("/users/{user_id}/suspend", response_model=UserOut)
async def suspend_user(user_id: uuid.UUID, actor: Manager, services: ServicesDep, uow: UowDep) -> UserOut:
    user = await services.users.suspend(uow, actor, user_id)
    await uow.commit()
    return _user(user)


@router.post("/users/{user_id}/reactivate", response_model=UserOut)
async def reactivate_user(user_id: uuid.UUID, actor: Manager, services: ServicesDep, uow: UowDep) -> UserOut:
    user = await services.users.reactivate(uow, actor, user_id)
    await uow.commit()
    return _user(user)


@router.post("/users/{user_id}/sessions/revoke", response_model=RevokedCount)
async def revoke_user_sessions(
    user_id: uuid.UUID, actor: Manager, services: ServicesDep, uow: UowDep
) -> RevokedCount:
    revoked = await services.users.revoke_sessions(uow, actor, user_id)
    await uow.commit()
    return RevokedCount(revoked=revoked)


@router.post("/users/{user_id}/roles", status_code=201, response_model=RoleGrantOut)
async def grant_role(
    user_id: uuid.UUID, body: RoleGrantCreate, actor: RoleAssigner, services: ServicesDep, uow: UowDep
) -> RoleGrantOut:
    grant = await services.users.grant_role(
        uow,
        actor,
        user_id,
        role=body.role,
        scope_type=body.scope_type,
        business_unit_id=body.business_unit_id,
    )
    await uow.commit()
    return _grant(grant)


@router.delete("/users/{user_id}/roles/{grant_id}", status_code=204, response_class=Response)
async def revoke_role(
    user_id: uuid.UUID, grant_id: uuid.UUID, actor: RoleAssigner, services: ServicesDep, uow: UowDep
) -> Response:
    await services.users.revoke_role(uow, actor, user_id, grant_id)
    await uow.commit()
    return Response(status_code=204)
