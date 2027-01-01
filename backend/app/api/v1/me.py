"""The current user, session, CSRF token and effective permissions; visible business units."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import (
    BusinessUnitList,
    BusinessUnitOut,
    MeBusinessUnit,
    MeResponse,
    MeSession,
    MeUser,
    RoleGrantOut,
)
from app.core.csrf import csrf_token_for
from app.domains.business_units.service import visible_units
from app.domains.identity.policy import ROLES, Permission, PermissionScope, permission_scope
from app.domains.identity.sessions import SESSION_COOKIE

router = APIRouter(tags=["me"])

_UNIT_PERMISSIONS = [p for p in Permission if permission_scope(p) is PermissionScope.BUSINESS_UNIT]


@router.get("/me", response_model=MeResponse)
async def me(request: Request, principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> MeResponse:
    session = principal.session
    units = await visible_units(uow, principal)
    step_up_until = (
        session.auth_time + services.sessions.policy.step_up_max_age if session.mfa_authenticated else None
    )
    return MeResponse(
        user=MeUser(
            id=principal.user_id, email=principal.email, display_name=principal.display_name, status="ACTIVE"
        ),
        session=MeSession(
            id=session.id,
            created_at=session.created_at,
            auth_time=session.auth_time,
            mfa_authenticated=session.mfa_authenticated,
            idle_expires_at=session.idle_expires_at,
            expires_at=session.absolute_expires_at,
            step_up_valid_until=step_up_until,
        ),
        # The cookie was validated by get_principal; the token is derived from it (see app.core.csrf).
        csrf_token=csrf_token_for(request.cookies[SESSION_COOKIE]),
        roles=[
            RoleGrantOut(
                grant_id=g.grant_id,
                role=g.role,
                role_name=ROLES[g.role].name,
                scope_type=g.scope_type,
                business_unit_id=g.business_unit_id,
            )
            for g in principal.grants
        ],
        global_permissions=sorted(p.value for p in principal.global_permissions()),
        business_units=[
            MeBusinessUnit(
                id=u.id,
                code=u.code,
                name=u.name,
                permissions=sorted(
                    p.value for p in _UNIT_PERMISSIONS if principal.can_in_business_unit(p, u.id)
                ),
            )
            for u in units
        ],
        ai_installed=services.settings.ai_installed,
    )


@router.get("/business-units", response_model=BusinessUnitList)
async def business_units(principal: PrincipalDep, uow: UowDep) -> BusinessUnitList:
    units = await visible_units(uow, principal)
    return BusinessUnitList(
        items=[
            BusinessUnitOut(id=u.id, code=u.code, name=u.name, currency_code=u.currency_code) for u in units
        ]
    )
