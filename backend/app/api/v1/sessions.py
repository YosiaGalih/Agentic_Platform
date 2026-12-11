"""The caller's own sessions: list and revoke."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import RevokedCount, SessionList, SessionOut
from app.core.errors import NotFound
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.identity.principal import Principal
from app.domains.identity.sessions import SESSION_COOKIE, RevokeReason

router = APIRouter(prefix="/sessions", tags=["sessions"])


def _event(principal: Principal, resource_id: str, metadata: dict[str, object]) -> AuditEvent:
    return AuditEvent(
        action="auth.session.revoke",
        resource_type="session",
        resource_id=resource_id,
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        metadata=metadata,
    )


@router.get("", response_model=SessionList)
async def list_sessions(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> SessionList:
    rows = await services.sessions.list_active(uow.session, principal.user_id)
    return SessionList(
        items=[
            SessionOut(
                id=row.id,
                created_at=row.created_at,
                last_seen_at=row.last_seen_at,
                expires_at=min(row.idle_expires_at, row.absolute_expires_at),
                mfa_authenticated=row.mfa_authenticated,
                ip_address=str(row.created_ip) if row.created_ip is not None else None,
                user_agent=row.user_agent,
                current=row.id == principal.session.id,
            )
            for row in rows
        ]
    )


@router.post("/revoke-others", response_model=RevokedCount)
async def revoke_other_sessions(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> RevokedCount:
    revoked = await services.sessions.revoke_all_for_user(
        uow.session, principal.user_id, RevokeReason.USER_REVOKED, except_session_id=principal.session.id
    )
    uow.record(_event(principal, str(principal.user_id), {"scope": "others", "revoked_sessions": revoked}))
    await uow.commit()
    return RevokedCount(revoked=revoked)


@router.post("/{session_id}/revoke", status_code=204, response_class=Response)
async def revoke_session(
    session_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> Response:
    revoked = await services.sessions.revoke(
        uow.session, session_id, RevokeReason.USER_REVOKED, user_id=principal.user_id
    )
    if not revoked:
        raise NotFound()  # someone else's session looks exactly like a missing one
    uow.record(_event(principal, str(session_id), {"scope": "single"}))
    await uow.commit()
    response = Response(status_code=204)
    if session_id == principal.session.id:
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response
