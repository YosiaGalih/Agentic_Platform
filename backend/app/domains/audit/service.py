"""Append-only, tamper-evident audit log.

Each entry stores ``entry_hash = HMAC-SHA256(key[hmac_key_id], prev_hash || canonical_json(entry))``.
Writers serialise on a transaction-scoped advisory lock so the chain is linear in ``seq`` order.
The HMAC key lives outside the database, so someone with database access alone cannot rewrite
history without breaking verification.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.logging import get_logger, redact
from app.core.request_context import current_client_ip, current_request_id
from app.core.secrets import Keyring

log = get_logger("kbt.audit")

GENESIS_HASH = bytes(32)
AUDIT_CHAIN_LOCK_KEY = 0x6B62_7441_7564_6974  # "kbtAudit"
_MAX_METADATA_STRING = 500
_MAX_METADATA_ITEMS = 50


class Outcome(StrEnum):
    SUCCESS = "SUCCESS"
    DENIED = "DENIED"
    FAILED = "FAILED"


class ActorType(StrEnum):
    USER = "USER"
    AGENT = "AGENT"
    SYSTEM = "SYSTEM"
    INTEGRATION = "INTEGRATION"
    ANONYMOUS = "ANONYMOUS"


@dataclass(frozen=True)
class AuditEvent:
    action: str
    resource_type: str
    outcome: Outcome
    actor_type: ActorType
    actor_user_id: uuid.UUID | None = None
    actor_session_id: uuid.UUID | None = None
    business_unit_id: uuid.UUID | None = None
    resource_id: str | None = None
    reason_code: str | None = None
    run_id: uuid.UUID | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


def sanitize_metadata(value: Any, *, _depth: int = 0) -> Any:
    """Redact secrets and coerce to JSON types that survive a JSONB round trip unchanged."""
    if _depth > 4:
        return "[TRUNCATED]"
    value = redact(value) if _depth == 0 else value
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, str):
        return value.replace("\x00", "")[:_MAX_METADATA_STRING]
    if isinstance(value, Mapping):
        items = list(value.items())[:_MAX_METADATA_ITEMS]
        return {str(k)[:100]: sanitize_metadata(v, _depth=_depth + 1) for k, v in items}
    if isinstance(value, list | tuple | set | frozenset):
        return [sanitize_metadata(v, _depth=_depth + 1) for v in list(value)[:_MAX_METADATA_ITEMS]]
    # floats, UUIDs, datetimes, enums ... are stored as strings (stable canonical form).
    return str(value)[:_MAX_METADATA_STRING]


def _normalise_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


@dataclass(frozen=True)
class AuditRecord:
    """The exact field set covered by the HMAC."""

    id: uuid.UUID
    occurred_at: datetime
    actor_type: str
    actor_user_id: uuid.UUID | None
    actor_session_id: uuid.UUID | None
    business_unit_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    reason_code: str | None
    request_id: str | None
    client_ip: str | None
    run_id: uuid.UUID | None
    safe_metadata: Any
    hmac_key_id: str

    def canonical_bytes(self) -> bytes:
        payload = {
            "v": 1,
            "id": str(self.id),
            "occurred_at": self.occurred_at.astimezone(UTC).isoformat(timespec="microseconds"),
            "actor_type": self.actor_type,
            "actor_user_id": _opt_str(self.actor_user_id),
            "actor_session_id": _opt_str(self.actor_session_id),
            "business_unit_id": _opt_str(self.business_unit_id),
            "action": self.action,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "request_id": self.request_id,
            "client_ip": self.client_ip,
            "run_id": _opt_str(self.run_id),
            "metadata": self.safe_metadata,
            "hmac_key_id": self.hmac_key_id,
        }
        return json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()


def _opt_str(value: object | None) -> str | None:
    return None if value is None else str(value)


def compute_entry_hash(key: bytes, prev_hash: bytes, record: AuditRecord) -> bytes:
    return hmac.new(key, prev_hash + record.canonical_bytes(), hashlib.sha256).digest()


_INSERT_SQL = text(
    """
    INSERT INTO app.audit_logs (
        id, occurred_at, actor_type, actor_user_id, actor_session_id, business_unit_id, action,
        resource_type, resource_id, outcome, reason_code, request_id, client_ip, run_id,
        safe_metadata, prev_hash, entry_hash, hmac_key_id
    ) VALUES (
        :id, :occurred_at, :actor_type, :actor_user_id, :actor_session_id, :business_unit_id, :action,
        :resource_type, :resource_id, :outcome, :reason_code, :request_id, CAST(:client_ip AS inet), :run_id,
        CAST(:safe_metadata AS jsonb), :prev_hash, :entry_hash, :hmac_key_id
    )
    """
)


class AuditWriter:
    def __init__(self, database: Any, keyring: Keyring, clock: Clock) -> None:
        self._db = database
        self._keyring = keyring
        self._clock = clock

    def _record_for(self, event: AuditEvent) -> AuditRecord:
        return AuditRecord(
            id=uuid.uuid4(),
            occurred_at=self._clock.now(),
            actor_type=event.actor_type.value,
            actor_user_id=event.actor_user_id,
            actor_session_id=event.actor_session_id,
            business_unit_id=event.business_unit_id,
            action=event.action,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            outcome=event.outcome.value,
            reason_code=event.reason_code,
            request_id=current_request_id(),
            client_ip=_normalise_ip(current_client_ip()),
            run_id=event.run_id,
            safe_metadata=sanitize_metadata(dict(event.metadata)),
            hmac_key_id=self._keyring.active_kid,
        )

    async def record_in(self, session: AsyncSession, event: AuditEvent) -> uuid.UUID:
        """Append within the caller's transaction (committed or rolled back with the business change)."""
        record = self._record_for(event)
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_CHAIN_LOCK_KEY})
        prev = (
            await session.execute(text("SELECT entry_hash FROM app.audit_logs ORDER BY seq DESC LIMIT 1"))
        ).scalar_one_or_none()
        prev_hash = bytes(prev) if prev is not None else GENESIS_HASH
        entry_hash = compute_entry_hash(self._keyring.active_key, prev_hash, record)
        await session.execute(
            _INSERT_SQL,
            {
                "id": record.id,
                "occurred_at": record.occurred_at,
                "actor_type": record.actor_type,
                "actor_user_id": record.actor_user_id,
                "actor_session_id": record.actor_session_id,
                "business_unit_id": record.business_unit_id,
                "action": record.action,
                "resource_type": record.resource_type,
                "resource_id": record.resource_id,
                "outcome": record.outcome,
                "reason_code": record.reason_code,
                "request_id": record.request_id,
                "client_ip": record.client_ip,
                "run_id": record.run_id,
                "safe_metadata": json.dumps(record.safe_metadata, ensure_ascii=False, allow_nan=False),
                "prev_hash": prev_hash,
                "entry_hash": entry_hash,
                "hmac_key_id": record.hmac_key_id,
            },
        )
        return record.id

    async def record_independent(self, event: AuditEvent) -> None:
        """Append in a dedicated transaction (for denials/failures whose request transaction rolls back).

        Never raises: the caller is already failing the request; an audit outage is logged loudly.
        """
        try:
            async with self._db.session() as session:
                await self.record_in(session, event)
                await session.commit()
        except Exception:
            log.exception("audit_write_failed", action=event.action, outcome=event.outcome.value)
