"""Keyset pagination cursors: opaque, URL-safe encodings of ``(created_at, id)`` or of a version number."""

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


# The largest value of an ``integer`` column: a bigger number from a cursor would fail in the driver (a 500).
_INT4_MAX = 2_147_483_647


def encode_number_cursor(value: int) -> str:
    """A cursor for lists in descending order of a positive number (version numbers): the next page holds the
    items numbered below ``value``."""
    raw = json.dumps({"n": value}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


def decode_number_cursor(cursor: str) -> int:
    """The number of a cursor ``encode_number_cursor`` issued; anything else is ``invalid_cursor``."""
    invalid = ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    if len(cursor) > 200:
        raise invalid
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise invalid from exc
    value = data.get("n") if isinstance(data, dict) else None
    # bool is an int in Python: {"n": true} is not a number.
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= _INT4_MAX:
        raise invalid
    return value
