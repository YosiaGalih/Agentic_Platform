"""Keyset cursors (``app.core.pagination``, used by tasks, runs, approvals, notifications, assets, projects
and brief versions) and the audit log's own cursor. A cursor comes back from the client, so anything but one
the server issued is a 400 ``invalid_cursor``: never a 500, never a query with a value the database cannot
take."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from app.core.errors import ValidationFailed
from app.core.pagination import decode_cursor, decode_number_cursor, encode_cursor, encode_number_cursor
from app.domains.audit import query as audit_query

SOME_ID = str(uuid.UUID(int=1))
NOON = "2026-12-12T12:00:00+00:00"


def raw_cursor(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def assert_invalid(error: pytest.ExceptionInfo[ValidationFailed]) -> None:
    assert [(e.field, e.code) for e in error.value.field_errors or []] == [("cursor", "invalid_cursor")]


def test_an_issued_cursor_round_trips_in_utc() -> None:
    created_at = datetime(2026, 12, 12, 17, 0, 0, 123456, tzinfo=timezone(timedelta(hours=7)))
    identifier = uuid.uuid4()
    decoded_at, decoded_id = decode_cursor(encode_cursor(created_at, identifier))
    assert (decoded_at, decoded_id) == (created_at, identifier)
    assert decoded_at.utcoffset() == timedelta(0)


def test_a_cursor_with_another_offset_is_read_in_utc() -> None:
    decoded_at, _ = decode_cursor(raw_cursor({"t": "2026-12-12T17:00:00+07:00", "i": SOME_ID}))
    assert decoded_at == datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    assert decoded_at.tzinfo is UTC


@pytest.mark.parametrize(
    "cursor",
    [
        pytest.param("bukan-kursor", id="not base64 json"),
        pytest.param("x" * 201, id="too long"),
        pytest.param("é", id="not ascii"),
        pytest.param(base64.urlsafe_b64encode(b"\xff\xfe{}").decode(), id="not utf-8"),
        pytest.param(raw_cursor([NOON, SOME_ID]), id="a list"),
        pytest.param(raw_cursor("t"), id="a string"),
        pytest.param(raw_cursor(5), id="a number"),
        pytest.param(raw_cursor(None), id="null"),
        pytest.param(raw_cursor({"t": NOON}), id="no id"),
        pytest.param(raw_cursor({"i": SOME_ID}), id="no time"),
        pytest.param(raw_cursor({"t": 5, "i": SOME_ID}), id="a numeric time"),
        pytest.param(raw_cursor({"t": NOON, "i": 5}), id="a numeric id"),
        pytest.param(raw_cursor({"t": NOON, "i": ["x"]}), id="a list id"),
        pytest.param(raw_cursor({"t": NOON, "i": {"hex": SOME_ID}}), id="an object id"),
        pytest.param(raw_cursor({"t": NOON, "i": "not-a-uuid"}), id="not a uuid"),
        pytest.param(raw_cursor({"t": "2026-12-12T12:00:00", "i": SOME_ID}), id="a naive time"),
        pytest.param(raw_cursor({"t": "0001-01-01T00:00:00+01:00", "i": SOME_ID}), id="before year 1 in utc"),
        pytest.param(raw_cursor({"t": "9999-12-31T23:59:59-01:00", "i": SOME_ID}), id="after 9999 in utc"),
    ],
)
def test_anything_but_an_issued_cursor_is_invalid(cursor: str) -> None:
    with pytest.raises(ValidationFailed) as error:
        decode_cursor(cursor)
    assert_invalid(error)


def test_an_issued_audit_cursor_round_trips() -> None:
    for seq in (1, 2**63 - 1):
        assert audit_query.decode_cursor(audit_query.encode_cursor(seq)) == seq


@pytest.mark.parametrize(
    "cursor",
    [
        pytest.param("bukan-kursor", id="not base64 json"),
        pytest.param(raw_cursor({"s": 0}), id="zero"),
        pytest.param(raw_cursor({"s": -1}), id="negative"),
        pytest.param(raw_cursor({"s": True}), id="a boolean"),
        pytest.param(raw_cursor({"s": 1.5}), id="a fraction"),
        pytest.param(raw_cursor({"s": "5"}), id="a string"),
        pytest.param(raw_cursor({"s": 2**63}), id="beyond bigint"),
        pytest.param(raw_cursor({"s": 10**60}), id="far beyond bigint"),
        pytest.param(raw_cursor([5]), id="a list"),
        pytest.param(raw_cursor(5), id="a number"),
    ],
)
def test_anything_but_an_issued_audit_cursor_is_invalid(cursor: str) -> None:
    with pytest.raises(ValidationFailed) as error:
        audit_query.decode_cursor(cursor)
    assert_invalid(error)


@pytest.mark.parametrize("number", [1, 37, 2_147_483_647])
def test_an_issued_number_cursor_round_trips(number: int) -> None:
    assert decode_number_cursor(encode_number_cursor(number)) == number


@pytest.mark.parametrize(
    "cursor",
    [
        pytest.param("bukan-kursor", id="not base64 json"),
        pytest.param("x" * 201, id="too long"),
        pytest.param(raw_cursor({"n": 0}), id="zero"),
        pytest.param(raw_cursor({"n": -3}), id="negative"),
        pytest.param(raw_cursor({"n": True}), id="a boolean"),
        pytest.param(raw_cursor({"n": 2.5}), id="a fraction"),
        pytest.param(raw_cursor({"n": "3"}), id="a string"),
        pytest.param(raw_cursor({"n": 2**31}), id="beyond integer"),
        pytest.param(raw_cursor({"v": 3}), id="another key"),
        pytest.param(raw_cursor([3]), id="a list"),
        pytest.param(raw_cursor(3), id="a number"),
        pytest.param(encode_cursor(datetime(2026, 12, 12, tzinfo=UTC), uuid.UUID(int=1)), id="a time cursor"),
    ],
)
def test_anything_but_an_issued_number_cursor_is_invalid(cursor: str) -> None:
    with pytest.raises(ValidationFailed) as error:
        decode_number_cursor(cursor)
    assert_invalid(error)
