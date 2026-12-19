"""Creative projects in integration tests: API shortcuts, and assets in each state written straight to the
database. Going through the media worker would take seconds per asset; selection only reads the state."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import asyncpg
import httpx

from tests.conftest import Harness, SeededUser, SeedUser
from tests.support.agents import create_task, signed_in

PROJECTS = "/api/v1/creative-projects"

_SCAN_STATUS = {
    "READY": "CLEAN",
    "PROCESSING": "SCANNING",
    "QUARANTINED": "QUARANTINED",
    "REJECTED": "REJECTED",
}
_FILE = {"VIDEO": ("mp4", "video/mp4"), "IMAGE": ("png", "image/png"), "AUDIO": ("mp3", "audio/mpeg")}


@dataclass(frozen=True)
class StoredAsset:
    id: uuid.UUID
    version_id: uuid.UUID


@dataclass(frozen=True)
class Member:
    """A signed-in user with one role in one unit (an owner holds every unit)."""

    user: SeededUser
    client: httpx.AsyncClient
    unit: uuid.UUID


async def member(
    harness: Harness, seed_user: SeedUser, units: dict[str, uuid.UUID], name: str, role: str, unit: str
) -> Member:
    user, client = await signed_in(harness, seed_user, name, (role, None if role == "owner" else unit))
    return Member(user, client, units[unit])


async def insert_asset(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    user_id: uuid.UUID,
    *,
    kind: str = "VIDEO",
    status: str = "READY",
    source: str = "OWN",
    project_id: uuid.UUID | None = None,
    rights: str = "UNCONFIRMED",
    archived: bool = False,
    title: str = "Klip kedai",
    duration: Decimal | None = Decimal("12.5"),
    size_bytes: int = 1000,
) -> StoredAsset:
    """An uploaded asset as the media worker leaves it: READY with a clean current version, PROCESSING while
    its version is scanned, QUARANTINED or REJECTED with a reason. ``project_id`` binds client material."""
    asset_id, intent_id, version_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    extension, mime = _FILE[kind]
    digest = hashlib.sha256(version_id.bytes).hexdigest()
    decided = rights != "UNCONFIRMED"
    await admin_db.execute(
        "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, rights_status, "
        "rights_decided_by, rights_decided_at, rights_note, bound_project_id, created_by, archived_at, "
        "archived_by, archive_reason, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::uuid, "
        "CASE WHEN $9::boolean THEN now() END, CASE WHEN $9::boolean THEN 'Diputuskan di tes' END, "
        "$10::uuid, $11::uuid, CASE WHEN $12::boolean THEN now() END, "
        "CASE WHEN $12::boolean THEN $11::uuid END, CASE WHEN $12::boolean THEN 'Tidak dipakai' END, "
        "now(), now())",
        asset_id,
        unit,
        kind,
        title,
        status,
        source,
        rights,
        user_id if decided else None,
        decided,
        project_id,
        user_id,
        archived,
    )
    await admin_db.execute(
        "INSERT INTO app.upload_intents (id, business_unit_id, kind, status, filename, extension, mime_type, "
        "size_bytes, sha256, title, source, project_id, idempotency_key, request_fingerprint, asset_id, "
        "created_by, created_at, expires_at, completed_at) VALUES ($1, $2, $3, 'COMPLETED', $4, $5, $6, "
        "1000, $7, $8, $9, $10, $11, $7, $12, $13, now(), now() + interval '1 day', now())",
        intent_id,
        unit,
        kind,
        f"klip.{extension}",
        extension,
        mime,
        digest,
        title,
        source,
        project_id,
        f"key-{intent_id}",
        asset_id,
        user_id,
    )
    scan_status = _SCAN_STATUS[status]
    clean = scan_status == "CLEAN"
    await admin_db.execute(
        "INSERT INTO app.asset_versions (id, business_unit_id, asset_id, version_number, provenance, "
        "upload_intent_id, sha256, size_bytes, mime_type, extension, scan_status, reason_code, probe, "
        "duration_seconds, storage_key, processed_at, created_at, updated_at) VALUES ($1, $2, $3, 1, "
        "'UPLOAD', $4, $5, $13::bigint, $6, $7, $8, $9::varchar, "
        "CASE WHEN $10::boolean THEN '{}'::jsonb END, "
        "CASE WHEN $10::boolean THEN $12::numeric END, $11::varchar, "
        "CASE WHEN $10::boolean OR $9::varchar IS NOT NULL THEN now() END, now(), now())",
        version_id,
        unit,
        asset_id,
        intent_id,
        digest,
        mime,
        extension,
        scan_status,
        None if clean or scan_status == "SCANNING" else "TEST_REASON",
        clean,
        f"{unit}/{asset_id}/{version_id}/original.{extension}" if clean else None,
        duration,
        size_bytes,
    )
    if clean:
        await admin_db.execute(
            "UPDATE app.assets SET current_version_id = $2 WHERE id = $1", asset_id, version_id
        )
    return StoredAsset(asset_id, version_id)


async def create_project(
    client: httpx.AsyncClient,
    unit: uuid.UUID,
    title: str = "Video profil kedai",
    **fields: Any,
) -> dict[str, Any]:
    response = await client.post(PROJECTS, json={"business_unit_id": str(unit), "title": title, **fields})
    assert response.status_code == 201, response.text
    return dict(response.json())


def brief_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "objective": "Memperkenalkan kedai baru kepada warga sekitar.",
        "audience": "Pekerja kantor di sekitar kedai",
        "key_messages": ["Kopi lokal disangrai sendiri", "Buka pukul 07.00"],
        "target_duration_seconds": 30,
        "profile": "vertical_1080p",
        "style_notes": "Hangat, pagi hari, tanpa teks berlebihan.",
    }
    body.update(overrides)
    return body


async def create_brief(client: httpx.AsyncClient, project_id: str, **overrides: Any) -> dict[str, Any]:
    response = await client.post(f"{PROJECTS}/{project_id}/briefs", json=brief_body(**overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def video_scene(asset: StoredAsset, **fields: Any) -> dict[str, Any]:
    """A storyboard scene that plays a whole clip, cut in, with its own sound."""
    scene: dict[str, Any] = {
        "asset_version_id": str(asset.version_id),
        "kind": "VIDEO",
        "fit": "FILL",
        "keep_audio": True,
        "audio_volume": 1,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    scene.update(fields)
    return scene


async def planned_project(
    creative: Member, owner: Member, *assets: StoredAsset, spec: dict[str, Any] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A project of ``creative``'s unit with ``assets`` selected, its brief approved by ``owner`` and a first
    storyboard (``spec``; by default each asset played whole). Returns the project, now PLANNED, and the
    storyboard."""
    project = await create_project(creative.client, creative.unit)
    for asset in assets:
        selected = await creative.client.post(
            f"{PROJECTS}/{project['id']}/assets", json={"asset_id": str(asset.id)}
        )
        assert selected.status_code == 201, selected.text
    brief = await create_brief(creative.client, project["id"])
    approved = await owner.client.post(f"{PROJECTS}/{project['id']}/briefs/{brief['id']}/approve")
    assert approved.status_code == 200, approved.text
    document = spec or {"profile": "vertical_1080p", "scenes": [video_scene(asset) for asset in assets]}
    written = await creative.client.post(f"{PROJECTS}/{project['id']}/storyboards", json=document)
    assert written.status_code == 201, written.text
    return dict(written.json()["project"]), dict(written.json()["storyboard"])


async def request_render(
    client: httpx.AsyncClient, project_id: str, storyboard_id: str, key: str | None = None
) -> httpx.Response:
    return await client.post(
        f"{PROJECTS}/{project_id}/renders",
        json={"storyboard_id": storyboard_id},
        headers={"Idempotency-Key": key or f"render-{uuid.uuid4()}"},
    )


async def finalize(admin_db: asyncpg.Connection, project_id: str, version_id: uuid.UUID) -> None:
    """Stand in for an approved review (Task 14): the project's content is frozen until it is reopened."""
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = 'APPROVED', approved_version_id = $2 WHERE id = $1",
        uuid.UUID(project_id),
        version_id,
    )


async def project_events(
    admin_db: asyncpg.Connection, project_id: uuid.UUID | str, *actions: str
) -> list[Any]:
    """The project's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs WHERE resource_type = "
        "'creative_project' AND resource_id = $1 AND action = ANY($2::text[]) ORDER BY seq",
        str(project_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]


async def released_together(
    admin_url: str,
    admin_db: asyncpg.Connection,
    lock: str,
    lock_args: Sequence[Any],
    requests: Sequence[Awaitable[httpx.Response]],
) -> list[httpx.Response]:
    """Send ``requests`` one after another while another connection holds ``lock`` (a ``SELECT ... FOR
    UPDATE``), each once the previous one waits for a row lock, then release them together: they queue for
    the rows in the order given. Without this the first request often finishes before the others start, and
    a lock missing from the code goes unnoticed."""
    holder = await asyncpg.connect(admin_url)
    try:
        transaction = holder.transaction()
        await transaction.start()
        await holder.execute(lock, *lock_args)
        pending: list[asyncio.Future[httpx.Response]] = []
        for request in requests:
            pending.append(asyncio.ensure_future(request))
            for _ in range(500):
                waiting = await admin_db.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                )
                if waiting >= len(pending) or any(task.done() for task in pending):
                    break
                await asyncio.sleep(0.02)
        await transaction.commit()
        return list(await asyncio.gather(*pending))
    finally:
        await holder.close()


# ---------------------------------------------------------------------- agent runs on video projects
AGENT_BRIEF: dict[str, Any] = {  # draft_creative_brief arguments
    "objective": "Memperkenalkan menu musim hujan kepada pelanggan kedai.",
    "audience": "Pelanggan tetap",
    "key_messages": ["Minuman hangat", "Harga tetap"],
    "target_duration_seconds": 20,
    "profile": "square_1080",
    "style_notes": None,
}


def agent_scene(asset: StoredAsset, **fields: Any) -> dict[str, Any]:
    """A storyboard scene as the model must write it: every field present (strict tool schema)."""
    value: dict[str, Any] = {
        "asset_version_id": str(asset.version_id),
        "kind": "VIDEO",
        "in_s": 0,
        "out_s": 4,
        "duration_s": None,
        "fit": "FILL",
        "keep_audio": False,
        "audio_volume": 1,
        "transition": "CUT",
        "transition_s": 0.5,
        "text": None,
    }
    value.update(fields)
    return value


async def video_task(creative: Member, *assets: StoredAsset) -> tuple[dict[str, Any], dict[str, Any]]:
    """A task and the video project made for it, with ``assets`` selected."""
    task = await create_task(creative.client, creative.unit, "Video menu musim hujan", "Video 20 detik.")
    project = await create_project(creative.client, creative.unit, "Menu musim hujan", task_id=task["id"])
    for asset in assets:
        selected = await creative.client.post(
            f"{PROJECTS}/{project['id']}/assets", json={"asset_id": str(asset.id)}
        )
        assert selected.status_code == 201, selected.text
    return task, project


async def approve_brief(creative: Member, owner: Member, project_id: str) -> dict[str, Any]:
    """A brief written by ``creative`` and approved by ``owner``: the project is BRIEF_APPROVED."""
    brief = await create_brief(creative.client, project_id, profile="square_1080", target_duration_seconds=20)
    approved = await owner.client.post(f"{PROJECTS}/{project_id}/briefs/{brief['id']}/approve")
    assert approved.status_code == 200, approved.text
    return dict(approved.json()["project"])
