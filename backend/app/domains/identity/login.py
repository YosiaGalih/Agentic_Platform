"""Browser login: OIDC Authorization Code + PKCE, bound to the browser, ending in a server-side session."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.config import Settings
from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.oidc import IdTokenClaims, OidcClient, OidcError, new_pkce_pair
from app.domains.identity.policy import ROLES
from app.domains.identity.sessions import RevokeReason, SessionService, load_grants
from app.infrastructure.db import Database
from app.infrastructure.models import User

log = get_logger("kbt.login")

OIDC_TX_COOKIE = "__Host-oidc_tx"
LOGIN_ERROR_CODES = frozenset(
    {
        "invalid_state",
        "idp_error",
        "login_failed",
        "access_denied",
        "mfa_required",
        "rate_limited",
        "unavailable",
    }
)
_RETURN_TO_RE = re.compile(r"\A/[A-Za-z0-9\-._~!$&'()*+,;=:@/%?#]*\Z")
_MAX_RETURN_TO = 512
_IDP_ERROR_RE = re.compile(r"\A[a-z_]{1,40}\Z")
_UNAVAILABLE_REASONS = frozenset({"discovery_failed", "jwks_fetch_failed", "token_exchange_failed"})
_DENIAL_CODES = frozenset({"access_denied", "mfa_required"})


def sanitize_return_to(value: str | None) -> str:
    """Accept only a same-origin absolute path; anything else becomes ``/`` (open-redirect defence)."""
    if not value or len(value) > _MAX_RETURN_TO:
        return "/"
    if value.startswith("//") or value.startswith("/\\") or not _RETURN_TO_RE.fullmatch(value):
        return "/"
    if value.startswith("/api/") or value == "/login" or value.startswith("/login?"):
        return "/"
    return value


class LoginError(Exception):
    """A login failure. ``code`` is shown to the user (``/login?error=``); ``reason`` is logged/audited."""

    def __init__(self, code: str, reason: str, *, user_id: uuid.UUID | None = None) -> None:
        self.code = code if code in LOGIN_ERROR_CODES else "login_failed"
        self.reason = reason
        self.user_id = user_id
        super().__init__(f"{code}:{reason}")


@dataclass(frozen=True)
class LoginTransaction:
    nonce: str
    code_verifier: str
    return_to: str
    step_up: bool
    created_at: float
    browser_binding: str

    def dumps(self) -> str:
        return json.dumps(
            {
                "v": 1,
                "nonce": self.nonce,
                "code_verifier": self.code_verifier,
                "return_to": self.return_to,
                "step_up": self.step_up,
                "created_at": self.created_at,
                "browser_binding": self.browser_binding,
            }
        )

    @classmethod
    def loads(cls, raw: bytes | str) -> LoginTransaction:
        data = json.loads(raw)
        return cls(
            nonce=str(data["nonce"]),
            code_verifier=str(data["code_verifier"]),
            return_to=sanitize_return_to(str(data["return_to"])),
            step_up=bool(data["step_up"]),
            created_at=float(data["created_at"]),
            browser_binding=str(data["browser_binding"]),
        )


@dataclass(frozen=True)
class LoginStart:
    redirect_url: str
    tx_cookie: str


@dataclass(frozen=True)
class LoginSuccess:
    session_token: str
    return_to: str
    user_id: uuid.UUID


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _email_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return email.rsplit("@", 1)[1].lower()[:100]


class LoginService:
    def __init__(
        self,
        *,
        settings: Settings,
        oidc: OidcClient,
        redis: Redis,
        database: Database,
        audit: AuditWriter,
        sessions: SessionService,
        clock: Clock,
    ) -> None:
        self._settings = settings
        self._oidc = oidc
        self._redis = redis
        self._db = database
        self._audit = audit
        self._sessions = sessions
        self._clock = clock

    @staticmethod
    def _tx_key(state: str) -> str:
        return f"oidc:tx:{_sha256_hex(state)}"

    # ------------------------------------------------------------------ begin
    async def begin(self, *, return_to: str | None, step_up: bool) -> LoginStart:
        try:
            metadata = await self._oidc.metadata()
        except OidcError as exc:
            log.warning("login_begin_failed", reason=exc.reason)
            raise LoginError("unavailable", exc.reason) from exc
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = new_pkce_pair()
        tx_cookie = secrets.token_urlsafe(32)
        transaction = LoginTransaction(
            nonce=nonce,
            code_verifier=verifier,
            return_to=sanitize_return_to(return_to),
            step_up=step_up,
            created_at=self._clock.now().timestamp(),
            browser_binding=_sha256_hex(tx_cookie),
        )
        try:
            stored = await self._redis.set(
                self._tx_key(state),
                transaction.dumps(),
                ex=self._settings.oidc_transaction_ttl_seconds,
                nx=True,
            )
        except (RedisError, OSError) as exc:
            log.error("login_state_store_unavailable", error_type=type(exc).__name__)
            raise LoginError("unavailable", "state_store_unavailable") from exc
        if not stored:
            raise LoginError("unavailable", "state_collision")
        url = self._oidc.authorization_url(
            metadata,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            max_age=0 if step_up else self._settings.session_absolute_timeout_seconds,
            force_login=step_up,
        )
        return LoginStart(redirect_url=url, tx_cookie=tx_cookie)

    # ------------------------------------------------------------------ complete
    async def complete(
        self,
        *,
        state: str | None,
        code: str | None,
        iss: str | None,
        error: str | None,
        tx_cookie: str | None,
        current_session_token: str | None,
        client_ip: str | None,
        user_agent: str | None,
    ) -> LoginSuccess:
        transaction = await self._consume_transaction(state, tx_cookie)
        try:
            return await self._complete(
                transaction,
                code=code,
                iss=iss,
                error=error,
                current_session_token=current_session_token,
                client_ip=client_ip,
                user_agent=user_agent,
            )
        except LoginError as exc:
            log.warning("login_failed", code=exc.code, reason=exc.reason)
            await self._audit.record_independent(
                AuditEvent(
                    action="auth.login",
                    resource_type="session",
                    outcome=Outcome.DENIED if exc.code in _DENIAL_CODES else Outcome.FAILED,
                    actor_type=ActorType.USER if exc.user_id else ActorType.ANONYMOUS,
                    actor_user_id=exc.user_id,
                    reason_code=exc.reason,
                    metadata={"step_up": transaction.step_up},
                )
            )
            raise

    async def _consume_transaction(self, state: str | None, tx_cookie: str | None) -> LoginTransaction:
        # Not audited: unauthenticated noise before a valid transaction exists is only logged
        # (an audit entry per forged callback would let anyone flood the audit chain).
        if not state or len(state) > 256:
            raise LoginError("invalid_state", "state_missing")
        try:
            raw = await self._redis.getdel(self._tx_key(state))
        except (RedisError, OSError) as exc:
            log.error("login_state_store_unavailable", error_type=type(exc).__name__)
            raise LoginError("unavailable", "state_store_unavailable") from exc
        if raw is None:
            log.warning("login_failed", code="invalid_state", reason="state_unknown")
            raise LoginError("invalid_state", "state_unknown")
        try:
            transaction = LoginTransaction.loads(raw)
        except (ValueError, KeyError, TypeError) as exc:
            raise LoginError("invalid_state", "state_corrupt") from exc
        if not tx_cookie or not hmac.compare_digest(_sha256_hex(tx_cookie), transaction.browser_binding):
            log.warning("login_failed", code="invalid_state", reason="browser_binding_mismatch")
            raise LoginError("invalid_state", "browser_binding_mismatch")
        return transaction

    async def _complete(
        self,
        transaction: LoginTransaction,
        *,
        code: str | None,
        iss: str | None,
        error: str | None,
        current_session_token: str | None,
        client_ip: str | None,
        user_agent: str | None,
    ) -> LoginSuccess:
        settings = self._settings
        if error is not None:
            safe_error = error if _IDP_ERROR_RE.fullmatch(error) else "unknown"
            raise LoginError(
                "access_denied" if safe_error == "access_denied" else "idp_error", f"idp_{safe_error}"
            )
        # RFC 9207: when the provider identifies itself, it must be the configured issuer (mix-up defence).
        if iss is not None and iss != settings.oidc_issuer:
            raise LoginError("login_failed", "iss_mismatch")
        if not code or len(code) > 2048:
            raise LoginError("login_failed", "code_missing")

        created = datetime.fromtimestamp(transaction.created_at, tz=UTC)
        require_auth_after = (
            created
            if transaction.step_up
            else created - timedelta(seconds=settings.session_absolute_timeout_seconds)
        )
        try:
            metadata = await self._oidc.metadata()
            id_token = await self._oidc.exchange_code(
                metadata, code=code, code_verifier=transaction.code_verifier
            )
            claims = await self._oidc.validate_id_token(
                id_token, expected_nonce=transaction.nonce, require_auth_after=require_auth_after
            )
        except OidcError as exc:
            raise LoginError(
                "unavailable" if exc.reason in _UNAVAILABLE_REASONS else "login_failed", exc.reason
            ) from exc
        mfa = self._oidc.is_mfa(claims)

        async with self._db.session() as db:
            uow = UnitOfWork(db, self._audit)
            user, first_login = await self._resolve_user(uow, claims)
            if user.status == "SUSPENDED":
                raise LoginError("access_denied", "user_suspended", user_id=user.id)
            if user.status != "ACTIVE":
                raise LoginError("access_denied", "user_not_active", user_id=user.id)
            grants = await load_grants(db, user.id)
            if not mfa and (transaction.step_up or any(ROLES[g.role].requires_mfa for g in grants)):
                raise LoginError("mfa_required", "mfa_required", user_id=user.id)

            rotated = None
            if current_session_token:
                rotated = await self._sessions.revoke_by_token(
                    db, current_session_token, RevokeReason.SESSION_ROTATED
                )
            token, session = await self._sessions.create(
                db,
                user_id=user.id,
                auth_time=claims.auth_time,
                mfa_authenticated=mfa,
                amr=claims.amr,
                client_ip=client_ip,
                user_agent=user_agent,
            )
            now = self._clock.now()
            user.last_login_at = now
            user.updated_at = now
            uow.record(
                AuditEvent(
                    action="auth.login",
                    resource_type="session",
                    resource_id=str(session.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=user.id,
                    actor_session_id=session.id,
                    metadata={
                        "mfa": mfa,
                        "amr": list(claims.amr),
                        "step_up": transaction.step_up,
                        "first_login": first_login,
                        "rotated_session_id": str(rotated) if rotated else None,
                    },
                )
            )
            await uow.commit()
        return LoginSuccess(session_token=token, return_to=transaction.return_to, user_id=user.id)

    async def _resolve_user(self, uow: UnitOfWork, claims: IdTokenClaims) -> tuple[User, bool]:
        """Find the user bound to (issuer, subject); otherwise bind a matching, verified invitation."""
        db = uow.session
        issuer = self._settings.oidc_issuer
        user = (
            await db.execute(
                select(User).where(User.identity_issuer == issuer, User.identity_subject == claims.subject)
            )
        ).scalar_one_or_none()
        if user is not None:
            return user, False

        # Binding an invitation by e-mail is only safe when the IdP vouches for the address.
        if not claims.email or not claims.email_verified:
            raise LoginError("access_denied", "unknown_identity_unverified_email")
        invited = (
            await db.execute(
                select(User)
                .where(
                    func.lower(User.email) == func.lower(claims.email),
                    User.status == "INVITED",
                    User.identity_subject.is_(None),
                    User.identity_issuer == issuer,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if invited is None:
            log.warning("login_unknown_identity", email_domain=_email_domain(claims.email))
            raise LoginError("access_denied", "unknown_identity")
        now = self._clock.now()
        invited.identity_subject = claims.subject
        invited.status = "ACTIVE"
        invited.updated_at = now
        if claims.name and invited.display_name == invited.email:
            invited.display_name = claims.name
        await db.flush()
        uow.record(
            AuditEvent(
                action="user.activate",
                resource_type="user",
                resource_id=str(invited.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=invited.id,
                metadata={"via": "invitation"},
            )
        )
        return invited, True
