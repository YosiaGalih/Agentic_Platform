"""The audit HMAC covers every stored field; metadata is redacted before storage."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from app.domains.audit.service import GENESIS_HASH, AuditRecord, compute_entry_hash, sanitize_metadata

KEY = b"k" * 32


def _record(**overrides: object) -> AuditRecord:
    base = AuditRecord(
        id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        occurred_at=datetime(2026, 12, 11, 8, 30, 0, 123456, tzinfo=UTC),
        actor_type="USER",
        actor_user_id=uuid.UUID("00000000-0000-4000-8000-000000000002"),
        actor_session_id=None,
        business_unit_id=None,
        action="task.create",
        resource_type="task",
        resource_id="abc",
        outcome="SUCCESS",
        reason_code=None,
        request_id="req-1",
        client_ip="203.0.113.7",
        run_id=None,
        safe_metadata={"priority": 3},
        hmac_key_id="k1",
    )
    return dataclasses.replace(base, **overrides)  # type: ignore[arg-type]


def test_hash_is_deterministic() -> None:
    assert compute_entry_hash(KEY, GENESIS_HASH, _record()) == compute_entry_hash(
        KEY, GENESIS_HASH, _record()
    )


def test_every_field_and_the_previous_hash_change_the_hash() -> None:
    reference = compute_entry_hash(KEY, GENESIS_HASH, _record())
    changes = {
        "occurred_at": datetime(2026, 12, 11, 8, 30, 0, 123457, tzinfo=UTC),
        "actor_type": "SYSTEM",
        "actor_user_id": None,
        "action": "task.delete",
        "resource_id": "abd",
        "outcome": "DENIED",
        "reason_code": "x",
        "request_id": "req-2",
        "client_ip": "203.0.113.8",
        "safe_metadata": {"priority": 4},
        "hmac_key_id": "k2",
    }
    for name, value in changes.items():
        assert compute_entry_hash(KEY, GENESIS_HASH, _record(**{name: value})) != reference, name
    assert compute_entry_hash(KEY, b"\x01" * 32, _record()) != reference
    assert compute_entry_hash(b"j" * 32, GENESIS_HASH, _record()) != reference


def test_metadata_is_redacted_and_bounded() -> None:
    cleaned = sanitize_metadata(
        {
            "authorization": "Bearer abcdefghijklmnop",
            "note": "x" * 2000,
            "nested": {"a": {"b": {"c": {"d": {"e": "deep"}}}}},
            "nul": "a\x00b",
            "when": datetime(2026, 1, 1, tzinfo=UTC),
        }
    )
    assert cleaned["authorization"] == "[REDACTED]"
    assert len(cleaned["note"]) == 500
    assert cleaned["nul"] == "ab"
    assert cleaned["when"] == "2026-01-01 00:00:00+00:00"
    assert "[TRUNCATED]" in str(cleaned["nested"])
