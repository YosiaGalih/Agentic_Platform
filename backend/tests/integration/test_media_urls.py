"""Signed media URLs (docs/phase-2/DESIGN.md section 5.6): thumbnails and previews for everyone who may read
the library; originals only with ``assets.download_original``, each one quota-limited and audited without the
URL. Files are made READY by the real media worker (ClamAV, sandbox) and fetched from the test storage as a
browser would."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import httpx
import pytest
from app.infrastructure.storage import BUCKETS, content_disposition
from app.media_worker import MediaWorker

from tests.conftest import APP_ORIGIN, Harness, HarnessFactory, SeedUser, login
from tests.support.agents import signed_in
from tests.support.assets import (
    ASSETS,
    all_audit_text,
    asset_events,
    error_of,
    fetch_signed,
    insert_render_output,
    insert_upload_version,
    last_denial,
    signed_query,
)
from tests.support.media import QUARANTINE_MARKER, Factory, Upload, Uploader, read_object, version_of
from tests.support.sandbox import FIXTURES
from tests.support.storage import TestStorage

ISSUED = "asset.media_url_issued"


async def _ready(
    uploader: Uploader, make_context: Factory, fixture: str, filename: str, mime: str, kind: str
) -> Upload:
    data = (FIXTURES / fixture).read_bytes()
    upload = await uploader.upload(data, filename, mime, kind, title="Rekaman klien")
    assert await MediaWorker(make_context()).run_once()
    return upload


async def _video(uploader: Uploader, make_context: Factory, filename: str = "Pagi di kebun.mp4") -> Upload:
    return await _ready(uploader, make_context, "clip_a.mp4", filename, "video/mp4", "VIDEO")


async def _original(
    client: httpx.AsyncClient, asset_id: uuid.UUID, purpose: str = "DOWNLOAD"
) -> httpx.Response:
    return await client.post(f"{ASSETS}/{asset_id}/original-url", json={"purpose": purpose})


async def _preview(
    client: httpx.AsyncClient, asset_id: uuid.UUID, variant: str = "preview"
) -> httpx.Response:
    return await client.get(f"{ASSETS}/{asset_id}/preview-url", params={"variant": variant})


def _check_signed(signed: dict[str, Any]) -> str:
    """The URL of a signed-URL response, after checking it is short-lived and names the public origin."""
    url = signed["url"]
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == APP_ORIGIN  # the edge forwards it to storage
    assert signed_query(url)["X-Amz-Expires"] == "300"
    remaining = datetime.fromisoformat(signed["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)
    # The lifetime itself, so a client measures it with its own clock rather than trusting it to agree.
    assert signed["expires_in_seconds"] == 300
    return url


# ---------------------------------------------------------------------- previews
async def test_readers_get_a_thumbnail_and_a_preview_of_a_ready_video(
    uploader: Uploader,
    make_context: Factory,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
) -> None:
    upload = await _video(uploader, make_context)
    version = await version_of(admin_db, upload)
    _, viewer = await signed_in(harness, seed_user, "viewer", ("viewer_auditor", "CLIENT_SERVICES"))

    asset = (await viewer.get(f"{ASSETS}/{upload.asset_id}")).json()
    listed = (await viewer.get(ASSETS)).json()["items"]
    preview = await _preview(viewer, upload.asset_id)

    assert asset["status"] == "READY"
    assert listed[0]["thumbnail"] is not None
    thumbnail = await fetch_signed(test_storage, _check_signed(asset["thumbnail"]))
    assert thumbnail.status_code == 200, thumbnail.text
    assert thumbnail.headers["content-type"] == "image/jpeg"
    assert thumbnail.content == read_object(test_storage, BUCKETS.media, version["thumbnail_key"])
    assert preview.status_code == 200, preview.text
    played = await fetch_signed(test_storage, _check_signed(preview.json()))
    assert played.status_code == 200
    assert (played.headers["content-type"], played.headers["content-disposition"]) == ("video/mp4", "inline")
    assert played.content == read_object(test_storage, BUCKETS.media, version["preview_key"])
    # Derivatives are for looking: not counted, not audited.
    assert await asset_events(admin_db, upload.asset_id, ISSUED) == []


async def test_a_file_has_only_the_derivatives_its_kind_makes(
    uploader: Uploader, make_context: Factory
) -> None:
    image = await _ready(uploader, make_context, "photo.png", "Etalase.png", "image/png", "IMAGE")
    music = await _ready(uploader, make_context, "music.mp3", "Jingle.mp3", "audio/mpeg", "AUDIO")

    assert (await _preview(uploader.client, image.asset_id, "thumbnail")).status_code == 200
    assert error_of(await _preview(uploader.client, image.asset_id)) == (409, "VARIANT_NOT_AVAILABLE")
    assert error_of(await _preview(uploader.client, music.asset_id, "thumbnail")) == (
        409,
        "VARIANT_NOT_AVAILABLE",
    )
    assert (await uploader.client.get(f"{ASSETS}/{music.asset_id}")).json()["thumbnail"] is None
    assert error_of(await _preview(uploader.client, image.asset_id, "original")) == (400, "VALIDATION_FAILED")


# ---------------------------------------------------------------------- media facts of a version
def _facts(asset: dict[str, Any]) -> tuple[Any, ...]:
    version = asset["latest_version"]
    keys = ("duration_seconds", "display_width", "display_height", "has_audio", "warnings")
    return tuple(version[key] for key in keys)


async def test_a_clean_version_shows_its_media_facts(uploader: Uploader, make_context: Factory) -> None:
    video = await _video(uploader, make_context)
    image = await _ready(uploader, make_context, "photo.png", "Etalase.png", "image/png", "IMAGE")
    music = await _ready(uploader, make_context, "music.mp3", "Jingle.mp3", "audio/mpeg", "AUDIO")
    waiting = await uploader.upload((FIXTURES / "clip_b.mp4").read_bytes(), "Antre.mp4", "video/mp4", "VIDEO")

    facts = {
        name: _facts((await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json())
        for name, upload in {"video": video, "image": image, "music": music, "waiting": waiting}.items()
    }

    # The fixtures are 2 s long; the encoders' padding may add a few milliseconds.
    duration, *rest = facts["video"]
    assert 2.0 <= duration < 2.1
    assert rest == [320, 240, True, []]
    assert facts["image"] == (None, 64, 48, False, [])
    duration, *rest = facts["music"]
    assert 2.0 <= duration < 2.1
    assert rest == [None, None, True, []]
    assert facts["waiting"] == (None, None, None, None, [])  # nothing is known before the scan


async def test_only_known_ingest_warnings_are_shown(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, make_context)

    async def shown(stored: object) -> list[str]:
        await admin_db.execute(
            """UPDATE app.asset_versions SET probe = jsonb_set(probe, '{warnings}', $2) WHERE id = $1""",
            upload.version_id,
            stored,  # the connection encodes it as JSON
        )
        asset = (await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json()
        warnings: list[str] = asset["latest_version"]["warnings"]
        return warnings

    # The probe comes from the media sandbox: a code the API does not know is dropped, and the order is fixed.
    assert await shown(["DATA_STREAMS_IGNORED", "<b>NEW_CODE</b>", "HDR_SOURCE"]) == [
        "HDR_SOURCE",
        "DATA_STREAMS_IGNORED",
    ]
    assert await shown("HDR_SOURCE") == []  # not a list


# ---------------------------------------------------------------------- originals
async def test_a_producer_downloads_the_original_and_the_issue_is_audited_without_the_url(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    upload = await _video(uploader, make_context)

    download = await _original(uploader.client, upload.asset_id, "DOWNLOAD")
    play = await _original(uploader.client, upload.asset_id, "PLAY")

    assert download.status_code == 200, download.text
    saved = await fetch_signed(test_storage, _check_signed(download.json()))
    assert saved.status_code == 200
    assert saved.content == upload.data
    assert saved.headers["content-type"] == "video/mp4"
    assert saved.headers["content-disposition"] == content_disposition("attachment", "Pagi di kebun.mp4")
    played = await fetch_signed(test_storage, _check_signed(play.json()))
    assert played.headers["content-disposition"] == content_disposition("inline", "Pagi di kebun.mp4")
    assert await asset_events(admin_db, upload.asset_id, ISSUED) == [
        (
            ISSUED,
            uploader.user_id,
            {"version_id": str(upload.version_id), "purpose": "DOWNLOAD", "kind": "ORIGINAL"},
        ),
        (
            ISSUED,
            uploader.user_id,
            {"version_id": str(upload.version_id), "purpose": "PLAY", "kind": "ORIGINAL"},
        ),
    ]
    audit = await all_audit_text(admin_db)
    assert "X-Amz" not in audit
    assert signed_query(download.json()["url"])["X-Amz-Signature"] not in audit


async def test_the_original_is_served_as_the_type_it_was_validated_as(
    uploader: Uploader, make_context: Factory, test_storage: TestStorage
) -> None:
    # Browsers report MP3 as audio/mp3 too; the upload is accepted as, and served as, audio/mpeg.
    music = await _ready(uploader, make_context, "music.mp3", "Jingle.mp3", "audio/mp3", "AUDIO")

    played = await fetch_signed(
        test_storage, (await _original(uploader.client, music.asset_id, "PLAY")).json()["url"]
    )

    assert played.status_code == 200
    assert played.headers["content-type"] == "audio/mpeg"
    assert played.content == music.data


@pytest.mark.parametrize(
    "filename",
    [
        'Rapat "final"; filename=evil.exe; ☕ klien.mp4',
        "klien\r\nX-Injected: 1 rapat.mp4",
        "视频 " + "panjang " * 30 + ".mp4",  # 247 characters; filename* keeps 200
    ],
)
async def test_hostile_file_names_cannot_break_the_download_header(
    uploader: Uploader, make_context: Factory, test_storage: TestStorage, filename: str
) -> None:
    upload = await _video(uploader, make_context, filename)
    stored_name = (await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json()["original_filename"]

    saved = await fetch_signed(
        test_storage, (await _original(uploader.client, upload.asset_id)).json()["url"]
    )

    assert saved.status_code == 200, saved.text
    header = saved.headers["content-disposition"]
    assert header == content_disposition("attachment", stored_name)
    assert header.startswith('attachment; filename="')
    assert header.count('"') == 2  # one quoted ASCII fallback, nothing breaks out of it
    assert "x-injected" not in saved.headers
    assert all(32 <= ord(char) < 127 for char in header)


@pytest.mark.parametrize("role", ["viewer_auditor", "marketing_operator"])
async def test_readers_can_preview_but_not_fetch_originals(
    uploader: Uploader,
    make_context: Factory,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    role: str,
) -> None:
    upload = await _video(uploader, make_context)
    reader, client = await signed_in(harness, seed_user, "reader", (role, "CLIENT_SERVICES"))

    assert (await _preview(client, upload.asset_id)).status_code == 200
    denied = await _original(client, upload.asset_id)

    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, reader.id) == (
        "permission_denied",
        "asset.media_url.issue",
        "assets.download_original",
    )
    assert await asset_events(admin_db, upload.asset_id, ISSUED) == []


async def test_files_that_are_not_clean_have_no_urls(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    infected = (FIXTURES / "photo.png").read_bytes() + QUARANTINE_MARKER
    quarantined = await uploader.upload(infected, "Etalase.png", "image/png", "IMAGE")
    assert await MediaWorker(make_context()).run_once()
    rejected = await uploader.upload(b"bukan video" * 10, "Palsu.mp4", "video/mp4", "VIDEO")
    assert await MediaWorker(make_context()).run_once()
    clip = (FIXTURES / "clip_b.mp4").read_bytes()
    processing = await uploader.upload(clip, "Antre.mp4", "video/mp4", "VIDEO")  # the worker has not run

    for upload, status in ((quarantined, "QUARANTINED"), (rejected, "REJECTED"), (processing, "PROCESSING")):
        asset = (await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json()
        assert (asset["status"], asset["thumbnail"]) == (status, None)
        thumbnail = await _preview(uploader.client, upload.asset_id, "thumbnail")
        assert error_of(thumbnail) == (409, "ASSET_NOT_READY")
        assert error_of(await _original(uploader.client, upload.asset_id)) == (409, "ASSET_NOT_READY")
        assert await asset_events(admin_db, upload.asset_id, ISSUED) == []


async def test_an_asset_shows_its_newest_version_and_serves_the_one_the_worker_accepted(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, make_context)
    newer = await insert_upload_version(admin_db, upload.asset_id, upload.unit, uploader.user_id, number=2)

    shown = (await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json()
    page = (await uploader.client.get(ASSETS)).json()
    [listed] = [item for item in page["items"] if item["id"] == str(upload.asset_id)]
    for asset in (shown, listed):
        latest = asset["latest_version"]
        assert (latest["id"], latest["version_number"], latest["scan_status"]) == (str(newer), 2, "SCANNING")
        # The thumbnail and the files are still those of version 1, the clean one.
        assert f"/{upload.version_id}/thumb.jpg" in urlsplit(asset["thumbnail"]["url"]).path
    original = await _original(uploader.client, upload.asset_id)
    assert original.status_code == 200, original.text
    assert urlsplit(original.json()["url"]).path.endswith(f"/{upload.version_id}/original.mp4")


async def test_render_outputs_are_not_served_as_uploads(
    uploader: Uploader, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    render = await insert_render_output(admin_db, business_units["CLIENT_SERVICES"])

    assert error_of(await _original(uploader.client, render)) == (409, "NOT_AN_UPLOAD")
    assert error_of(await _preview(uploader.client, render)) == (409, "ASSET_NOT_READY")


# ---------------------------------------------------------------------- quota
async def test_full_resolution_urls_are_limited_per_user_and_hour(
    make_harness: HarnessFactory,
    uploader: Uploader,
    make_context: Factory,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
) -> None:
    upload = await _video(uploader, make_context)
    limited = await make_harness(media_url_rate_limit_per_hour=2)
    producer, client = await signed_in(
        limited, seed_user, "producer", ("creative_operator", "CLIENT_SERVICES")
    )

    issued = [await _original(client, upload.asset_id) for _ in range(2)]
    refused = await _original(client, upload.asset_id)

    assert [response.status_code for response in issued] == [200, 200]
    assert error_of(refused) == (429, "RATE_LIMITED")
    assert 0 < int(refused.headers["Retry-After"]) <= 3600
    events = await asset_events(admin_db, upload.asset_id, ISSUED)
    assert [actor for _, actor, _ in events] == [producer.id, producer.id]  # the refused one is not audited
    previews = [(await _preview(client, upload.asset_id)).status_code for _ in range(3)]
    assert previews == [200, 200, 200]  # previews are not counted
    assert (await _original(uploader.client, upload.asset_id)).status_code == 200  # another user's allowance


async def test_without_redis_no_original_url_is_issued(
    make_harness: HarnessFactory,
    uploader: Uploader,
    make_context: Factory,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
) -> None:
    upload = await _video(uploader, make_context)
    healthy = await make_harness()
    user = await seed_user("producer", ("creative_operator", "CLIENT_SERVICES"))
    signed = healthy.client()
    await login(healthy, signed, user, mfa=True)
    degraded = await make_harness(redis_url="redis://127.0.0.1:1/0")
    client = degraded.client(**{"X-CSRF-Token": signed.headers["X-CSRF-Token"]})
    client.cookies.set("__Host-session", signed.cookies["__Host-session"])

    refused = await _original(client, upload.asset_id)

    assert error_of(refused) == (503, "SERVICE_UNAVAILABLE")  # the quota fails closed
    assert await asset_events(admin_db, upload.asset_id, ISSUED) == []
    assert (await _preview(client, upload.asset_id)).status_code == 200  # previews need no quota
