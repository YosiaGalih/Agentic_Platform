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
    """The ``(created_at, id)`` of a cursor this module issued, the time in UTC. Anything else, whatever its
    shape, is ``invalid_cursor``: the cursor comes back from the client."""
    invalid = ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    if len(cursor) > 200:
        raise invalid
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if not (isinstance(data, dict) and isinstance(data.get("t"), str) and isinstance(data.get("i"), str)):
            raise invalid
        created_at = datetime.fromisoformat(data["t"])
        if created_at.tzinfo is None:
            raise invalid
        # A time that is not between years 1 and 9999 in UTC raises OverflowError here, not in the driver.
        created_at = created_at.astimezone(UTC)
        task_id = uuid.UUID(data["i"])
    except (ValueError, KeyError, TypeError, OverflowError, UnicodeEncodeError, binascii.Error) as exc:
        raise invalid from exc
    return created_at, task_id
