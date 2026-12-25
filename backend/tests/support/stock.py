"""Helpers for the Stock Video Business tests (docs/phase-3)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

from tests.support.creative import StoredAsset, insert_asset

IDEAS = "/api/v1/stock/ideas"


def idea_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "title": "Uap kopi pagi",
        "concept": "Close-up uap naik dari cangkir kopi hitam di meja kayu, cahaya pagi dari samping.",
        "shot_notes": "Lensa makro, 50 fps, latar gelap.",
        "keywords_seed": ["kopi", "uap", "pagi"],
        "target_platforms": ["adobe_stock"],
        "priority": "HIGH",
    }
    body.update(overrides)
    return body


async def create_idea(client: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await client.post(IDEAS, json=idea_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def stock_events(
    admin_db: asyncpg.Connection, resource_type: str, resource_id: uuid.UUID | str, *actions: str
) -> list[Any]:
    """A stock record's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs WHERE resource_type = $1 "
        "AND resource_id = $2 AND action = ANY($3::text[]) ORDER BY seq",
        resource_type,
        str(resource_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]


# ---------------------------------------------------------------------- items
ITEMS = "/api/v1/stock/items"
PLATFORMS = "/api/v1/stock/platforms"

# What the media worker's probe records for a landscape 1080p clip (app.media_sandbox.probe.ProbeReport).
LANDSCAPE_PROBE: dict[str, Any] = {
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration_s": 12.5,
    "stream_count": 1,
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "fps": 29.97}
    ],
    "display_width": 1920,
    "display_height": 1080,
    "rotation": 0,
    "fps": 29.97,
    "has_audio": False,
    "hdr": False,
}


async def insert_clip(
    admin_db: asyncpg.Connection, unit: uuid.UUID, user_id: uuid.UUID, **fields: Any
) -> StoredAsset:
    """A clean uploaded video (``insert_asset``, rights CONFIRMED unless said otherwise) whose version carries
    the probe facts of a landscape 1080p H.264 clip."""
    fields.setdefault("rights", "CONFIRMED")
    clip = await insert_asset(admin_db, unit, user_id, **fields)
    await admin_db.execute(
        "UPDATE app.asset_versions SET probe = $2::jsonb, display_width = 1920, display_height = 1080, "
        "has_audio = false, hdr = false WHERE id = $1 AND scan_status = 'CLEAN'",
        clip.version_id,
        {**LANDSCAPE_PROBE, "warnings": []},
    )
    return clip


async def create_item(client: httpx.AsyncClient, version_id: uuid.UUID, **body: Any) -> dict[str, Any]:
    response = await client.post(ITEMS, json={"asset_version_id": str(version_id), **body})
    assert response.status_code == 201, response.text
    return dict(response.json())


def facts_body(version: int, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "expected_version": version,
        "has_identifiable_people": False,
        "has_identifiable_property": False,
        "release_names": [],
        "content_note": "Uap naik dari cangkir kopi hitam di meja kayu.",
        "ai_generated": False,
        "ai_tool": None,
    }
    body.update(overrides)
    return body


def metadata_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "title": "Uap naik dari cangkir kopi hitam di meja kayu",
        "description": "Close-up uap kopi panas, cahaya pagi dari samping, latar gelap.",
        "keywords": ["kopi", "uap", "cangkir", "pagi", "kafe", "minuman", "panas"],
        "categories": {"adobe_stock": "Food"},
    }
    body.update(overrides)
    return body


async def insert_agent_metadata(
    admin_db: asyncpg.Connection, item_id: str, unit: uuid.UUID, user_id: uuid.UUID, version_number: int
) -> uuid.UUID:
    """A metadata draft an agent run wrote for the item (what Task 13's tool inserts), with its task and
    run."""
    task, run, version = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
        "VALUES ($1, $2, 'Metadata klip', 'GENERAL', 'ASSIGNED', 3, $3)",
        task,
        unit,
        user_id,
    )
    await admin_db.execute(
        "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, status, "
        "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
        "prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, 'orchestrator', 3, "
        "'PLAN_AND_EXECUTE', 'RUNNING', $4, false, $5, $6, 'planner', 'orchestrator.v3', $6, '{}'::jsonb, "
        "now(), now())",
        run,
        unit,
        task,
        user_id,
        f"key-{run}",
        "a" * 64,
    )
    await admin_db.execute(
        "INSERT INTO app.stock_metadata_versions (id, business_unit_id, item_id, version_number, title, "
        "description, keywords, categories, content_hash, created_by_run_id, created_at) "
        "VALUES ($1, $2, $3, $4, 'Draf agent uap kopi', 'Draf deskripsi dari agent.', "
        "ARRAY['kopi', 'uap', 'draf'], "
        '\'{"adobe_stock": "Food"}\'::jsonb, $5, $6, now())',
        version,
        unit,
        uuid.UUID(item_id),
        version_number,
        "b" * 64,
        run,
    )
    return version


# ---------------------------------------------------------------------- agent tools (Task 13)
AGENT_IDEA: dict[str, Any] = {
    "title": "Hujan di jendela kafe",
    "concept": "Tetes hujan di kaca jendela kafe,\nlampu kota kabur di belakang.",
    "shot_notes": "Lensa 85 mm, fokus di kaca.",
    "keywords_seed": ["Hujan", "jendela", "kafe"],
    "target_platforms": ["adobe_stock"],
    "priority": "HIGH",
    "rationale": "Klip suasana hujan umum dicari (pengetahuan umum model, bukan data pasar).",
}
AGENT_METADATA: dict[str, Any] = {
    "title": "Barista menuang susu ke gelas kaca di kafe",
    "description": "Close-up tangan barista menuang susu, cahaya pagi dari jendela.",
    "keywords": ["barista", "susu", "latte", "kafe", "kopi", "pagi"],
    "categories": {"adobe_stock": ["Food"], "shutterstock": []},
}
CONTENT_NOTE = "Barista menuang susu ke gelas kaca berisi espresso."
RELEASE_NAME = "Rilis Barista A"


async def linked_item(
    member: Any,
    admin_db: asyncpg.Connection,
    task_id: str,
    *,
    attest: bool = True,
    with_idea: bool = True,
    with_metadata: bool = True,
) -> dict[str, Any]:
    """An item of ``member``'s unit linked to the task: made from an accepted idea, its facts attested (a
    person in it, with a release) and a person's metadata version, unless told otherwise."""
    idea = await create_idea(member.client, member.unit) if with_idea else None
    clip = await insert_clip(admin_db, member.unit, member.user.id)
    item = await create_item(
        member.client,
        clip.version_id,
        task_id=task_id,
        **({"idea_id": idea["id"]} if idea else {}),
    )
    if attest:
        response = await member.client.patch(
            f"{ITEMS}/{item['id']}/facts",
            json=facts_body(
                item["version"],
                has_identifiable_people=True,
                release_names=[RELEASE_NAME],
                content_note=CONTENT_NOTE,
            ),
        )
        assert response.status_code == 200, response.text
        item = dict(response.json())
    if with_metadata:
        response = await member.client.post(f"{ITEMS}/{item['id']}/metadata-versions", json=metadata_body())
        assert response.status_code == 201, response.text
        item = dict((await member.client.get(f"{ITEMS}/{item['id']}")).json())
    return item


async def metadata_versions(client: httpx.AsyncClient, item_id: str) -> list[dict[str, Any]]:
    """The item's metadata versions, newest first."""
    response = await client.get(f"{ITEMS}/{item_id}/metadata-versions")
    assert response.status_code == 200, response.text
    return list(response.json()["items"])
