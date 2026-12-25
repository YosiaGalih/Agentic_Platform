"""RENDER_PREVIEW jobs in the media worker (docs/phase-4/DESIGN.md section 5.11; IMPLEMENTATION_PLAN.md Task
9): every version rendered in a studio project linked to a client video gets a watermarked 720p preview, made
by the real sandbox from the stored version, scanned, checked again by the worker and stored in ``kbt-media``
under ``client-previews/<unit>/<preview id>.mp4``. A preview that cannot be made ends FAILED with a code
(anyone with ``creative.edit`` may ask for another); a dead job or a lost worker fails it too, so none stays
QUEUED for good.

The successful path uploads real media and runs the real sandbox (``make test-services``); failures decided
before the sandbox runs use versions recorded without it (``tests/support/versions.py``), whose files are not
in storage."""

from __future__ import annotations

import dataclasses
import hashlib
import uuid
from typing import Any

import asyncpg
import pytest
from app.domains.media.context import MediaContext
from app.domains.media.errors import LeaseLost, SpoolFull
from app.domains.media.jobs import MediaJobKind, claim_media_job
from app.domains.media.preview import PreviewOutcome, PreviewProcessor
from app.domains.media.render import RENDER_NAMESPACE
from app.domains.media.spool import SpoolClient
from app.infrastructure.storage import BUCKETS
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support import sandbox
from tests.support.clients import client_events, create_client, ready_unit
from tests.support.creative import Member, StoredAsset, member, planned_project, request_render
from tests.support.media import Factory, Uploader, keys_under, read_object
from tests.support.previews import job_row, link, preview_row, previews_of, recorded_then_linked
from tests.support.storage import TestStorage
from tests.support.versions import SIZE_BYTES


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


@dataclasses.dataclass
class SpoolStandIn:
    """The worker's spool with ``ensure_space`` replaced: everything else goes to the real spool."""

    real: SpoolClient
    ensure_space_error: Exception | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def ensure_space(self, bytes_needed: int) -> None:
        if self.ensure_space_error is not None:
            raise self.ensure_space_error
        self.real.ensure_space(bytes_needed)


def stand_in(ctx: MediaContext, **changes: Any) -> MediaContext:
    return dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, **changes))  # type: ignore[arg-type]


# ----------------------------------------------------------------------------------------------- helpers
async def preview_events(admin_db: asyncpg.Connection, project: dict[str, Any]) -> list[Any]:
    return await client_events(
        admin_db, "client_project", project["id"], "client.preview.ready", "client.preview.failed"
    )


def probed(data: bytes) -> dict[str, Any]:
    """The sandbox's probe of a stored file."""
    probe = {"op": "probe", "input": "video.mp4", "demuxer": "mov", "expected_kind": "VIDEO"}
    layout = sandbox.submit({"video.mp4": data}, [probe])
    try:
        result = sandbox.wait_for_result(layout, timeout_s=120)
    finally:
        sandbox.remove(layout)
    assert [(step.op, step.code) for step in result.steps] == [("probe", "OK")]
    return dict(result.steps[0].report)


# ------------------------------------------------------------------------------------------- success
async def test_a_version_rendered_in_a_linked_project_gets_a_watermarked_720p_preview(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    uploader = Uploader(creative.client, creative.user.id, creative.unit, test_storage)
    upload = await uploader.upload(
        (sandbox.FIXTURES / "clip_a.mp4").read_bytes(), "kedai.mp4", "video/mp4", "VIDEO"
    )
    assert await worker.run_once()  # the upload is accepted
    studio, storyboard = await planned_project(
        creative, owner, StoredAsset(upload.asset_id, upload.version_id)
    )
    project, video = await link(harness, sales, owner, creative, client, admin_db, studio["id"])
    requested = await request_render(creative.client, studio["id"], storyboard["id"])
    assert requested.status_code == 202, requested.text
    render_id = uuid.UUID(requested.json()["render"]["id"])

    assert await worker.run_once()  # the render: its version, and in the same transaction its preview's job

    version_id = uuid.uuid5(RENDER_NAMESPACE, f"version/{render_id}")
    [queued] = await previews_of(admin_db, version_id)
    assert (queued["status"], queued["client_video_id"], queued["business_unit_id"]) == (
        "QUEUED",
        video,
        creative.unit,
    )
    assert (queued["requested_by"], queued["storage_key"], queued["error_code"]) == (None, None, None)
    job = await job_row(admin_db, queued["id"])
    assert (job["status"], job["business_unit_id"]) == ("QUEUED", creative.unit)

    assert await worker.run_once()  # the preview

    preview = await preview_row(admin_db, queued["id"])
    key = f"client-previews/{creative.unit}/{queued['id']}.mp4"
    assert (preview["status"], preview["storage_key"], preview["error_code"]) == ("READY", key, None)
    assert (await job_row(admin_db, queued["id"]))["status"] == "DONE"
    data = read_object(test_storage, BUCKETS.media, key)
    assert data is not None
    assert (len(data), hashlib.sha256(data).hexdigest()) == (preview["size_bytes"], preview["sha256"])
    report = probed(data)
    assert (report["display_width"], report["display_height"], report["rotation"]) == (720, 1280, 0)
    assert [stream["codec_name"] for stream in report["streams"]] == ["h264", "aac"]
    duration = await admin_db.fetchval(
        "SELECT duration_seconds FROM app.asset_versions WHERE id = $1", version_id
    )
    assert report["duration_s"] == pytest.approx(float(duration), abs=0.1)
    events = await preview_events(admin_db, project)
    assert [(event[0], event[1], event[2]) for event in events] == [
        (
            "client.preview.ready",
            None,
            {
                "video_id": str(video),
                "preview_id": str(queued["id"]),
                "asset_version_id": str(version_id),
                "size_bytes": preview["size_bytes"],
            },
        )
    ]


# ------------------------------------------------------------------------------------------- failures
async def test_a_preview_of_a_version_missing_from_storage_fails(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    project, video, version, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    assert await MediaWorker(make_context()).run_once()

    failed = await preview_row(admin_db, preview["id"])
    assert (failed["status"], failed["error_code"], failed["storage_key"]) == (
        "FAILED",
        "PREVIEW_SOURCE_MISSING",
        None,
    )
    assert (await job_row(admin_db, preview["id"]))["status"] == "DONE"
    # Other tests share the unit: only this preview's own key must be absent.
    assert keys_under(test_storage, BUCKETS.media, f"client-previews/{creative.unit}/{preview['id']}") == []
    events = await preview_events(admin_db, project)
    assert [(event[0], event[2]) for event in events] == [
        (
            "client.preview.failed",
            {
                "video_id": str(video),
                "preview_id": str(preview["id"]),
                "asset_version_id": str(version),
                "error_code": "PREVIEW_SOURCE_MISSING",
            },
        )
    ]


async def test_a_preview_of_a_version_whose_stored_bytes_changed_fails(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    _, _, version, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    key = await admin_db.fetchval("SELECT storage_key FROM app.asset_versions WHERE id = $1", version)
    test_storage.s3(test_storage.root).put_object(Bucket=BUCKETS.media, Key=key, Body=b"\0" * SIZE_BYTES)

    assert await MediaWorker(make_context()).run_once()

    failed = await preview_row(admin_db, preview["id"])
    assert (failed["status"], failed["error_code"]) == ("FAILED", "PREVIEW_SOURCE_INTEGRITY_FAILED")


async def test_a_preview_that_is_no_longer_queued_is_skipped(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    await admin_db.execute(
        "UPDATE app.client_video_previews SET status = 'FAILED', error_code = 'PREVIEW_UNAVAILABLE' "
        "WHERE id = $1",
        preview["id"],
    )

    assert await MediaWorker(make_context()).run_once()

    assert (await job_row(admin_db, preview["id"]))["status"] == "DONE"
    assert (await preview_row(admin_db, preview["id"]))["error_code"] == "PREVIEW_UNAVAILABLE"
    assert await preview_events(admin_db, project) == []


# ------------------------------------------------------------------------------------- dead jobs
async def test_a_preview_waits_for_space_and_fails_when_its_attempts_run_out(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    worker = MediaWorker(stand_in(make_context(), ensure_space_error=SpoolFull("SPOOL_FULL")))

    assert await worker.run_once()

    job = await job_row(admin_db, preview["id"])
    assert (job["status"], job["attempts"], job["last_error_code"]) == ("QUEUED", 1, "SPOOL_FULL")
    assert (await preview_row(admin_db, preview["id"]))["status"] == "QUEUED"  # retried later
    await admin_db.execute(
        "UPDATE app.media_jobs SET run_after = now() - interval '1 second', attempts = max_attempts - 1 "
        "WHERE target_id = $1",
        preview["id"],
    )

    assert await worker.run_once()

    assert (await job_row(admin_db, preview["id"]))["status"] == "DEAD"
    failed = await preview_row(admin_db, preview["id"])
    assert (failed["status"], failed["error_code"]) == ("FAILED", "PREVIEW_UNAVAILABLE")
    assert [event[0] for event in await preview_events(admin_db, project)] == ["client.preview.failed"]


async def test_a_bug_buries_the_job_and_fails_the_preview(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    _, _, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )

    assert await MediaWorker(stand_in(make_context(), ensure_space_error=ValueError("a bug"))).run_once()

    job = await job_row(admin_db, preview["id"])
    assert (job["status"], job["last_error_code"]) == ("DEAD", "VALUE_ERROR")
    failed = await preview_row(admin_db, preview["id"])
    assert (failed["status"], failed["error_code"]) == ("FAILED", "PREVIEW_ERROR")


async def test_the_reclaim_fails_a_preview_no_job_will_finish(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    _, _, _, dead = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    _, _, _, waiting = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    # The job died and the failure that should have followed did not happen (the worker stopped).
    await admin_db.execute(
        "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = 'SPOOL_FULL' WHERE target_id = $1",
        dead["id"],
    )

    await MediaWorker(make_context()).reclaim()

    failed = await preview_row(admin_db, dead["id"])
    assert (failed["status"], failed["error_code"]) == ("FAILED", "PREVIEW_UNAVAILABLE")
    assert (await preview_row(admin_db, waiting["id"]))["status"] == "QUEUED"  # its job will make it
    assert await PreviewProcessor(make_context()).stranded() == []


async def test_a_claim_that_lost_its_lease_writes_nothing(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    ctx = make_context()
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.RENDER_PREVIEW,),
        )
        await session.commit()
    assert job is not None
    assert job.target_id == preview["id"]
    # Another worker reclaimed the job meanwhile.
    await admin_db.execute("UPDATE app.media_jobs SET lease_token = gen_random_uuid() WHERE id = $1", job.id)

    with pytest.raises(LeaseLost):
        await PreviewProcessor(ctx).handle(job)

    assert (await preview_row(admin_db, preview["id"]))["status"] == "QUEUED"
    assert await preview_events(admin_db, project) == []


async def test_a_preview_already_decided_is_skipped_by_the_processor(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    _, _, _, preview = await recorded_then_linked(
        make_context, harness, sales, owner, creative, client, admin_db
    )
    ctx = make_context()
    await admin_db.execute(
        "UPDATE app.client_video_previews SET status = 'FAILED', error_code = 'PREVIEW_ERROR' WHERE id = $1",
        preview["id"],
    )
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.RENDER_PREVIEW,),
        )
        await session.commit()
    assert job is not None

    assert await PreviewProcessor(ctx).handle(job) is PreviewOutcome.SKIPPED
    assert not await PreviewProcessor(ctx).fail(
        business_unit_id=creative.unit, preview_id=preview["id"], code="PREVIEW_UNAVAILABLE"
    )
