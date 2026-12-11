"""Browser login/logout.

Login and callback are top-level navigations, so failures redirect to ``/login?error=<code>``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.container import Services
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiterUnavailable
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.identity.login import OIDC_TX_COOKIE, LoginError
from app.domains.identity.sessions import SESSION_COOKIE, RevokeReason

log = get_logger("kbt.api.auth")
router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _login_error(services: Services, code: str) -> RedirectResponse:
    response = RedirectResponse(f"{services.settings.app_origin}/login?error={code}", status_code=303)
    response.delete_cookie(OIDC_TX_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


async def _rate_limit(services: Services, bucket: str, request: Request) -> str | None:
    """Login endpoints fail closed: no rate-limit decision means no login."""
    try:
        decision = await services.limiter.hit(
            bucket,
            _client_ip(request),
            limit=services.settings.rate_limit_login_per_minute,
            window_seconds=60,
        )
    except RateLimiterUnavailable:
        log.error("login_rate_limiter_unavailable_fail_closed", bucket=bucket)
        return "unavailable"
    if not decision.allowed:
        log.warning("rate_limited", bucket=bucket)
        return "rate_limited"
    return None


@router.get(
    "/login",
    status_code=302,
    response_class=RedirectResponse,
    responses={
        302: {"description": "Redirect to the identity provider"},
        303: {"description": "Login error"},
    },
)
async def login(
    request: Request,
    services: ServicesDep,
    return_to: Annotated[str | None, Query(max_length=2048)] = None,
    step_up: bool = False,
) -> RedirectResponse:
    limited = await _rate_limit(services, "login", request)
    if limited:
        return _login_error(services, limited)
    try:
        start = await services.login.begin(return_to=return_to, step_up=step_up)
    except LoginError as exc:
        return _login_error(services, exc.code)
    response = RedirectResponse(start.redirect_url, status_code=302)
    response.set_cookie(
        OIDC_TX_COOKIE,
        start.tx_cookie,
        max_age=services.settings.oidc_transaction_ttl_seconds,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get(
    "/callback",
    status_code=303,
    response_class=RedirectResponse,
    responses={303: {"description": "Redirect into the application, or to /login?error= on failure"}},
)
async def callback(
    request: Request,
    services: ServicesDep,
    code: str | None = None,
    state: str | None = None,
    iss: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    limited = await _rate_limit(services, "oidc_callback", request)
    if limited:
        return _login_error(services, limited)
    try:
        result = await services.login.complete(
            state=state,
            code=code,
            iss=iss,
            error=error,
            tx_cookie=request.cookies.get(OIDC_TX_COOKIE),
            current_session_token=request.cookies.get(SESSION_COOKIE),
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except LoginError as exc:
        return _login_error(services, exc.code)
    response = RedirectResponse(f"{services.settings.app_origin}{result.return_to}", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        result.session_token,
        max_age=services.settings.session_absolute_timeout_seconds,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(OIDC_TX_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


@router.post("/logout", status_code=204, response_class=Response)
async def logout(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> Response:
    await services.sessions.revoke(
        uow.session, principal.session.id, RevokeReason.LOGOUT, user_id=principal.user_id
    )
    uow.record(
        AuditEvent(
            action="auth.logout",
            resource_type="session",
            resource_id=str(principal.session.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
        )
    )
    await uow.commit()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response
