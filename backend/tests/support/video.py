"""Rows of the video tables for the tests: written straight into the database, as a given connection."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import asyncpg

HASH = "d" * 64
DAY = datetime(2026, 12, 29, tzinfo=UTC)


async def insert_row(conn: asyncpg.Connection, table: str, values: dict[str, Any]) -> None:
    columns = ", ".join(values)
    marks = ", ".join(f"${n}" for n in range(1, len(values) + 1))
    await conn.execute(f"INSERT INTO app.{table} ({columns}) VALUES ({marks})", *values.values())


async def insert_project(
    conn: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, **values: Any
) -> uuid.UUID:
    project_id = uuid.uuid4()
    row = {
        "id": project_id,
        "business_unit_id": unit,
        "script": "Es kopi susu dituang pelan-pelan.",
        "purpose": "SOCIAL",
        "format": "vertical",
        "status": "WORKING",
        "created_by": owner,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "video_projects", row | values)
    return project_id


def version_state(status: str, owner: uuid.UUID) -> dict[str, Any]:
    """What a version in ``status`` must also say."""
    row: dict[str, Any] = {"status": status}
    if status in {"READY", "FAILED", "CANCELLED"}:
        row["finished_at"] = DAY
    if status == "FAILED":
        row |= {"resume_status": "WRITING", "failure_code": "SCENE_INVALID"}
    if status == "CANCELLED":
        row["cancelled_by"] = owner
    if status == "READY":
        row |= {
            "storage_key": "videos/u/p/v/video.mp4",
            "sha256": HASH,
            "size_bytes": 1000,
            "duration_seconds": Decimal("5.0"),
        }
    return row


async def insert_version(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    project_id: uuid.UUID,
    owner: uuid.UUID,
    status: str = "QUEUED",
    **values: Any,
) -> uuid.UUID:
    version_id = uuid.uuid4()
    row = {
        "id": version_id,
        "business_unit_id": unit,
        "project_id": project_id,
        "number": 1,
        "requested_by": owner,
        "idempotency_key": f"video-{version_id}",
        "request_fingerprint": HASH,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "video_versions", row | version_state(status, owner) | values)
    return version_id


async def insert_final(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    owner: uuid.UUID,
    **values: Any,
) -> uuid.UUID:
    """A person asked for the version to become final."""
    final_id = uuid.uuid4()
    row = {
        "id": final_id,
        "business_unit_id": unit,
        "project_id": project_id,
        "version_id": version_id,
        "status": "WORKING",
        "watched": True,
        "nobody_elses": True,
        "knows_ai": True,
        "requested_by": owner,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "video_finals", row | values)
    return final_id


async def insert_generated_file(
    conn: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, final: uuid.UUID | None, **values: Any
) -> uuid.UUID:
    """An asset with the file of an automatic video, as the media worker stores it."""
    asset, version = uuid.uuid4(), uuid.uuid4()
    await insert_row(
        conn,
        "assets",
        {
            "id": asset,
            "business_unit_id": unit,
            "kind": "VIDEO",
            "title": "Es kopi",
            "tags": [],
            "status": "READY",
            "source": "AI_GENERATED",
            "rights_status": "UNCONFIRMED",
            "created_by": owner,
            "created_at": DAY,
            "updated_at": DAY,
        },
    )
    row = {
        "id": version,
        "business_unit_id": unit,
        "asset_id": asset,
        "version_number": 1,
        "provenance": "GENERATED",
        "video_final_id": final,
        "sha256": HASH,
        "size_bytes": 10,
        "mime_type": "video/mp4",
        "extension": "mp4",
        "scan_status": "CLEAN",
        "probe": {},
        "storage_key": f"{unit}/{asset}/{version}/video.mp4",
        "created_at": DAY,
        "updated_at": DAY,
        "processed_at": DAY,
    }
    await insert_row(conn, "asset_versions", row | values)
    return version
