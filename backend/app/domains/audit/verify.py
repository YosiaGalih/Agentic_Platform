"""Verification of the audit hash chain (``python -m app.cli audit-verify``)."""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import Keyring
from app.domains.audit.service import GENESIS_HASH, AuditRecord, compute_entry_hash

_SELECT_SQL = text(
    """
    SELECT id, seq, occurred_at, actor_type, actor_user_id, actor_session_id, business_unit_id, action,
           resource_type, resource_id, outcome, reason_code, request_id, host(client_ip) AS client_ip,
           run_id, safe_metadata, prev_hash, entry_hash, hmac_key_id
    FROM app.audit_logs
    WHERE seq > :after
    ORDER BY seq
    LIMIT :batch
    """
)


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    entries_checked: int
    first_bad_seq: int | None = None
    reason: str | None = None


async def verify_chain(session: AsyncSession, keyring: Keyring, *, batch_size: int = 1000) -> VerifyResult:
    expected_prev = GENESIS_HASH
    checked = 0
    last_seq = 0
    while True:
        rows = (await session.execute(_SELECT_SQL, {"after": last_seq, "batch": batch_size})).mappings().all()
        if not rows:
            return VerifyResult(ok=True, entries_checked=checked)
        for row in rows:
            seq = int(row["seq"])
            if bytes(row["prev_hash"]) != expected_prev:
                return VerifyResult(False, checked, seq, "prev_hash does not link to the previous entry")
            key = keyring.key_for(row["hmac_key_id"])
            if key is None:
                return VerifyResult(False, checked, seq, f"unknown hmac key id {row['hmac_key_id']!r}")
            metadata = row["safe_metadata"]
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            record = AuditRecord(
                id=row["id"],
                occurred_at=row["occurred_at"],
                actor_type=row["actor_type"],
                actor_user_id=row["actor_user_id"],
                actor_session_id=row["actor_session_id"],
                business_unit_id=row["business_unit_id"],
                action=row["action"],
                resource_type=row["resource_type"],
                resource_id=row["resource_id"],
                outcome=row["outcome"],
                reason_code=row["reason_code"],
                request_id=row["request_id"],
                client_ip=row["client_ip"],
                run_id=row["run_id"],
                safe_metadata=metadata,
                hmac_key_id=row["hmac_key_id"],
            )
            recomputed = compute_entry_hash(key, expected_prev, record)
            if not hmac.compare_digest(recomputed, bytes(row["entry_hash"])):
                return VerifyResult(False, checked, seq, "entry_hash does not match the entry content")
            expected_prev = bytes(row["entry_hash"])
            checked += 1
            last_seq = seq
