"""Client video previews in tests (docs/phase-4/DESIGN.md section 5.11): linking a studio project to a client
video, and reading the previews and their jobs."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from tests.conftest import Harness
from tests.support.clients import CLIENT_PROJECTS, accepted_project
from tests.support.creative import Member, insert_asset, planned_project
from tests.support.delivery import render_version
from tests.support.media import Factory


async def link(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    studio_id: str,
) -> tuple[dict[str, Any], uuid.UUID]:
    """A new client project (no down payment) whose first video ``creative`` links to the studio project:
    (the client project, the video)."""
    _, project = await accepted_project(harness, sales, owner, client, dp_percent=0)
    video = await admin_db.fetchval(
        "SELECT id FROM app.client_project_videos WHERE client_project_id = $1 AND sequence = 1",
        uuid.UUID(project["id"]),
    )
    linked = await creative.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/videos/{video}/link-studio-project",
        json={"creative_project_id": studio_id},
    )
    assert linked.status_code == 200, linked.text
    return project, video


async def recorded_then_linked(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID, asyncpg.Record]:
    """A studio project with one version (recorded without the sandbox: its file is not in storage), then
    linked to a client video, which queues the version's preview: (client project, video, version,
    preview)."""
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    studio, storyboard = await planned_project(creative, owner, clip)
    version = await render_version(make_context, creative, studio["id"], storyboard["id"])
    project, video = await link(harness, sales, owner, creative, client, admin_db, studio["id"])
    [preview] = await previews_of(admin_db, version)
    return project, video, version, preview


async def previews_of(admin_db: asyncpg.Connection, version_id: uuid.UUID) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.client_video_previews WHERE asset_version_id = $1 ORDER BY created_at",
            version_id,
        )
    )


async def preview_row(admin_db: asyncpg.Connection, preview_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.client_video_previews WHERE id = $1", preview_id)
    assert row is not None
    return row


async def job_row(admin_db: asyncpg.Connection, preview_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT * FROM app.media_jobs WHERE kind = 'RENDER_PREVIEW' AND target_id = $1", preview_id
    )
    assert row is not None
    return row
