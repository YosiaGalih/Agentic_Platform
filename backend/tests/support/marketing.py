"""Posts of the content calendar for the tests, written straight into the database as a given connection."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import asyncpg

from tests.support.creative import insert_asset
from tests.support.publishing import insert_publication
from tests.support.video import DAY, insert_row


async def insert_post(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, **values: Any
) -> uuid.UUID:
    post = uuid.uuid4()
    row = {
        "id": post,
        "business_unit_id": unit,
        "status": "DRAFT",
        "title": "Es kopi susu pagi",
        "platform_key": "instagram",
        "account_name": "@kopibukatutup",
        "planned_at": DAY,
        "caption": "Es kopi susu pagi ini ☕",
        "hashtags": ["kopi"],
        "visibility": "PUBLIC",
        "created_by": person,
        "updated_by": person,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "social_posts", row | values)
    return post


async def insert_post_asset(
    conn: asyncpg.Connection, unit: uuid.UUID, post: uuid.UUID, file: uuid.UUID, position: int = 1
) -> None:
    asset = await conn.fetchval("SELECT asset_id FROM app.asset_versions WHERE id = $1", file)
    await insert_row(
        conn,
        "social_post_assets",
        {
            "post_id": post,
            "position": position,
            "business_unit_id": unit,
            "asset_id": asset,
            "asset_version_id": file,
        },
    )


async def insert_copy(
    conn: asyncpg.Connection, unit: uuid.UUID, file: uuid.UUID, status: str = "READY", **values: Any
) -> uuid.UUID:
    """The copy of a photo that goes out, as the media worker leaves it."""
    copy = uuid.uuid4()
    row: dict[str, Any] = {
        "id": copy,
        "business_unit_id": unit,
        "asset_version_id": file,
        "status": status,
        "created_at": DAY,
        "updated_at": DAY,
    }
    if status == "READY":
        row |= {
            "storage_key": f"photo-copies/{unit}/{copy}.jpg",
            "sha256": hashlib.sha256(copy.bytes).hexdigest(),
            "size_bytes": 1000,
            "width": 1080,
            "height": 1350,
        }
    if status == "FAILED":
        row |= {"error_code": "TEST_REASON"}
    await insert_row(conn, "photo_copies", row | values)
    return copy


async def insert_publication_file(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    publication: uuid.UUID,
    file: uuid.UUID,
    position: int = 1,
    copy: uuid.UUID | None = None,
    **values: Any,
) -> None:
    source = await conn.fetchrow("SELECT asset_id, sha256 FROM app.asset_versions WHERE id = $1", file)
    assert source is not None
    copied = (
        None
        if copy is None
        else await conn.fetchval("SELECT sha256 FROM app.photo_copies WHERE id = $1", copy)
    )
    row = {
        "publication_id": publication,
        "position": position,
        "business_unit_id": unit,
        "asset_id": source["asset_id"],
        "asset_version_id": file,
        "file_sha256": source["sha256"],
        "photo_copy_id": copy,
        "copy_sha256": copied,
    }
    await insert_row(conn, "publication_files", row | values)


async def insert_sent_post(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, status: str = "PUBLISHED", **values: Any
) -> uuid.UUID:
    """A post with a publication in ``status``; ``values`` are the post's, but for ``published_at``."""
    published = {name: values.pop(name) for name in ("published_at",) if name in values}
    photo = (await insert_asset(conn, unit, person, kind="IMAGE", rights="CONFIRMED")).version_id
    post = await insert_post(conn, unit, person, **values)
    await insert_post_asset(conn, unit, post, photo)
    await insert_publication(
        conn,
        unit,
        person,
        photo,
        platform_key="instagram",
        people_confirmed=True,
        status=status,
        social_post_id=post,
        **published,
    )
    return post
