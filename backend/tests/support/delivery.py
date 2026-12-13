"""Delivery links in integration tests: an approved project whose inputs' rights are decided, and the API
calls that make, list, revoke and redeem its links."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

from tests.conftest import Harness, SeededUser, login
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    insert_asset,
    planned_project,
    request_render,
)
from tests.support.media import Factory
from tests.support.versions import record_version


def deliveries(project_id: str) -> str:
    return f"{PROJECTS}/{project_id}/deliveries"


def redeem_path(link_id: uuid.UUID | str) -> str:
    return f"/api/v1/deliveries/{link_id}/redeem"


async def render_version(
    make_context: Factory, creative: Member, project_id: str, storyboard_id: str
) -> uuid.UUID:
    """Request a render and let the media worker record its version: the project then waits in REVIEW."""
    response = await request_render(creative.client, project_id, storyboard_id)
    assert response.status_code == 202, response.text
    return await record_version(make_context(), uuid.UUID(response.json()["render"]["id"]))


async def approve(owner: Member, project_id: str, version_id: uuid.UUID) -> dict[str, Any]:
    response = await owner.client.post(
        f"{PROJECTS}/{project_id}/versions/{version_id}/decisions", json={"decision": "APPROVE"}
    )
    assert response.status_code == 201, response.text
    return dict(response.json()["project"])


async def approved_project(
    make_context: Factory,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    *,
    rights: str = "CONFIRMED",
) -> tuple[dict[str, Any], dict[str, Any], uuid.UUID, StoredAsset]:
    """A project of ``creative``'s unit whose first version (one clip, its rights ``rights``) ``owner``
    approved. Returns the project, its storyboard, the version and the clip."""
    clip = await insert_asset(admin_db, creative.unit, creative.user.id, rights=rights)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await render_version(make_context, creative, project["id"], storyboard["id"])
    return await approve(owner, project["id"], version), storyboard, version, clip


async def create_link(client: httpx.AsyncClient, project_id: str, **body: Any) -> httpx.Response:
    return await client.post(deliveries(project_id), json=body)


async def new_link(client: httpx.AsyncClient, project_id: str, **body: Any) -> tuple[dict[str, Any], str]:
    """A link made through the API: its description and the secret from its URL."""
    response = await create_link(client, project_id, **body)
    assert response.status_code == 201, response.text
    created = response.json()
    return dict(created["link"]), secret_of(created["url"])


def secret_of(url: str) -> str:
    """The secret of a link's URL: everything after '#'."""
    return url.split("#", 1)[1]


async def redeem(client: httpx.AsyncClient, link_id: uuid.UUID | str, secret: str) -> httpx.Response:
    return await client.post(redeem_path(link_id), json={"secret": secret})


async def stale_client(harness: Harness, user: SeededUser) -> httpx.AsyncClient:
    """``user`` signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    client = harness.client()
    await login(harness, client, user, auth_age_seconds=20 * 60)
    return client


async def link_row(admin_db: asyncpg.Connection, link_id: uuid.UUID | str) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.delivery_links WHERE id = $1", uuid.UUID(str(link_id)))
    assert row is not None
    return row


async def link_events(admin_db: asyncpg.Connection, link_id: uuid.UUID | str, *actions: str) -> list[Any]:
    """The link's audit events with the given actions, oldest first: (action, outcome, actor type, actor,
    reason, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, outcome, actor_type, actor_user_id, reason_code, safe_metadata FROM app.audit_logs "
        "WHERE resource_type = 'delivery_link' AND resource_id = $1 AND action = ANY($2::text[]) "
        "ORDER BY seq",
        str(link_id),
        list(actions),
    )
    return [
        (
            row["action"],
            row["outcome"],
            row["actor_type"],
            row["actor_user_id"],
            row["reason_code"],
            row["safe_metadata"],
        )
        for row in rows
    ]
