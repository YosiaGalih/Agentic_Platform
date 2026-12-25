"""Versions of a project's output through the API (docs/phase-2/DESIGN.md sections 5.3, 5.5 and 5.6;
docs/phase-2/IMPLEMENTATION_PLAN.md Task 12): listed newest first, read with the inputs each used and their
rights as they are now, played or saved through an audited 5-minute URL that counts towards the hourly quota.

The versions are recorded by the media worker's own code without the sandbox (``tests/support/versions.py``);
``test_media_render.py`` renders real ones and reads them back through these routes.

The members work in the KOPI_RETAIL unit: a full-resolution download of a Client Services studio project
waits for its client video and payment (Phase 4, ``test_client_gates.py``), not the subject here."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg
import httpx
import pytest
from app.infrastructure.storage import content_disposition

from tests.conftest import APP_ORIGIN, Harness, HarnessFactory, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import (
    all_audit_text,
    asset_events,
    error_of,
    field_errors,
    last_denial,
    signed_query,
)
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    finalize,
    insert_asset,
    member,
    planned_project,
    request_render,
    video_scene,
)
from tests.support.media import Factory
from tests.support.versions import QA, SCANNER, SIZE_BYTES, record_version

ISSUED = "asset.media_url_issued"


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemasaran", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def stock(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A creative producer of another unit."""
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


def _versions(project_id: str) -> str:
    return f"{PROJECTS}/{project_id}/versions"


async def _get(client: httpx.AsyncClient, path: str, **params: Any) -> dict[str, Any]:
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _media_url(
    client: httpx.AsyncClient, project_id: str, version_id: uuid.UUID | str, purpose: str = "PLAY"
) -> httpx.Response:
    return await client.post(f"{_versions(project_id)}/{version_id}/media-url", json={"purpose": purpose})


async def _output_asset(admin_db: asyncpg.Connection, project: dict[str, Any]) -> uuid.UUID:
    asset_id = await admin_db.fetchval(
        "SELECT output_asset_id FROM app.creative_projects WHERE id = $1", uuid.UUID(project["id"])
    )
    assert isinstance(asset_id, uuid.UUID)
    return asset_id


async def _rendered(
    ctx_factory: Factory, creative: Member, project: dict[str, Any], storyboard: dict[str, Any]
) -> uuid.UUID:
    """Request a render of the storyboard and let the worker record its version."""
    response = await request_render(creative.client, project["id"], storyboard["id"])
    assert response.status_code == 202, response.text
    return await record_version(ctx_factory(), uuid.UUID(response.json()["render"]["id"]))


def _photo_scene(asset: StoredAsset) -> dict[str, Any]:
    return {
        "asset_version_id": str(asset.version_id),
        "kind": "IMAGE",
        "duration_s": 1.5,
        "fit": "FIT",
        "keep_audio": False,
        "audio_volume": 0,
        "transition": "CUT",
        "transition_s": 0.5,
    }


async def _link(
    admin_db: asyncpg.Connection,
    creative: Member,
    project_id: str,
    version_id: uuid.UUID,
    *,
    revoked: bool = False,
    locked: bool = False,
    expired: bool = False,
    used_up: bool = False,
) -> None:
    """A delivery link written straight to the database (Task 15 makes them through the API)."""
    created = datetime.now(UTC) - timedelta(hours=100 if expired else 1)
    await admin_db.execute(
        "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
        "expires_at, max_downloads, download_count, locked_at, revoked_at, revoked_by, revoke_reason, "
        "created_by, created_at) VALUES ($1, $2, $3, $4, $5, $6, 5, $7, $8, $9, $10, $11, $12, $13)",
        uuid.uuid4(),
        creative.unit,
        uuid.UUID(project_id),
        version_id,
        uuid.uuid4().bytes * 2,
        created + timedelta(hours=72),
        5 if used_up else 0,
        created if locked else None,
        created if revoked else None,
        creative.user.id if revoked else None,
        "MANUAL" if revoked else None,
        creative.user.id,
        created,
    )


# ---------------------------------------------------------------------- listing
async def test_each_successful_render_is_listed_as_a_version_newest_first(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    path = _versions(project["id"])
    assert await _get(creative.client, path) == {"items": [], "next_cursor": None}  # nothing rendered yet

    first = await _rendered(make_context, creative, project, storyboard)
    second = await _rendered(make_context, creative, project, storyboard)

    listed = await _get(creative.client, path)
    assert [(item["id"], item["version_number"]) for item in listed["items"]] == [
        (str(second), 2),
        (str(first), 1),
    ]
    assert listed["next_cursor"] is None
    newest, oldest = listed["items"]
    output = await admin_db.fetchval(
        "SELECT output_asset_id FROM app.creative_projects WHERE id = $1", uuid.UUID(project["id"])
    )
    renders = await admin_db.fetch(
        "SELECT id, output_version_id FROM app.render_jobs WHERE project_id = $1 ORDER BY created_at",
        uuid.UUID(project["id"]),
    )
    assert [row["output_version_id"] for row in renders] == [first, second]
    assert (newest["project_id"], newest["asset_id"], newest["render_id"]) == (
        project["id"],
        str(output),
        str(renders[1]["id"]),
    )
    assert (newest["storyboard_id"], newest["storyboard_version"], newest["profile"]) == (
        storyboard["id"],
        1,
        "vertical_1080p",
    )
    assert (newest["size_bytes"], newest["duration_seconds"], newest["has_audio"]) == (SIZE_BYTES, 4.0, True)
    assert (newest["display_width"], newest["display_height"]) == (1080, 1920)
    assert newest["requested_by"] == {"id": str(creative.user.id), "display_name": creative.user.display_name}
    assert (newest["latest"], oldest["latest"]) == (True, False)
    assert (newest["approved"], oldest["approved"]) == (False, False)
    thumbnail = newest["thumbnail"]
    assert thumbnail is not None
    assert f"{urlsplit(thumbnail['url']).scheme}://{urlsplit(thumbnail['url']).netloc}" == APP_ORIGIN
    assert unquote(urlsplit(thumbnail["url"]).path).endswith(f"/{creative.unit}/{output}/{second}/thumb.jpg")

    page = await _get(creative.client, path, limit=1)
    assert [item["id"] for item in page["items"]] == [str(second)]
    rest = await _get(creative.client, path, limit=1, cursor=page["next_cursor"])
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == ([str(first)], None)

    await finalize(admin_db, project["id"], first)  # stands in for an approval (Task 14)
    approved = (await _get(creative.client, path))["items"]
    assert [(item["version_number"], item["approved"]) for item in approved] == [(2, False), (1, True)]


async def test_a_bad_cursor_is_refused(creative: Member, owner: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, _ = await planned_project(creative, owner, clip)
    # Refused whether or not the project has versions to page through.
    response = await creative.client.get(_versions(project["id"]), params={"cursor": "not-a-cursor"})
    assert field_errors(response) == [("cursor", "invalid_cursor")]


# ---------------------------------------------------------------------- detail
async def test_a_version_names_its_inputs_with_their_rights_as_they_are_now(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id, title="Pagi di kedai")
    photo = await insert_asset(
        admin_db,
        creative.unit,
        creative.user.id,
        kind="IMAGE",
        title="Menu",
        source="LICENSED",
        rights="CONFIRMED",
        duration=None,
    )
    song = await insert_asset(
        admin_db, creative.unit, creative.user.id, kind="AUDIO", title="Lagu", source="AI_GENERATED"
    )
    await admin_db.execute(
        "UPDATE app.assets SET license_note = 'Foto stok, lisensi #7' WHERE id = $1", photo.id
    )
    spec = {
        "profile": "vertical_1080p",
        "scenes": [_photo_scene(photo), video_scene(clip, transition="CROSSFADE"), _photo_scene(photo)],
        "music": {"asset_version_id": str(song.version_id), "volume": 0.5, "fade_in_s": 0, "fade_out_s": 0},
    }
    project, storyboard = await planned_project(creative, owner, clip, photo, song, spec=spec)
    version = await _rendered(make_context, creative, project, storyboard)
    # Since the render: the clip is confirmed, the photo's licence revoked and its note rewritten, the song
    # archived. The version keeps them all as inputs.
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'CONFIRMED', rights_decided_by = $2, "
        "rights_decided_at = now(), rights_note = 'Milik sendiri' WHERE id = $1",
        clip.id,
        owner.user.id,
    )
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED', license_note = 'Lisensi berakhir' WHERE id = $1",
        photo.id,
    )
    await admin_db.execute(
        "UPDATE app.assets SET archived_at = now(), archived_by = $2, archive_reason = 'Diganti' "
        "WHERE id = $1",
        song.id,
        creative.user.id,
    )

    detail = await _get(creative.client, f"{_versions(project['id'])}/{version}")

    assert (detail["id"], detail["version_number"], detail["latest"]) == (str(version), 1, True)
    assert [
        (item["asset_id"], item["asset_title"], item["version_id"], item["version_number"], item["kind"])
        for item in detail["inputs"]
    ] == [  # in the order the storyboard first uses them: scenes, then music
        (str(photo.id), "Menu", str(photo.version_id), 1, "IMAGE"),
        (str(clip.id), "Pagi di kedai", str(clip.version_id), 1, "VIDEO"),
        (str(song.id), "Lagu", str(song.version_id), 1, "AUDIO"),
    ]
    assert [
        (item["source"], item["license_note"], item["rights_status"], item["archived"])
        for item in detail["inputs"]
    ] == [
        ("LICENSED", "Foto stok, lisensi #7", "REVOKED", False),  # the note as it was rendered
        ("OWN", None, "CONFIRMED", False),
        ("AI_GENERATED", None, "UNCONFIRMED", True),
    ]
    assert detail["qa_report"] == QA
    assert detail["tool_versions"] == {"ffmpeg": "9.1"}
    assert (detail["scanner_engine"], detail["scanner_signatures"]) == (SCANNER.engine, SCANNER.signatures)
    assert datetime.fromisoformat(detail["scanner_signature_date"]) == SCANNER.signature_date
    assert detail["active_links_to_supersede"] == 0


async def test_approving_a_version_would_revoke_the_active_links_to_the_others(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    first = await _rendered(make_context, creative, project, storyboard)
    second = await _rendered(make_context, creative, project, storyboard)
    for _ in range(2):
        await _link(admin_db, creative, project["id"], first)
    for ended in ({"revoked": True}, {"locked": True}, {"expired": True}, {"used_up": True}):
        await _link(admin_db, creative, project["id"], first, **ended)  # none of these can be redeemed
    await _link(admin_db, creative, project["id"], second)

    def supersede(detail: dict[str, Any]) -> int:
        return int(detail["active_links_to_supersede"])

    path = _versions(project["id"])
    assert supersede(await _get(creative.client, f"{path}/{second}")) == 2
    assert supersede(await _get(creative.client, f"{path}/{first}")) == 1


# ---------------------------------------------------------------------- the file
async def test_a_reader_plays_and_saves_a_version_through_an_audited_url(
    creative: Member, owner: Member, marketing: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await _rendered(make_context, creative, project, storyboard)
    current = await _get(creative.client, f"{PROJECTS}/{project['id']}")
    renamed = await creative.client.patch(
        f"{PROJECTS}/{project['id']}",
        json={"expected_version": current["version"], "title": 'Kedai "Pagi"; v2'},
    )
    assert renamed.status_code == 200, renamed.text
    stored = await admin_db.fetchrow(
        "SELECT asset_id, storage_key FROM app.asset_versions WHERE id = $1", version
    )
    assert stored is not None

    played = await _media_url(marketing.client, project["id"], version, "PLAY")
    saved = await _media_url(marketing.client, project["id"], version, "DOWNLOAD")

    assert played.status_code == 200, played.text
    assert saved.status_code == 200, saved.text
    for response, disposition in ((played, "inline"), (saved, "attachment")):
        url = response.json()["url"]
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == APP_ORIGIN
        assert unquote(parts.path).endswith(f"/{stored['storage_key']}")
        query = signed_query(url)
        assert query["X-Amz-Expires"] == "300"
        assert query["response-content-type"] == "video/mp4"
        # Named after the project as it is titled now; any title is made safe for the header.
        expected = content_disposition(disposition, 'Kedai "Pagi"; v2 v1.mp4')
        assert query["response-content-disposition"] == expected
        remaining = datetime.fromisoformat(response.json()["expires_at"]) - datetime.now(UTC)
        assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)
        assert response.json()["expires_in_seconds"] == 300
    assert await asset_events(admin_db, stored["asset_id"], ISSUED) == [
        (ISSUED, marketing.user.id, {"version_id": str(version), "purpose": purpose, "kind": "RENDER_OUTPUT"})
        for purpose in ("PLAY", "DOWNLOAD")
    ]
    audit = await all_audit_text(admin_db)
    assert "X-Amz" not in audit
    assert signed_query(saved.json()["url"])["X-Amz-Signature"] not in audit


async def test_version_urls_count_towards_the_hourly_quota(
    make_harness: HarnessFactory,
    creative: Member,
    owner: Member,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await _rendered(make_context, creative, project, storyboard)
    limited = await make_harness(media_url_rate_limit_per_hour=2)
    viewer = await member(limited, seed_user, business_units, "penonton", "marketing_operator", "KOPI_RETAIL")

    issued = [await _media_url(viewer.client, project["id"], version) for _ in range(2)]
    refused = await _media_url(viewer.client, project["id"], version, "DOWNLOAD")

    assert [response.status_code for response in issued] == [200, 200]
    assert error_of(refused) == (429, "RATE_LIMITED")
    assert 0 < int(refused.headers["Retry-After"]) <= 3600
    listed = (await _get(viewer.client, _versions(project["id"])))["items"]
    events = await asset_events(admin_db, listed[0]["asset_id"], ISSUED)
    assert [actor for _, actor, _ in events] == [
        viewer.user.id,
        viewer.user.id,
    ]  # the refused one is not audited
    assert listed[0]["thumbnail"] is not None  # thumbnails are not counted


# ---------------------------------------------------------------------- who may read
async def test_a_user_without_creative_access_gets_no_version_and_no_url(
    creative: Member,
    owner: Member,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await _rendered(make_context, creative, project, storyboard)
    finance, client = await signed_in(harness, seed_user, "keuangan", ("finance", "KOPI_RETAIL"))
    path = _versions(project["id"])

    attempts: list[tuple[str, Callable[[], Awaitable[httpx.Response]]]] = [
        ("creative.version.list", lambda: client.get(path)),
        ("creative.version.get", lambda: client.get(f"{path}/{version}")),
        ("creative.version.media_url.issue", lambda: _media_url(client, project["id"], version)),
    ]
    for action, attempt in attempts:
        assert error_of(await attempt()) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, finance.id) == ("permission_denied", action, "creative.read")
    assert await asset_events(admin_db, await _output_asset(admin_db, project), ISSUED) == []


async def test_another_units_versions_and_another_projects_version_are_not_found(
    creative: Member, owner: Member, stock: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    neighbour, _ = await planned_project(creative, owner, clip)
    version = await _rendered(make_context, creative, project, storyboard)
    path = _versions(project["id"])

    for response in (
        await stock.client.get(path),
        await stock.client.get(f"{path}/{version}"),
        await _media_url(stock.client, project["id"], version),
        # A version of another project, and one that does not exist.
        await creative.client.get(f"{_versions(neighbour['id'])}/{version}"),
        await _media_url(creative.client, neighbour["id"], version),
        await creative.client.get(f"{path}/{uuid.uuid4()}"),
        await _media_url(creative.client, project["id"], uuid.uuid4()),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    assert await asset_events(admin_db, await _output_asset(admin_db, project), ISSUED) == []


async def test_a_version_url_is_for_reading_only(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await _rendered(make_context, creative, project, storyboard)
    path = f"{_versions(project['id'])}/{version}"

    assert (await creative.client.post(f"{path}/media-url", json={"purpose": "EDIT"})).status_code == 400
    assert (await creative.client.post(f"{path}/media-url", json={})).status_code == 400
    extra = await creative.client.post(f"{path}/media-url", json={"purpose": "PLAY", "filename": "x.exe"})
    assert extra.status_code == 400  # the name is the server's to choose
    for method in ("PUT", "PATCH", "DELETE"):
        assert (await creative.client.request(method, path)).status_code == 405
