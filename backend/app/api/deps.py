"""FastAPI dependencies: services, the request principal, an RLS-scoped unit of work, privilege gates.

Every route outside ``PUBLIC_ROUTES`` must depend on :func:`get_principal` (directly or through
another dependency); ``tests/integration/test_route_inventory.py`` enforces this.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from app.container import Services
from app.core.errors import AuthRequired, ServiceUnavailable, SessionExpired, StepUpRequired
from app.core.logging import get_logger
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.identity.sessions import SESSION_COOKIE, SessionInvalid, is_well_formed_token

log = get_logger("kbt.api")

PUBLIC_ROUTES = frozenset(
    {
        ("GET", "/healthz"),
        ("GET", "/readyz"),
        ("GET", "/api/v1/auth/login"),
        ("GET", "/api/v1/auth/callback"),
        # A client redeems a delivery link with its secret: no session (app.domains.delivery.redeem).
        ("POST", "/api/v1/deliveries/{link_id}/redeem"),
    }
)


def clear_cookie_header(name: str) -> str:
    return f"{name}=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax"


def get_services(request: Request) -> Services:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, Services):
        raise ServiceUnavailable()
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_principal(request: Request, services: ServicesDep) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise AuthRequired()
    clear = {"Set-Cookie": clear_cookie_header(SESSION_COOKIE)}
    if not is_well_formed_token(token):
        raise AuthRequired(headers=clear)
    try:
        async with services.database.session() as db:
            principal = await services.sessions.resolve(db, token)
            await db.commit()  # persists the idle-timeout touch
    except SessionInvalid as exc:
        log.info("session_rejected", reason=exc.reason)
        if exc.reason == "unknown":
            raise AuthRequired(headers=clear) from exc
        raise SessionExpired(headers=clear) from exc
    request.state.user_id = str(principal.user_id)
    request.state.principal = principal
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


async def get_uow(principal: PrincipalDep, services: ServicesDep) -> AsyncIterator[UnitOfWork]:
    """A transaction whose RLS context is the principal's visible business units."""
    async with services.database.session(principal.rls_context()) as session:
        yield UnitOfWork(session, services.audit)


UowDep = Annotated[UnitOfWork, Depends(get_uow)]


def _action_of(request: Request) -> str:
    """``METHOD /path/template`` of the request, e.g. ``POST /api/v1/users/{user_id}/suspend``.

    Built from the URL path with each path-parameter value replaced by its name (right to left, once
    per parameter), because FastAPI reports route paths relative to their (nested) router.
    """
    segments = request.url.path.split("/")
    pending = {str(value): name for name, value in request.path_params.items()}
    for index in range(len(segments) - 1, -1, -1):
        name = pending.pop(segments[index], None)
        if name is not None:
            segments[index] = "{" + name + "}"
    return f"{request.method} {'/'.join(segments)}"


def require_global(permission: Permission) -> Callable[..., Awaitable[Principal]]:
    async def dependency(request: Request, principal: PrincipalDep, services: ServicesDep) -> Principal:
        await services.authorizer.require_global(principal, permission, action=_action_of(request))
        return principal

    return dependency


def require_privileged(permission: Permission) -> Callable[..., Awaitable[Principal]]:
    """Permission first (403 for users who lack it), then a fresh MFA step-up (401 STEP_UP_REQUIRED)."""

    async def dependency(request: Request, principal: PrincipalDep, services: ServicesDep) -> Principal:
        await services.authorizer.require_global(principal, permission, action=_action_of(request))
        if not services.sessions.has_fresh_mfa(principal):
            log.info("step_up_required", action=_action_of(request))
            raise StepUpRequired()
        return principal

    return dependency
