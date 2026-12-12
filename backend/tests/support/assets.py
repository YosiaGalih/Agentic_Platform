"""The asset library in integration tests: error and audit readers, signed GETs against the test storage, and
assets the API cannot create yet (render outputs are written by the media worker, Task 12)."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx

from tests.support.storage import TestStorage

ASSETS = "/api/v1/assets"


def error_of(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def field_errors(response: httpx.Response) -> list[tuple[str, str]]:
    """The (field, code) pairs of a 400 ``VALIDATION_FAILED``."""
    assert error_of(response) == (400, "VALIDATION_FAILED"), response.text
    return [(error["field"], error["code"]) for error in response.json()["field_errors"]]


async def last_denial(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> tuple[str, str, str | None]:
    """The reason, attempted action and permission of the user's newest ``authz.denied`` event."""
    row = await admin_db.fetchrow(
        "SELECT reason_code, safe_metadata->>'attempted_action' AS attempted, "
        "safe_metadata->>'permission' AS permission FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND actor_user_id = $1 ORDER BY seq DESC LIMIT 1",
        user_id,
    )
    assert row is not None, "the denial was not audited"
    return row["reason_code"], row["attempted"], row["permission"]


async def asset_events(admin_db: asyncpg.Connection, asset_id: uuid.UUID | str, *actions: str) -> list[Any]:
    """The asset's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs "
        "WHERE resource_type = 'asset' AND resource_id = $1 AND action = ANY($2::text[]) ORDER BY seq",
        str(asset_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]


async def all_audit_text(admin_db: asyncpg.Connection) -> str:
    """Every audit row as text, to check that no signed URL or signature was ever written."""
    rows = await admin_db.fetch("SELECT row_to_json(a)::text AS row FROM app.audit_logs a")
    return "\n".join(row["row"] for row in rows)


async def fetch_signed(storage: TestStorage, url: str, **headers: str) -> httpx.Response:
    """GET a signed URL as a browser would, through the test storage's endpoint (the URL names the public
    origin, which the edge forwards to storage)."""
    parts = urlsplit(url)
    async with httpx.AsyncClient(trust_env=False, timeout=60.0) as browser:
        return await browser.get(
            f"{storage.endpoint_url}{parts.path}?{parts.query}", headers={"Host": parts.netloc, **headers}
        )


def signed_query(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def insert_render_output(admin_db: asyncpg.Connection, unit: uuid.UUID) -> uuid.UUID:
    asset_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_at, updated_at) "
        "VALUES ($1, $2, 'RENDER_OUTPUT', 'Video profil v1', 'READY', 'RENDERED', now(), now())",
        asset_id,
        unit,
    )
    return asset_id
