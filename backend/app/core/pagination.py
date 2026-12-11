"""Keyset pagination cursors: opaque, URL-safe encodings of ``(created_at, id)``."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import UTC, datetime

from app.core.errors import FieldError, ValidationFailed


def encode_cursor(created_at: datetime, task_id: uuid.UUID) -> str:
    raw = json.dumps({"t": created_at.astimezone(UTC).isoformat(), "i": str(task_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    invalid = ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    if len(cursor) > 200:
        raise invalid
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        created_at = datetime.fromisoformat(data["t"])
        task_id = uuid.UUID(data["i"])
    except (ValueError, KeyError, TypeError, UnicodeEncodeError, binascii.Error) as exc:
        raise invalid from exc
    if created_at.tzinfo is None:
        raise invalid
    return created_at, task_id
