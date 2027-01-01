"""The retention purge (PURGE jobs of the media worker) against the real database, with the media role's
grants and row-level security, and the real object storage (docs/phase-2/DESIGN.md section 15). Time passes
through the worker's clock: an upload "completed a day ago" is one completed now, purged by a clock 25 hours
ahead."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path

import asyncpg
import pytest
from app.core.clock import OffsetClock
from app.domains.media import jobs
from app.domains.media.context import MediaContext
from app.domains.media.ingest import IngestProcessor
from app.domains.media.jobs import MediaJobKind
from app.domains.media.purge import PurgeService
from app.domains.media.spool import HEARTBEAT_FILE
from app.infrastructure.storage import BUCKETS
from app.media_worker import SANDBOX_READY, SCAN_ONLY, MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.finance import insert_cost, insert_proof, link_proof
from tests.support.media import (
    QUARANTINE_MARKER,
    Factory,
    Upload,
    Uploader,
    closed_port,
    incoming_purged,
    read_object,
    version_of,
)
from tests.support.sandbox import FIXTURES
from tests.support.storage import TestStorage

PHOTO = (FIXTURES / "photo.png").read_bytes()
SPOOL_MODE = 0o3770  # root (or the worker), the spool group, sticky and setgid
OLD_SPOOL_MODE = 0o2770  # a volume made before the sticky layout


def later(ctx: MediaContext, delta: timedelta) -> MediaContext:
    assert isinstance(ctx.clock, OffsetClock)
    ctx.clock.advance(delta)
    return ctx


async def purged_events(admin_db: asyncpg.Connection, since: int) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT outcome, reason_code, actor_type, business_unit_id, safe_metadata FROM app.audit_logs "
            "WHERE action = 'media.purged' AND seq > $1 ORDER BY seq",
            since,
        )
    )


async def last_seq(admin_db: asyncpg.Connection) -> int:
    return int(await admin_db.fetchval("SELECT coalesce(max(seq), 0) FROM app.audit_logs"))


async def incoming_object(storage: TestStorage, intent_id: uuid.UUID | str) -> bytes | None:
    return await asyncio.to_thread(read_object, storage, BUCKETS.incoming, str(intent_id))


async def rejected(ctx: MediaContext, upload: Upload) -> None:
    """Decide the version without the ingest (as after its retries ran out): the upload stays in storage."""
    assert await IngestProcessor(ctx).fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
    )


@pytest.fixture
def spool(tmp_path: Path) -> Path:
    """A spool of the purge's own: the shared test spool belongs to the sandbox tests."""
    (tmp_path / "jobs").mkdir()
    return tmp_path


# ---------------------------------------------------------------------------------------------- incoming
async def test_an_expired_intent_is_closed_and_its_upload_removed(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    intent = await uploader.declare(PHOTO, "Etalase.png", "image/png", "IMAGE")  # stored, never completed
    since = await last_seq(admin_db)

    report = await PurgeService(later(make_context(media_spool_dir=str(spool)), timedelta(hours=25))).sweep()

    # The upload goes at once. The final pass, which marks the intent, waits a retention window after the
    # expiry: a PUT that started before its URL expired may still finish (see the next test).
    assert (report.intents_expired, report.incoming_removed, report.errors) == (1, 0, [])
    row = await admin_db.fetchrow(
        "SELECT status, incoming_purged_at FROM app.upload_intents WHERE id = $1", uuid.UUID(intent["id"])
    )
    assert row is not None
    assert row["status"] == "EXPIRED"
    assert row["incoming_purged_at"] is None
    assert await incoming_object(test_storage, intent["id"]) is None
    [event] = await purged_events(admin_db, since)
    assert (event["outcome"], event["reason_code"], event["actor_type"], event["business_unit_id"]) == (
        "SUCCESS",
        None,
        "SYSTEM",
        None,
    )
    assert event["safe_metadata"]["intents_expired"] == 1
    assert event["safe_metadata"]["incoming_removed"] == 0


async def test_an_upload_that_lands_after_its_intent_expired_is_removed_a_retention_window_later(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    intent = await uploader.declare(PHOTO, "Etalase.png", "image/png", "IMAGE", store=False)
    ctx = make_context(media_spool_dir=str(spool))
    assert (await PurgeService(later(ctx, timedelta(hours=25))).sweep()).intents_expired == 1
    since = await last_seq(admin_db)

    await uploader.put(intent, PHOTO)  # a slow PUT, started while its URL was valid, finishes now

    # Within the retention window after the expiry (24 h): kept, the intent unmarked.
    assert (await PurgeService(later(ctx, timedelta(hours=22))).sweep()).incoming_removed == 0
    assert await incoming_object(test_storage, intent["id"]) == PHOTO
    # Past it: removed, and the intent marked.
    assert (await PurgeService(later(ctx, timedelta(hours=2))).sweep()).incoming_removed == 1
    assert await incoming_object(test_storage, intent["id"]) is None
    purged = await admin_db.fetchval(
        "SELECT incoming_purged_at FROM app.upload_intents WHERE id = $1", uuid.UUID(intent["id"])
    )
    assert purged is not None
    [event] = await purged_events(admin_db, since)
    assert event["safe_metadata"]["incoming_removed"] == 1


@pytest.mark.parametrize(
    ("stored", "status"),
    [
        pytest.param(True, ("CLEAN", None), id="put again after the ingest"),
        pytest.param(False, ("REJECTED", "UPLOAD_NOT_FOUND"), id="put after the ingest gave up"),
    ],
)
async def test_an_upload_put_after_the_ingest_is_removed_a_retention_window_after_completion(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
    stored: bool,
    status: tuple[str, str | None],
) -> None:
    """The upload URL outlives the ingest (it is valid for its TTL, and a PUT that started in time may
    finish later): a PUT after the ingest re-creates the object the ingest removed, or creates the one it
    did not find. Only the retention purge's final pass marks the intent."""
    intent = await uploader.declare(PHOTO, "Etalase.png", "image/png", "IMAGE", store=stored)
    upload = await uploader.complete(intent, PHOTO)
    assert await MediaWorker(make_context()).run_once()
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == status
    assert await incoming_object(test_storage, upload.intent_id) is None

    await uploader.put(intent, PHOTO)

    ctx = make_context(media_spool_dir=str(spool))
    assert (await PurgeService(later(ctx, timedelta(hours=23))).sweep()).incoming_removed == 0
    assert await incoming_object(test_storage, upload.intent_id) == PHOTO
    assert not await incoming_purged(admin_db, upload)

    assert (await PurgeService(later(ctx, timedelta(hours=2))).sweep()).incoming_removed == 1
    assert await incoming_object(test_storage, upload.intent_id) is None
    assert await incoming_purged(admin_db, upload)
    assert (await version_of(admin_db, upload))["scan_status"] == status[0]  # the verdict stays


async def test_a_pending_intent_within_its_window_is_left_alone(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    intent = await uploader.declare(PHOTO, "Etalase.png", "image/png", "IMAGE")
    since = await last_seq(admin_db)

    report = await PurgeService(later(make_context(media_spool_dir=str(spool)), timedelta(hours=1))).sweep()

    assert (report.intents_expired, report.incoming_removed) == (0, 0)
    status = await admin_db.fetchval(
        "SELECT status FROM app.upload_intents WHERE id = $1", uuid.UUID(intent["id"])
    )
    assert status == "PENDING"
    assert await incoming_object(test_storage, intent["id"]) == PHOTO
    assert await purged_events(admin_db, since) == []  # a purge that removed nothing records nothing


async def test_an_upload_stays_while_its_version_is_scanning_and_goes_after_the_retention(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context(media_spool_dir=str(spool))

    # Still SCANNING a day later (e.g. clamd down): the ingest needs the upload.
    assert (await PurgeService(later(ctx, timedelta(hours=25))).sweep()).incoming_removed == 0
    assert await incoming_object(test_storage, upload.intent_id) == PHOTO

    await rejected(make_context(), upload)
    ctx = make_context(media_spool_dir=str(spool))
    # Decided, but within the retention window.
    assert (await PurgeService(later(ctx, timedelta(hours=23))).sweep()).incoming_removed == 0
    assert await incoming_object(test_storage, upload.intent_id) == PHOTO
    # Past it.
    assert (await PurgeService(later(ctx, timedelta(hours=2))).sweep()).incoming_removed == 1
    assert await incoming_object(test_storage, upload.intent_id) is None
    assert await incoming_purged(admin_db, upload)
    # Idempotent: nothing left to do.
    assert (await PurgeService(ctx).sweep()).incoming_removed == 0


async def test_the_purge_spans_every_business_unit(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    owner, client = await signed_in(harness, seed_user, "owner", ("owner", None))
    everywhere = Uploader(client, owner.id, business_units["STOCK_VIDEO"], test_storage)
    intents = [
        await everywhere.declare(
            PHOTO, "Etalase.png", "image/png", "IMAGE", unit=business_units[code], store=False
        )
        for code in ("STOCK_VIDEO", "CLIENT_SERVICES", "KOPI_RETAIL")
    ]

    report = await PurgeService(later(make_context(media_spool_dir=str(spool)), timedelta(hours=25))).sweep()

    assert report.intents_expired == 3
    statuses = await admin_db.fetch(
        "SELECT status FROM app.upload_intents WHERE id = ANY($1::uuid[])", [i["id"] for i in intents]
    )
    assert [row["status"] for row in statuses] == ["EXPIRED"] * 3


async def test_a_storage_outage_stops_the_purge_and_the_next_one_finishes(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    await rejected(make_context(), upload)
    since = await last_seq(admin_db)
    down = make_context(media_spool_dir=str(spool), storage_endpoint_url=f"http://127.0.0.1:{closed_port()}")

    report = await PurgeService(later(down, timedelta(hours=25))).sweep()

    assert report.incoming_removed == 0
    assert len(report.errors) == 1
    assert not await incoming_purged(admin_db, upload)
    [event] = await purged_events(admin_db, since)
    assert (event["outcome"], event["reason_code"]) == ("FAILED", "STORAGE_UNAVAILABLE")
    assert event["safe_metadata"]["errors"] == 1

    report = await PurgeService(later(make_context(media_spool_dir=str(spool)), timedelta(hours=25))).sweep()

    assert (report.incoming_removed, report.errors) == (1, [])
    assert await incoming_object(test_storage, upload.intent_id) is None
    assert await incoming_purged(admin_db, upload)


# ---------------------------------------------------------------------------------------------- quarantine
async def test_a_quarantined_file_is_removed_after_its_retention_and_the_verdict_stays(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    spool: Path,
) -> None:
    infected = PHOTO + QUARANTINE_MARKER
    upload = await uploader.upload(infected, "Etalase.png", "image/png", "IMAGE")
    assert await MediaWorker(make_context()).run_once()
    key = (await version_of(admin_db, upload))["quarantine_key"]
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.quarantine, key) == infected
    ctx = make_context(media_spool_dir=str(spool))

    assert (await PurgeService(later(ctx, timedelta(days=29))).sweep()).quarantine_removed == 0
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.quarantine, key) == infected

    assert (await PurgeService(later(ctx, timedelta(days=2))).sweep()).quarantine_removed == 1

    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.quarantine, key) is None
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"], version["quarantine_key"]) == (
        "QUARANTINED",
        "MALWARE_DETECTED",
        None,
    )


# ---------------------------------------------------------------------------------------------- downloads
async def _delivery_link(admin_db: asyncpg.Connection, unit: uuid.UUID) -> uuid.UUID:
    """A delivery link of a clean version (inserted as superuser: the delivery API arrives with M3)."""
    user, project, asset, intent, version, link = (uuid.uuid4() for _ in range(6))
    digest = "0" * 64
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, 'Studio', 'ACTIVE', 'https://idp', $3, now(), now())",
        user,
        f"studio-{user}@kbt.test",
        f"sub-{user}",
    )
    await admin_db.execute(
        "INSERT INTO app.creative_projects (id, business_unit_id, title, status, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'Video profil', 'PLANNED', $3, now(), now())",
        project,
        unit,
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'VIDEO', 'Hasil render', 'PROCESSING', 'OWN', $3, now(), now())",
        asset,
        unit,
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.upload_intents (id, business_unit_id, kind, status, filename, extension, mime_type, "
        "size_bytes, sha256, title, source, idempotency_key, request_fingerprint, asset_id, created_by, "
        "created_at, expires_at, completed_at) VALUES ($1, $2, 'VIDEO', 'COMPLETED', 'clip.mp4', 'mp4', "
        "'video/mp4', 1000, $3, 'Clip', 'OWN', $4, $3, $5, $6, now(), now() + interval '1 day', now())",
        intent,
        unit,
        digest,
        f"key-{intent}",
        asset,
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.asset_versions (id, business_unit_id, asset_id, version_number, provenance, "
        "upload_intent_id, sha256, size_bytes, mime_type, extension, scan_status, probe, storage_key, "
        "created_at, updated_at, processed_at) VALUES ($1, $2, $3, 1, 'UPLOAD', $4, $5, 1000, 'video/mp4', "
        "'mp4', 'CLEAN', '{}'::jsonb, $6, now(), now(), now())",
        version,
        unit,
        asset,
        intent,
        digest,
        f"{unit}/{asset}/{version}/original.mp4",
    )
    await admin_db.execute(
        "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
        "expires_at, max_downloads, created_by, created_at) "
        "VALUES ($1, $2, $3, $4, $5, now() + interval '72 hours', 5, $6, now())",
        link,
        unit,
        project,
        version,
        b"\x01" * 32,
        user,
    )
    return link


async def test_delivery_downloads_are_deleted_after_their_retention(
    make_context: Factory, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID], spool: Path
) -> None:
    unit = business_units["CLIENT_SERVICES"]
    link = await _delivery_link(admin_db, unit)
    old, recent = uuid.uuid4(), uuid.uuid4()
    for download, age in ((old, "400 days"), (recent, "10 days")):
        await admin_db.execute(
            "INSERT INTO app.delivery_downloads (id, business_unit_id, link_id, downloaded_at, "
            f"client_network) VALUES ($1, $2, $3, now() - interval '{age}', '203.0.113.0/24')",
            download,
            unit,
            link,
        )

    report = await PurgeService(make_context(media_spool_dir=str(spool))).sweep()

    assert report.downloads_deleted == 1
    left = await admin_db.fetch("SELECT id FROM app.delivery_downloads WHERE link_id = $1", link)
    assert [row["id"] for row in left] == [recent]


# ---------------------------------------------------------------------------------------------- the worker
def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


async def test_job_directories_left_by_a_crash_are_wiped(make_context: Factory, spool: Path) -> None:
    stale, running = spool / "jobs" / str(uuid.uuid4()), spool / "jobs" / str(uuid.uuid4())
    (stale / "out").mkdir(parents=True)
    running.mkdir()
    _age(stale, 3 * 3600)

    report = await PurgeService(
        make_context(media_spool_dir=str(spool), media_sandbox_timeout_seconds=600)
    ).sweep()

    assert report.spool_wiped == 1
    assert not stale.exists()
    assert running.exists()


async def test_at_start_the_worker_wipes_its_spool_and_queues_a_purge(
    make_context: Factory, admin_db: asyncpg.Connection, spool: Path
) -> None:
    left_behind = spool / "jobs" / str(uuid.uuid4())
    (left_behind / "in").mkdir(parents=True)  # fresh: a crashed run's job, not an old one

    await MediaWorker(make_context(media_spool_dir=str(spool))).start()

    assert not left_behind.exists()
    rows = await admin_db.fetch("SELECT kind, status FROM app.media_jobs")
    assert [tuple(row) for row in rows] == [("PURGE", "QUEUED")]


async def test_a_weak_spool_refuses_uploads_in_staging_and_purges_go_on(
    make_context: Factory, admin_db: asyncpg.Connection, spool: Path
) -> None:
    """A spool volume from before the sticky layout (mode 2770): staging and production claim no upload until
    it is fixed (proofs are still scanned: they never touch the spool); local and test only log it."""
    (spool / HEARTBEAT_FILE).touch()  # the sandbox is up
    for directory in (spool, spool / "jobs"):
        os.chmod(directory, OLD_SPOOL_MODE)

    staging = MediaWorker(make_context(app_env="staging", media_spool_dir=str(spool)))
    await staging.start()
    assert await staging.ready_kinds() == SCAN_ONLY
    assert await staging.run_once()  # the purge queued at start still runs

    local = MediaWorker(make_context(media_spool_dir=str(spool)))
    await local.start()
    assert await local.ready_kinds() == SANDBOX_READY

    for directory in (spool, spool / "jobs"):
        os.chmod(directory, SPOOL_MODE)
    fixed = MediaWorker(make_context(app_env="staging", media_spool_dir=str(spool)))
    await fixed.start()
    assert await fixed.ready_kinds() == SANDBOX_READY
    rows = await admin_db.fetch("SELECT status FROM app.media_jobs WHERE kind = 'PURGE'")
    assert "DONE" in {row["status"] for row in rows}


async def test_the_worker_runs_the_purge_even_while_clamd_is_down(
    make_context: Factory, admin_db: asyncpg.Connection, spool: Path
) -> None:
    worker = MediaWorker(make_context(clamd_port=closed_port(), media_spool_dir=str(spool)))
    await worker.enqueue_purge()
    await worker.enqueue_purge()  # one purge at a time

    assert await worker.run_once()
    assert not await worker.run_once()

    rows = await admin_db.fetch("SELECT status, business_unit_id FROM app.media_jobs WHERE kind = 'PURGE'")
    assert [tuple(row) for row in rows] == [("DONE", None)]


async def test_a_purge_job_is_claimed_before_waiting_ingest_jobs_only_when_due(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, spool: Path
) -> None:
    """With clamd down the worker still claims PURGE jobs and leaves INGEST jobs queued."""
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context(clamd_port=closed_port(), media_spool_dir=str(spool))
    async with ctx.database.session() as session:
        await jobs.enqueue_purge(session, now=ctx.clock.now())
        await session.commit()

    assert await MediaWorker(ctx).run_once()

    kinds = await admin_db.fetch("SELECT kind, status FROM app.media_jobs ORDER BY kind")
    assert {(row["kind"], row["status"]) for row in kinds} == {
        (MediaJobKind.INGEST.value, "QUEUED"),
        (MediaJobKind.PURGE.value, "DONE"),
    }
    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"


# ------------------------------------------------------------------ proofs nobody used
async def test_a_proof_nobody_used_for_thirty_days_is_removed_and_a_used_one_stays(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    business_units: dict[str, uuid.UUID],
    spool: Path,
) -> None:
    ctx = make_context(media_spool_dir=str(spool))
    now, unit, person = ctx.clock.now(), business_units["CLIENT_SERVICES"], uploader.user_id
    when = {"scan_status": "CLEAN", "scanned_at": now, "created_at": now, "updated_at": now}
    unused, used, young = [await insert_proof(admin_db, unit, person, **when) for _ in range(3)]
    await admin_db.execute(
        "UPDATE app.client_document_files SET created_at = created_at + interval '5 days' WHERE id = $1",
        young,
    )
    await link_proof(admin_db, unit, person, await insert_cost(admin_db, unit, person), used)
    keys = {file: f"client-documents/{unit}/{file}" for file in (unused, used, young)}
    s3 = test_storage.s3(test_storage.root)
    for key in keys.values():
        await asyncio.to_thread(s3.put_object, Bucket=BUCKETS.media, Key=key, Body=PHOTO)
    since = await last_seq(admin_db)

    assert (await PurgeService(later(ctx, timedelta(days=29))).sweep()).proofs_removed == 0
    assert (await PurgeService(later(ctx, timedelta(days=2))).sweep()).proofs_removed == 1

    rows = await admin_db.fetch(
        "SELECT id, scan_status, removed_at IS NOT NULL AS removed FROM app.client_document_files "
        "WHERE id = ANY($1::uuid[])",
        list(keys),
    )
    assert {row["id"]: (row["scan_status"], row["removed"]) for row in rows} == {
        unused: ("PURGED", True),
        used: ("CLEAN", False),
        young: ("CLEAN", False),
    }
    left = {
        file: await asyncio.to_thread(read_object, test_storage, BUCKETS.media, key) is not None
        for file, key in keys.items()
    }
    assert left == {unused: False, used: True, young: True}
    [event] = await purged_events(admin_db, since)
    assert event["safe_metadata"]["proofs_removed"] == 1


async def test_a_proof_that_storage_kept_is_removed_by_the_next_purge(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    spool: Path,
) -> None:
    ctx = make_context(media_spool_dir=str(spool))
    now = ctx.clock.now()
    when = {"scan_status": "REJECTED", "scanned_at": now, "created_at": now, "updated_at": now}
    proof = await insert_proof(admin_db, business_units["CLIENT_SERVICES"], uploader.user_id, **when)
    status = "SELECT scan_status, removed_at FROM app.client_document_files WHERE id = $1"

    down = make_context(media_spool_dir=str(spool), storage_endpoint_url=f"http://127.0.0.1:{closed_port()}")
    report = await PurgeService(later(down, timedelta(days=31))).sweep()
    assert report.proofs_removed == 0
    assert report.errors
    assert tuple(await admin_db.fetchrow(status, proof)) == ("PURGED", None)

    assert (await PurgeService(later(ctx, timedelta(days=31))).sweep()).proofs_removed == 1
    assert (await admin_db.fetchrow(status, proof))["removed_at"] is not None
    assert (await PurgeService(ctx).sweep()).proofs_removed == 0
