"""Publications for the tests, written straight into the database as a given connection."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from tests.support.video import DAY, HASH, insert_row


async def insert_publication(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    person: uuid.UUID,
    file: uuid.UUID,
    *,
    with_file: bool = True,
    **values: Any,
) -> uuid.UUID:
    """A request to publish this version of an asset; ``status`` brings what that state must also say.
    ``with_file`` is False before migration 0012."""
    publication = uuid.uuid4()
    source = await conn.fetchrow("SELECT asset_id, sha256 FROM app.asset_versions WHERE id = $1", file)
    assert source is not None
    row = {
        "id": publication,
        "business_unit_id": unit,
        "asset_id": source["asset_id"],
        "asset_version_id": file,
        "file_sha256": source["sha256"],
        "platform_key": "tiktok",
        "account_name": "@kopibukatutup",
        "caption": "Es kopi susu pagi ini ☕",
        "hashtags": ["kopi"],
        "visibility": "PUBLIC",
        "ai_label": True,
        "payload_hash": HASH,
        "status": "WAITING",
        "requested_by": person,
        "idempotency_key": f"publish-{publication}",
        "request_fingerprint": HASH,
        "created_at": DAY,
        "updated_at": DAY,
    }
    if values.get("status") in {"APPROVED", "PUBLISHED", "REMOVED"}:
        row |= {"approved_by": person, "approved_at": DAY, "step_up_at": DAY}
    if values.get("status") in {"PUBLISHED", "REMOVED"}:
        row |= {
            "published_at": DAY,
            "post_url": f"https://www.tiktok.com/@kopibukatutup/video/{publication.int}",
        }
    await insert_row(conn, "publications", row | values)
    if with_file and values.get("social_post_id") is None:  # a post's files are the test's to choose
        await insert_row(
            conn,
            "publication_files",
            {
                "publication_id": publication,
                "position": 1,
                "business_unit_id": unit,
                "asset_id": source["asset_id"],
                "asset_version_id": file,
                "file_sha256": source["sha256"],
            },
        )
    return publication


async def insert_caption(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, version: uuid.UUID, **values: Any
) -> uuid.UUID:
    caption = uuid.uuid4()
    row = {
        "id": caption,
        "business_unit_id": unit,
        "version_id": version,
        "platform_key": "tiktok",
        "requested_by": person,
        "status": "PENDING",
        "run_after": DAY,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "video_captions", row | values)
    return caption
