"""Watermarked previews of client videos through the API (docs/phase-4/DESIGN.md section 5.11;
IMPLEMENTATION_PLAN.md Task 9). Every version rendered in a studio project linked to a client video queues
its preview (the media worker makes it: ``test_media_preview.py``). Every reader of the project's summary
lists a video's previews; Sales/CS, Creative Operators and the Owner (``clients.previews.download``) save a
READY one through a short signed URL, as an attachment named ``<video code>-PREVIEW-v<n>.mp4``, before the
client has paid; ``creative.edit`` asks again for a version whose preview failed."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg
import httpx
import pytest
from app.infrastructure.storage import content_disposition
from app.media_worker import MediaWorker

from tests.conftest import APP_ORIGIN, Harness, SeedUser
from tests.support.assets import error_of, last_denial, signed_query
from tests.support.clients import CLIENT_PROJECTS, audit_text, client_events, create_client, ready_unit
from tests.support.creative import Member, insert_asset, member, planned_project
from tests.support.delivery import render_version
from tests.support.media import Factory
from tests.support.previews import job_row, link, preview_row, previews_of, recorded_then_linked

READY_SIZE = 734_003


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def retail_creative(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> Member:
    return await member(
        harness, seed_user, business_units, "kreatif-kopi", "creative_operator", "KOPI_RETAIL"
    )


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


# ---------------------------------------------------------------------- helpers
def previews_path(project: dict[str, Any], video_id: uuid.UUID) -> str:
    return f"{CLIENT_PROJECTS}/{project['id']}/videos/{video_id}/previews"


async def listed(who: Member, project: dict[str, Any], video_id: uuid.UUID) -> list[dict[str, Any]]:
    response = await who.client.get(previews_path(project, video_id))
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def download_url(
    who: Member, project: dict[str, Any], video_id: uuid.UUID, preview_id: uuid.UUID | str
) -> httpx.Response:
    return await who.client.post(f"{previews_path(project, video_id)}/{preview_id}/download-url")


async def retry(
    who: Member, project: dict[str, Any], video_id: uuid.UUID, version_id: uuid.UUID | str
) -> httpx.Response:
    return await who.client.post(
        f"{previews_path(project, video_id)}/retry", json={"asset_version_id": str(version_id)}
    )


async def made_ready(admin_db: asyncpg.Connection, preview: asyncpg.Record) -> str:
    """The preview as the media worker leaves a made one: READY with its key, digest and size."""
    key = f"client-previews/{preview['business_unit_id']}/{preview['id']}.mp4"
    await admin_db.execute(
        "UPDATE app.client_video_previews SET status = 'READY', storage_key = $2, sha256 = $3, "
        "size_bytes = $4, updated_at = now() WHERE id = $1",
        preview["id"],
        key,
        "a" * 64,
        READY_SIZE,
    )
    return key


async def video_code(admin_db: asyncpg.Connection, video_id: uuid.UUID) -> str:
    return str(await admin_db.fetchval("SELECT code FROM app.client_project_videos WHERE id = $1", video_id))


async def preview_events(admin_db: asyncpg.Connection, project: dict[str, Any], *actions: str) -> list[Any]:
    return await client_events(admin_db, "client_project", project["id"], *actions)


async def failed_by_the_worker(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID, asyncpg.Record]:
    """A linked video whose version's preview the worker could not make (the recorded version has no file
    in storage): (client project, video, version, the FAILED preview)."""
    project, video, version, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    assert await MediaWorker(make_context()).run_once()
    failed = await preview_row(admin_db, preview["id"])
    assert (failed["status"], failed["error_code"]) == ("FAILED", "PREVIEW_SOURCE_MISSING")
    return project, video, version, failed


# ---------------------------------------------------------------------- queueing and listing
async def test_a_version_rendered_in_a_linked_project_queues_its_preview_and_an_unlinked_one_none(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    linked, linked_storyboard = await planned_project(creative, owner, clip)
    alone, alone_storyboard = await planned_project(creative, owner, clip)
    project, video = await link(harness, sales, owner, creative, client, admin_db, linked["id"])
    assert await listed(sales, project, video) == []  # nothing rendered yet

    version = await render_version(make_context, creative, linked["id"], linked_storyboard["id"])
    other = await render_version(make_context, creative, alone["id"], alone_storyboard["id"])

    [queued] = await previews_of(admin_db, version)
    assert (queued["status"], queued["client_video_id"], queued["requested_by"]) == ("QUEUED", video, None)
    job = await job_row(admin_db, queued["id"])
    assert (job["status"], job["business_unit_id"]) == ("QUEUED", creative.unit)
    assert await previews_of(admin_db, other) == []
    for reader in (sales, creative, finance, owner):
        [item] = await listed(reader, project, video)
        assert item == {
            "id": str(queued["id"]),
            "video_id": str(video),
            "asset_version_id": str(version),
            "version_number": 1,
            "status": "QUEUED",
            "error_code": None,
            "size_bytes": None,
            "requested_by": None,
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
        }


# ---------------------------------------------------------------------- downloads
async def test_sales_saves_a_ready_preview_as_an_attachment_before_the_client_pays(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, version, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    key = await made_ready(admin_db, preview)
    # Nothing is paid: the project has an unpaid final invoice and no payment at all.
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.client_payments p JOIN app.client_invoices i ON i.id = p.invoice_id "
            "WHERE i.client_project_id = $1",
            uuid.UUID(project["id"]),
        )
        == 0
    )

    [item] = await listed(sales, project, video)
    assert (item["status"], item["size_bytes"]) == ("READY", READY_SIZE)
    responses = [await download_url(who, project, video, preview["id"]) for who in (sales, creative, owner)]

    name = f"{await video_code(admin_db, video)}-PREVIEW-v1.mp4"
    for response in responses:
        assert response.status_code == 200, response.text
        url = response.json()["url"]
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == APP_ORIGIN
        assert unquote(parts.path).endswith(f"/{key}")
        query = signed_query(url)
        assert query["X-Amz-Expires"] == "300"
        assert query["response-content-type"] == "video/mp4"
        assert query["response-content-disposition"] == content_disposition("attachment", name)
        assert response.json()["expires_in_seconds"] == 300
        remaining = datetime.fromisoformat(response.json()["expires_at"]) - datetime.now(UTC)
        assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)
    metadata = {"video_id": str(video), "preview_id": str(preview["id"]), "asset_version_id": str(version)}
    assert await preview_events(admin_db, project, "client.preview.downloaded") == [
        ("client.preview.downloaded", who.user.id, metadata) for who in (sales, creative, owner)
    ]
    audit = await audit_text(admin_db)
    assert "X-Amz" not in audit
    assert signed_query(responses[0].json()["url"])["X-Amz-Signature"] not in audit


async def test_finance_reads_the_previews_but_cannot_save_one(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    await made_ready(admin_db, preview)

    assert [item["status"] for item in await listed(finance, project, video)] == ["READY"]
    denied = await download_url(finance, project, video, preview["id"])

    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "client.preview.download_url",
        "clients.previews.download",
    )
    assert await preview_events(admin_db, project, "client.preview.downloaded") == []


async def test_only_a_ready_preview_is_saved(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, _, failed = await failed_by_the_worker(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    _, other_video, _, queued = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    assert error_of(await download_url(sales, project, video, failed["id"])) == (409, "PREVIEW_NOT_READY")
    other_project = await admin_db.fetchval(
        "SELECT client_project_id FROM app.client_project_videos WHERE id = $1", other_video
    )
    queued_response = await download_url(sales, {"id": str(other_project)}, other_video, queued["id"])
    assert error_of(queued_response) == (409, "PREVIEW_NOT_READY")
    assert await preview_events(admin_db, project, "client.preview.downloaded") == []


# ---------------------------------------------------------------------- asking again
async def test_a_creative_operator_asks_again_for_a_failed_preview(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, version, failed = await failed_by_the_worker(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    response = await retry(creative, project, video, version)

    assert response.status_code == 202, response.text
    again = response.json()
    assert again["id"] != str(failed["id"])
    assert again == {
        "id": again["id"],
        "video_id": str(video),
        "asset_version_id": str(version),
        "version_number": 1,
        "status": "QUEUED",
        "error_code": None,
        "size_bytes": None,
        "requested_by": {"id": str(creative.user.id), "display_name": again["requested_by"]["display_name"]},
        "created_at": again["created_at"],
        "updated_at": again["updated_at"],
    }
    job = await job_row(admin_db, uuid.UUID(again["id"]))
    assert job["status"] == "QUEUED"
    assert [(item["id"], item["status"]) for item in await listed(sales, project, video)] == [
        (again["id"], "QUEUED"),
        (str(failed["id"]), "FAILED"),
    ]
    assert await preview_events(admin_db, project, "client.preview.requested") == [
        (
            "client.preview.requested",
            creative.user.id,
            {"video_id": str(video), "preview_id": again["id"], "asset_version_id": str(version)},
        )
    ]
    # A version has one live preview at a time: asking again while it is queued is refused.
    assert error_of(await retry(creative, project, video, version)) == (409, "PREVIEW_EXISTS")
    await made_ready(admin_db, await preview_row(admin_db, uuid.UUID(again["id"])))
    assert error_of(await retry(owner, project, video, version)) == (409, "PREVIEW_EXISTS")


async def test_asking_again_needs_creative_edit(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, version, _ = await failed_by_the_worker(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    for who in (sales, finance):
        assert error_of(await retry(who, project, video, version)) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, who.user.id) == (
            "permission_denied",
            "client.preview.retry",
            "creative.edit",
        )
    assert len(await previews_of(admin_db, version)) == 1


async def test_a_preview_is_asked_for_a_version_of_the_linked_studio_project_only(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, _, _ = await failed_by_the_worker(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    alone, storyboard = await planned_project(creative, owner, clip)
    elsewhere = await render_version(make_context, creative, alone["id"], storyboard["id"])
    unlinked_video = await admin_db.fetchval(
        "SELECT id FROM app.client_project_videos WHERE client_project_id = $1 AND sequence = 2",
        uuid.UUID(project["id"]),
    )

    for version in (elsewhere, clip.version_id, uuid.uuid4()):
        assert error_of(await retry(creative, project, video, version)) == (404, "NOT_FOUND")
    # A video without a studio project has no version at all.
    assert error_of(await retry(creative, project, unlinked_video, elsewhere)) == (404, "NOT_FOUND")
    assert await previews_of(admin_db, elsewhere) == []


# ---------------------------------------------------------------------- scope
async def test_previews_of_another_unit_or_another_video_are_not_found(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    retail_creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, video, version, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    await made_ready(admin_db, preview)
    other_project, other_video, _, _ = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    outsider = retail_creative
    assert error_of(await outsider.client.get(previews_path(project, video))) == (404, "NOT_FOUND")
    assert error_of(await download_url(outsider, project, video, preview["id"])) == (404, "NOT_FOUND")
    assert error_of(await retry(outsider, project, video, version)) == (404, "NOT_FOUND")
    # The preview of one video is not reached through another video or another project.
    assert error_of(await download_url(sales, project, uuid.uuid4(), preview["id"])) == (404, "NOT_FOUND")
    assert error_of(await download_url(sales, other_project, other_video, preview["id"])) == (
        404,
        "NOT_FOUND",
    )
    assert error_of(await download_url(sales, project, video, uuid.uuid4())) == (404, "NOT_FOUND")
    assert error_of(await sales.client.get(previews_path(project, uuid.uuid4()))) == (404, "NOT_FOUND")
    assert await preview_events(admin_db, project, "client.preview.downloaded") == []
