"""Server-side sessions.

The browser holds an opaque random token (``__Host-session`` cookie, 256 bits). The database stores
only its SHA-256, so a database leak does not yield usable sessions. Sessions expire after an idle
period and an absolute lifetime, and are revoked on logout, rotation, role change and suspension.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Update

from app.core.clock import Clock
from app.core.config import Settings
from app.domains.identity.policy import ROLES, RoleCode, ScopeType
from app.domains.identity.principal import Actor, Principal, RoleGrant, SessionInfo, effective_grants
from app.infrastructure.models import BusinessUnit, User, UserRole, UserSession

SESSION_COOKIE = "__Host-session"
_TOKEN_RE = re.compile(r"\A[A-Za-z0-9_-]{43}\Z")
_MAX_USER_AGENT = 300
_MAX_AMR_VALUES = 10


class RevokeReason(StrEnum):
    LOGOUT = "LOGOUT"
    USER_REVOKED = "USER_REVOKED"
    ADMIN_REVOKED = "ADMIN_REVOKED"
    ROLE_CHANGED = "ROLE_CHANGED"
    USER_SUSPENDED = "USER_SUSPENDED"
    SESSION_ROTATED = "SESSION_ROTATED"
    EXPIRED = "EXPIRED"


class SessionInvalid(Exception):
    """The presented session cannot authenticate (reason: unknown, revoked, expired, user_inactive)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def is_well_formed_token(token: str | None) -> bool:
    return token is not None and _TOKEN_RE.fullmatch(token) is not None


@dataclass(frozen=True)
class SessionPolicy:
    idle_timeout: timedelta
    absolute_timeout: timedelta
    touch_interval: timedelta
    step_up_max_age: timedelta

    @classmethod
    def from_settings(cls, settings: Settings) -> SessionPolicy:
        return cls(
            idle_timeout=timedelta(seconds=settings.session_idle_timeout_seconds),
            absolute_timeout=timedelta(seconds=settings.session_absolute_timeout_seconds),
            touch_interval=timedelta(seconds=settings.session_touch_interval_seconds),
            step_up_max_age=timedelta(seconds=settings.step_up_max_age_seconds),
        )


def _parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _clean_user_agent(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = "".join(ch for ch in value if ch.isprintable())
    return cleaned[:_MAX_USER_AGENT] or None


def grant_from_row(row: UserRole) -> RoleGrant | None:
    """A role grant, or None for rows that violate the policy (unknown role, a global-only role scoped
    to a unit): those are ignored (fail closed)."""
    try:
        role = RoleCode(row.role_code)
        scope = ScopeType(row.scope_type)
    except ValueError:
        return None
    if ROLES[role].global_only and scope is not ScopeType.GLOBAL:
        return None
    return RoleGrant(grant_id=row.id, role=role, scope_type=scope, business_unit_id=row.business_unit_id)


async def load_grants(db: AsyncSession, user_id: uuid.UUID) -> tuple[RoleGrant, ...]:
    """Role grants of a user (policy-violating rows ignored)."""
    rows = (await db.execute(select(UserRole).where(UserRole.user_id == user_id))).scalars().all()
    return tuple(grant for row in rows if (grant := grant_from_row(row)) is not None)


async def load_grants_of_active_users(db: AsyncSession) -> dict[uuid.UUID, tuple[RoleGrant, ...]]:
    """Role grants of every ACTIVE user (used to find who may decide an approval)."""
    rows = (
        (
            await db.execute(
                select(UserRole).join(User, User.id == UserRole.user_id).where(User.status == "ACTIVE")
            )
        )
        .scalars()
        .all()
    )
    grants: dict[uuid.UUID, list[RoleGrant]] = {}
    for row in rows:
        grant = grant_from_row(row)
        if grant is not None:
            grants.setdefault(row.user_id, []).append(grant)
    return {user_id: tuple(items) for user_id, items in grants.items()}


async def active_business_unit_ids(db: AsyncSession) -> frozenset[uuid.UUID]:
    rows = (await db.execute(select(BusinessUnit.id).where(BusinessUnit.is_active.is_(True)))).scalars().all()
    return frozenset(rows)


async def active_actor(db: AsyncSession, user_id: uuid.UUID) -> Actor | None:
    """What an ACTIVE user may do, every role counted: for a consent they gave with a step-up and that holds
    without a session of theirs (an automation). None for anyone else."""
    grants = (await load_grants_of_active_users(db)).get(user_id)
    if grants is None:
        return None
    return Actor(user_id, grants, await active_business_unit_ids(db))


class SessionService:
    def __init__(self, policy: SessionPolicy, clock: Clock) -> None:
        self.policy = policy
        self._clock = clock

    async def create(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        auth_time: datetime,
        mfa_authenticated: bool,
        amr: Sequence[str],
        client_ip: str | None,
        user_agent: str | None,
    ) -> tuple[str, UserSession]:
        now = self._clock.now()
        token = new_session_token()
        absolute = now + self.policy.absolute_timeout
        row = UserSession(
            id=uuid.uuid4(),
            user_id=user_id,
            token_hash=hash_session_token(token),
            created_at=now,
            last_seen_at=now,
            idle_expires_at=min(now + self.policy.idle_timeout, absolute),
            absolute_expires_at=absolute,
            auth_time=min(auth_time, now),
            mfa_authenticated=mfa_authenticated,
            amr=[str(v)[:40] for v in amr][:_MAX_AMR_VALUES],
            created_ip=_parse_ip(client_ip),
            user_agent=_clean_user_agent(user_agent),
            revoked_at=None,
            revoke_reason=None,
        )
        db.add(row)
        await db.flush()
        return token, row

    async def resolve(self, db: AsyncSession, token: str) -> Principal:
        """Authenticate a session token and build the request principal (touches the idle timer)."""
        if not is_well_formed_token(token):
            raise SessionInvalid("unknown")
        result = (
            await db.execute(
                select(UserSession, User)
                .join(User, User.id == UserSession.user_id)
                .where(UserSession.token_hash == hash_session_token(token))
            )
        ).one_or_none()
        if result is None:
            raise SessionInvalid("unknown")
        session, user = result
        now = self._clock.now()
        if session.revoked_at is not None:
            raise SessionInvalid("revoked")
        if now >= session.idle_expires_at or now >= session.absolute_expires_at:
            raise SessionInvalid("expired")
        if user.status != "ACTIVE":
            raise SessionInvalid("user_inactive")
        if now - session.last_seen_at >= self.policy.touch_interval:
            session.last_seen_at = now
            session.idle_expires_at = min(now + self.policy.idle_timeout, session.absolute_expires_at)
            await db.flush()

        grants = effective_grants(await load_grants(db, user.id), mfa_authenticated=session.mfa_authenticated)
        return Principal(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            session=SessionInfo(
                id=session.id,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                idle_expires_at=session.idle_expires_at,
                absolute_expires_at=session.absolute_expires_at,
                auth_time=session.auth_time,
                mfa_authenticated=session.mfa_authenticated,
            ),
            grants=grants,
            active_business_unit_ids=await active_business_unit_ids(db),
        )

    def has_fresh_mfa(self, principal: Principal) -> bool:
        session = principal.session
        return (
            session.mfa_authenticated and self._clock.now() - session.auth_time <= self.policy.step_up_max_age
        )

    async def revoke(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        reason: RevokeReason,
        *,
        user_id: uuid.UUID | None = None,
    ) -> bool:
        stmt = update(UserSession).where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        if user_id is not None:
            stmt = stmt.where(UserSession.user_id == user_id)
        revoked = await self._execute_revoke(db, stmt, reason)
        return revoked > 0

    async def revoke_by_token(self, db: AsyncSession, token: str, reason: RevokeReason) -> uuid.UUID | None:
        if not is_well_formed_token(token):
            return None
        stmt = update(UserSession).where(
            UserSession.token_hash == hash_session_token(token), UserSession.revoked_at.is_(None)
        )
        ids = (
            (
                await db.execute(
                    stmt.values(revoked_at=self._clock.now(), revoke_reason=reason.value)
                    .returning(UserSession.id)
                    .execution_options(synchronize_session=False)
                )
            )
            .scalars()
            .all()
        )
        return ids[0] if ids else None

    async def revoke_all_for_user(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        reason: RevokeReason,
        *,
        except_session_id: uuid.UUID | None = None,
    ) -> int:
        stmt = update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        if except_session_id is not None:
            stmt = stmt.where(UserSession.id != except_session_id)
        return await self._execute_revoke(db, stmt, reason)

    async def _execute_revoke(self, db: AsyncSession, stmt: Update, reason: RevokeReason) -> int:
        ids = (
            (
                await db.execute(
                    stmt.values(revoked_at=self._clock.now(), revoke_reason=reason.value)
                    .returning(UserSession.id)
                    .execution_options(synchronize_session=False)
                )
            )
            .scalars()
            .all()
        )
        return len(ids)

    async def list_active(self, db: AsyncSession, user_id: uuid.UUID) -> list[UserSession]:
        now = self._clock.now()
        rows = await db.execute(
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.idle_expires_at > now,
                UserSession.absolute_expires_at > now,
            )
            .order_by(UserSession.last_seen_at.desc())
            .limit(100)
        )
        return list(rows.scalars().all())
