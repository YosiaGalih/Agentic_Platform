"""The media worker's ingest against the real services: PostgreSQL with the media role and row-level security,
object storage with the media account's grants, clamd (with a test-only signature, scripts/
test-media-services.sh) and the network-less sandbox. Uploads go through the real API (intent, signed PUT,
completion); the worker then claims the INGEST job and records exactly one outcome per version
(docs/phase-2/DESIGN.md sections 5 and 19)."""

from __future__ import annotations

import asyncio
import io
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
import structlog
from app.core.clock import OffsetClock
from app.domains.media import ingest as ingest_module
from app.domains.media import jobs
from app.domains.media.errors import LeaseLost
from app.domains.media.ingest import IngestOutcome, IngestProcessor
from app.domains.media.jobs import MediaJobKind
from app.domains.media.scanner import ClamdVersion, ScanKind
from app.domains.media.spool import SpoolClient
from app.infrastructure.storage import BUCKETS
from app.media_worker import MediaWorker
from structlog.testing import CapturingLogger

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.media import (
    MP4_HEAD,
    QUARANTINE_MARKER,
    Factory,
    Upload,
    Uploader,
    asset_of,
    audit_of,
    claim,
    closed_port,
    incoming_purged,
    job_of,
    keys_under,
    notifications_of,
    read_object,
    spool_jobs,
    version_of,
)
from tests.support.media_files import claim_duration
from tests.support.sandbox import FIXTURES, SPOOL_DIR
from tests.support.storage import TestStorage


# ----------------------------------------------------------------------------------------------- clean
@pytest.mark.parametrize(
    ("fixture", "filename", "mime", "kind", "derivatives"),
    [
        ("clip_a.mp4", "Pagi di kebun.mp4", "video/mp4", "VIDEO", ("thumb.jpg", "preview.mp4")),
        ("photo.png", "Etalase.png", "image/png", "IMAGE", ("thumb.jpg",)),
        ("music.mp3", "Jingle.mp3", "audio/mpeg", "AUDIO", ()),
    ],
)
async def test_a_clean_upload_becomes_ready_with_its_derivatives(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    fixture: str,
    filename: str,
    mime: str,
    kind: str,
    derivatives: tuple[str, ...],
) -> None:
    upload = await uploader.upload((FIXTURES / fixture).read_bytes(), filename, mime, kind)
    before = spool_jobs()

    assert await MediaWorker(make_context()).run_once()

    version = await version_of(admin_db, upload)
    extension = filename.rsplit(".", 1)[1]
    assert (version["scan_status"], version["reason_code"], version["quarantine_key"]) == (
        "CLEAN",
        None,
        None,
    )
    assert version["storage_key"] == f"{upload.prefix}/original.{extension}"
    assert version["thumbnail_key"] == (f"{upload.prefix}/thumb.jpg" if "thumb.jpg" in derivatives else None)
    assert version["preview_key"] == (
        f"{upload.prefix}/preview.mp4" if "preview.mp4" in derivatives else None
    )
    assert isinstance(version["probe"]["warnings"], list)
    assert version["processed_at"] is not None
    assert version["scanner_engine"] == "1.5.5"
    assert version["scanner_signatures"]
    assert version["scanner_signature_date"] is not None
    assert version["ffmpeg_version"]
    if kind == "IMAGE":
        assert (version["display_width"], version["display_height"]) == (
            version["probe"]["display_width"],
            version["probe"]["display_height"],
        )
    else:
        assert version["duration_seconds"] > 0
    assert await asset_of(admin_db, upload) == ("READY", upload.version_id)

    stored = await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix)
    assert stored == sorted([version["storage_key"], *(f"{upload.prefix}/{name}" for name in derivatives)])
    assert (
        await asyncio.to_thread(read_object, test_storage, BUCKETS.media, version["storage_key"])
        == upload.data
    )
    for name in derivatives:
        output = await asyncio.to_thread(read_object, test_storage, BUCKETS.media, f"{upload.prefix}/{name}")
        assert output is not None
        assert output[:3] == b"\xff\xd8\xff" if name == "thumb.jpg" else output[4:8] == b"ftyp"
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id)) is None
    assert not await incoming_purged(admin_db, upload)  # the retention purge's final pass marks it
    assert (await job_of(admin_db, upload))["status"] == "DONE"
    assert spool_jobs() == before  # the worker removed its workspace

    [audit] = await audit_of(admin_db, upload)
    action, outcome, reason, actor_type, actor_user, unit, metadata = audit
    assert (action, outcome, reason, actor_type, actor_user, unit) == (
        "asset.scan.clean",
        "SUCCESS",
        None,
        "SYSTEM",
        None,
        upload.unit,
    )
    assert metadata["version_id"] == str(upload.version_id)
    assert metadata["size_bytes"] == len(upload.data)
    assert await notifications_of(admin_db, upload) == [
        ("ASSET_READY", "Aset siap dipakai", upload.title, f"/assets/{upload.asset_id}", upload.unit)
    ]


# ------------------------------------------------------------------------------------------ quarantine
async def test_an_infected_upload_is_quarantined_and_never_processed(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    infected = (FIXTURES / "photo.png").read_bytes() + QUARANTINE_MARKER  # a valid PNG to every other check
    upload = await uploader.upload(infected, "Etalase.png", "image/png", "IMAGE")

    assert await MediaWorker(make_context()).run_once()

    version = await version_of(admin_db, upload)
    key = f"{upload.unit}/{upload.version_id}"
    assert (version["scan_status"], version["reason_code"], version["quarantine_key"]) == (
        "QUARANTINED",
        "MALWARE_DETECTED",
        key,
    )
    assert (version["storage_key"], version["thumbnail_key"], version["probe"]) == (None, None, None)
    assert version["scanner_signatures"]
    assert await asset_of(admin_db, upload) == ("QUARANTINED", None)
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.quarantine, key) == infected
    assert await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix) == []
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id)) is None
    assert not await incoming_purged(admin_db, upload)  # the retention purge's final pass marks it

    [audit] = await audit_of(admin_db, upload)
    assert audit[:6] == ("asset.scan.quarantined", "FAILED", "MALWARE_DETECTED", "SYSTEM", None, upload.unit)
    assert audit[6]["signature"] == "KBT.Test.QuarantineMarker-1.UNOFFICIAL"
    assert await notifications_of(admin_db, upload) == [
        (
            "ASSET_QUARANTINED",
            "Upload dikarantina",
            f"{upload.title} (kode MALWARE_DETECTED)",
            f"/assets/{upload.asset_id}",
            upload.unit,
        )
    ]


# ------------------------------------------------------------------------------------------ rejections
def eicar() -> bytes:
    """The EICAR test file, assembled at runtime (it never sits in the repository whole)."""
    return ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*").encode()


CLIP = (FIXTURES / "clip_a.mp4").read_bytes()
PHOTO = (FIXTURES / "photo.png").read_bytes()
JPEG_HEAD = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
HLS_PLAYLIST = b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
VIDEO = ("Rapat klien.mp4", "video/mp4", "VIDEO")
REJECTIONS = [
    pytest.param("UPLOAD_NOT_FOUND", CLIP, VIDEO, {"store": False}, id="never stored"),
    pytest.param(
        "UPLOAD_SIZE_MISMATCH", CLIP, VIDEO, {"store": False, "stored_instead": CLIP + b"!"}, id="other size"
    ),
    pytest.param(
        "SHA256_MISMATCH", CLIP, VIDEO, {"store": False, "stored_instead": CLIP[:-1] + b"!"}, id="other bytes"
    ),
    pytest.param("TYPE_MISMATCH", PHOTO, VIDEO, {}, id="png named mp4"),
    pytest.param("TYPE_MISMATCH", HLS_PLAYLIST, VIDEO, {}, id="playlist named mp4"),
    pytest.param("TYPE_MISMATCH", eicar(), VIDEO, {}, id="eicar named mp4"),  # never reaches the scanner
    pytest.param(
        "EMBEDDED_MARKUP",
        MP4_HEAD + b"<html><script>alert(1)</script></html>",
        VIDEO,
        {},
        id="mp4 html polyglot",
    ),
    pytest.param(
        "EMBEDDED_MARKUP",
        JPEG_HEAD + b"<svg onload=alert(document.cookie)>",
        ("Etalase.jpg", "image/jpeg", "IMAGE"),
        {},
        id="jpeg svg polyglot",
    ),
    pytest.param(
        "DECODE_FAILED", CLIP[: len(CLIP) * 2 // 3], VIDEO, {}, id="truncated clip"
    ),  # in the sandbox
    pytest.param(
        "MULTIPLE_IMAGES", PHOTO + PHOTO, ("Etalase.png", "image/png", "IMAGE"), {}, id="two pngs glued"
    ),
]


@pytest.mark.parametrize(("code", "data", "declared", "options"), REJECTIONS)
async def test_an_upload_that_fails_validation_is_rejected_with_its_reason(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    code: str,
    data: bytes,
    declared: tuple[str, str, str],
    options: dict[str, Any],
) -> None:
    upload = await uploader.upload(data, *declared, **options)
    before = spool_jobs()

    assert await MediaWorker(make_context()).run_once()

    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", code)
    assert (version["storage_key"], version["quarantine_key"], version["probe"]) == (None, None, None)
    assert await asset_of(admin_db, upload) == ("REJECTED", None)
    assert await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix) == []
    assert await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id)) is None
    assert not await incoming_purged(admin_db, upload)  # the retention purge's final pass marks it
    assert (await job_of(admin_db, upload))["status"] == "DONE"
    assert spool_jobs() == before
    [audit] = await audit_of(admin_db, upload)
    assert audit[:6] == ("asset.ingest.rejected", "FAILED", code, "SYSTEM", None, upload.unit)
    assert await notifications_of(admin_db, upload) == [
        (
            "ASSET_REJECTED",
            "Upload ditolak",
            f"{upload.title} (kode {code})",
            f"/assets/{upload.asset_id}",
            upload.unit,
        )
    ]


async def test_a_clip_is_judged_and_kept_by_how_long_it_plays_not_by_what_its_headers_claim(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    # 2 s of video whose headers claim half a second, under a limit of one second.
    claims_less = await uploader.upload(claim_duration((FIXTURES / "clip_b.mp4").read_bytes(), 0.5), *VIDEO)
    assert await MediaWorker(make_context(media_max_video_seconds=1)).run_once()
    version = await version_of(admin_db, claims_less)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "TOO_LONG")
    assert version["probe"] is None

    # Within the limits it is accepted, and what a render will read is the decoded length.
    upload = await uploader.upload(claim_duration(CLIP, 1.5), *VIDEO)
    assert await MediaWorker(make_context()).run_once()
    version = await version_of(admin_db, upload)
    assert version["scan_status"] == "CLEAN"
    assert float(version["duration_seconds"]) == pytest.approx(2.0, abs=0.01)
    assert version["probe"]["duration_s"] == pytest.approx(2.0, abs=0.01)


# -------------------------------------------------------------------------------------- failing closed
async def test_while_clamd_is_down_no_ingest_job_is_claimed(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")

    assert not await MediaWorker(make_context(clamd_port=closed_port())).run_once()

    assert (await job_of(admin_db, upload))["status"] == "QUEUED"
    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"


async def test_without_a_sandbox_heartbeat_no_ingest_job_is_claimed(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, tmp_path: Any
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    (tmp_path / "jobs").mkdir()

    assert not await MediaWorker(make_context(media_spool_dir=str(tmp_path))).run_once()

    assert (await job_of(admin_db, upload))["status"] == "QUEUED"


async def test_a_scanner_failure_is_retried_and_rejects_the_version_after_the_last_attempt(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context(clamd_port=closed_port())
    worker = MediaWorker(ctx)
    assert isinstance(ctx.clock, OffsetClock)

    for attempt in range(1, jobs.MAX_ATTEMPTS + 1):
        await worker.process(await claim(ctx))
        job = await job_of(admin_db, upload)
        assert (job["attempts"], job["last_error_code"]) == (attempt, "CLAMD_UNAVAILABLE")
        if attempt < jobs.MAX_ATTEMPTS:
            # Retried later, and nothing is decided meanwhile: the version stays SCANNING, the upload stays.
            assert job["status"] == "QUEUED"
            assert job["run_after"] > ctx.clock.now()
            assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"
            assert (
                await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id))
                == upload.data
            )
            ctx.clock.advance(timedelta(hours=1))

    assert (await job_of(admin_db, upload))["status"] == "DEAD"
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_UNAVAILABLE")
    assert await asset_of(admin_db, upload) == ("REJECTED", None)
    [audit] = await audit_of(admin_db, upload)
    assert audit[:3] == ("asset.ingest.rejected", "FAILED", "INGEST_UNAVAILABLE")
    # The upload is kept for the retention purge, not deleted by a failing worker.
    assert (
        await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id))
        == upload.data
    )


async def test_stale_signatures_never_pass_a_file_in_a_hardened_environment(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context(app_env="staging", clamav_max_signature_age_days=7)
    assert isinstance(ctx.clock, OffsetClock)
    ctx.clock.advance(timedelta(days=60))  # the signatures of any image are older than a week by then

    await MediaWorker(ctx).process(await claim(ctx))

    job = await job_of(admin_db, upload)
    assert (job["status"], job["last_error_code"]) == ("QUEUED", "CLAMAV_SIGNATURES_STALE")
    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"


async def test_the_real_scanner_detects_the_eicar_test_file(make_context: Factory) -> None:
    """The INSTREAM client against the real clamd and its stock signatures (only a whole EICAR file matches,
    which is why the quarantine tests use the test-only signature)."""
    data = eicar()
    verdict = await make_context().clamd.scan(io.BytesIO(data), max_bytes=len(data))
    assert (verdict.kind, verdict.signature) == (ScanKind.INFECTED, "Eicar-Test-Signature")


async def test_stale_signatures_elsewhere_only_warn(make_context: Factory) -> None:
    ctx = make_context()
    assert isinstance(ctx.clock, OffsetClock)
    ctx.clock.advance(timedelta(days=60))
    version: ClamdVersion = await IngestProcessor(ctx)._scanner()
    assert version.engine == "1.5.5"


# ----------------------------------------------------------------------------------------- one outcome
async def test_a_worker_that_lost_its_lease_writes_no_outcome(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context()
    job = await claim(ctx)
    # Another worker reclaimed the job meanwhile: its lease token is not ours anymore.
    await admin_db.execute(
        "UPDATE app.media_jobs SET lease_token = $1, locked_by = 'media-other' WHERE id = $2",
        uuid.uuid4(),
        job.id,
    )

    await MediaWorker(ctx).process(job)

    row = await job_of(admin_db, upload)
    assert row["status"] == "RUNNING"
    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"
    assert await audit_of(admin_db, upload) == []
    assert await notifications_of(admin_db, upload) == []
    # The worker that holds the lease still needs the upload.
    assert (
        await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id))
        == upload.data
    )


async def test_fail_rejects_a_scanning_version_once(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    processor = IngestProcessor(make_context())

    assert await processor.fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_FAILED"
    )
    assert not await processor.fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
    )

    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_FAILED")
    assert len(await audit_of(admin_db, upload)) == 1
    assert len(await notifications_of(admin_db, upload)) == 1


async def test_a_job_for_a_version_already_decided_is_skipped(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context()
    processor = IngestProcessor(ctx)
    await processor.fail(business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_FAILED")

    assert await processor.handle(await claim(ctx)) is IngestOutcome.SKIPPED

    assert (await job_of(admin_db, upload))["status"] == "DONE"
    assert (await version_of(admin_db, upload))["reason_code"] == "INGEST_FAILED"
    assert len(await audit_of(admin_db, upload)) == 1


async def test_a_job_naming_a_version_of_another_unit_reads_and_writes_nothing(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    test_storage: TestStorage,
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    # A forged job: the STOCK_VIDEO unit, a CLIENT_SERVICES version.
    await admin_db.execute("DELETE FROM app.media_jobs WHERE target_id = $1", upload.version_id)
    ctx = make_context()
    async with ctx.database.session() as session:
        await jobs.enqueue_media_job(
            session,
            kind=MediaJobKind.INGEST,
            business_unit_id=business_units["STOCK_VIDEO"],
            target_id=upload.version_id,
            now=ctx.clock.now(),
        )
        await session.commit()

    assert await IngestProcessor(ctx).handle(await claim(ctx)) is IngestOutcome.SKIPPED

    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"
    assert await audit_of(admin_db, upload) == []
    assert (
        await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id))
        == upload.data
    )


async def test_an_unexpected_error_buries_the_job_and_rejects_the_version(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context()
    worker = MediaWorker(ctx)

    async def broken(target: Any) -> Any:
        raise KeyError("a bug")

    monkeypatch.setattr(worker.ingest, "_process", broken)
    await worker.process(await claim(ctx))

    job = await job_of(admin_db, upload)
    assert (job["status"], job["last_error_code"]) == ("DEAD", "KEY_ERROR")
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_FAILED")


# ----------------------------------------------------------------------------------- stranded versions
async def strand(admin_db: asyncpg.Connection, upload: Upload, job: str) -> None:
    """Leave a SCANNING version that no job will finish: its job died without the rejection that should
    have followed (the worker stopped in between), or its job is gone."""
    if job == "dead":
        await admin_db.execute(
            "UPDATE app.media_jobs SET status = 'DEAD', attempts = max_attempts, "
            "last_error_code = 'CLAMD_UNAVAILABLE' WHERE target_id = $1",
            upload.version_id,
        )
    else:
        await admin_db.execute("DELETE FROM app.media_jobs WHERE target_id = $1", upload.version_id)


@pytest.mark.parametrize("job", ["dead", "missing"])
async def test_a_version_that_no_job_will_finish_is_rejected_by_the_next_reclaim(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, job: str
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    await strand(admin_db, upload, job)
    worker = MediaWorker(make_context())

    await worker.reclaim()

    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_UNAVAILABLE")
    assert await asset_of(admin_db, upload) == ("REJECTED", None)
    [audit] = await audit_of(admin_db, upload)
    assert audit[:6] == ("asset.ingest.rejected", "FAILED", "INGEST_UNAVAILABLE", "SYSTEM", None, upload.unit)
    assert [n[:2] for n in await notifications_of(admin_db, upload)] == [("ASSET_REJECTED", "Upload ditolak")]
    # Once: the next reclaim has nothing left to reject.
    await worker.reclaim()
    assert len(await audit_of(admin_db, upload)) == 1
    assert len(await notifications_of(admin_db, upload)) == 1


async def test_a_rejection_that_failed_when_the_job_died_happens_at_the_next_reclaim(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context(clamd_port=closed_port())
    assert isinstance(ctx.clock, OffsetClock)
    worker = MediaWorker(ctx)
    fail = worker.ingest.fail
    calls = 0

    async def fails_once(**kwargs: Any) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionResetError("the database restarted")
        return await fail(**kwargs)

    monkeypatch.setattr(worker.ingest, "fail", fails_once)
    for _ in range(jobs.MAX_ATTEMPTS):
        await worker.process(await claim(ctx))
        ctx.clock.advance(timedelta(hours=1))
    assert (await job_of(admin_db, upload))["status"] == "DEAD"
    assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"  # stranded

    await worker.reclaim()

    assert calls == 2
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_UNAVAILABLE")
    assert await asset_of(admin_db, upload) == ("REJECTED", None)
    assert len(await audit_of(admin_db, upload)) == 1


async def test_the_sweep_leaves_versions_whose_job_is_queued_or_running(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    uploads = [await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE") for _ in range(2)]
    ctx = make_context()
    running = (await claim(ctx)).target_id

    await MediaWorker(ctx).reclaim()

    for upload in uploads:
        expected = "RUNNING" if upload.version_id == running else "QUEUED"
        assert (await job_of(admin_db, upload))["status"] == expected
        assert (await version_of(admin_db, upload))["scan_status"] == "SCANNING"
        assert await audit_of(admin_db, upload) == []
        assert await notifications_of(admin_db, upload) == []


async def test_the_sweep_spans_every_business_unit(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
) -> None:
    owner, client = await signed_in(harness, seed_user, "owner", ("owner", None))
    everywhere = Uploader(client, owner.id, business_units["STOCK_VIDEO"], test_storage)
    uploads = [
        await everywhere.upload(PHOTO, "Etalase.png", "image/png", "IMAGE", unit=business_units[code])
        for code in ("STOCK_VIDEO", "KOPI_RETAIL")
    ]
    for upload in uploads:
        await strand(admin_db, upload, "dead")

    await MediaWorker(make_context()).reclaim()

    for upload in uploads:
        version = await version_of(admin_db, upload)
        assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_UNAVAILABLE")
        [audit] = await audit_of(admin_db, upload)
        assert audit[5] == upload.unit


# ------------------------------------------------------------------------------------------- leftovers
def leave(test_storage: TestStorage, upload: Upload) -> list[tuple[str, str]]:
    """What attempts whose outcome was never recorded leave behind: an original and a derivative in
    kbt-media (a run that stored a CLEAN result, then lost its lease) and a quarantine copy (a run that found
    malware, then failed to record it)."""
    root = test_storage.s3(test_storage.root)
    left = [(BUCKETS.media, f"{upload.prefix}/{name}") for name in ("original.png", "thumb.jpg")]
    left.append((BUCKETS.quarantine, f"{upload.unit}/{upload.version_id}"))
    for bucket, key in left:
        root.put_object(Bucket=bucket, Key=key, Body=b"left", ContentType="application/octet-stream")
    return left


def remaining(test_storage: TestStorage, objects: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(bucket, key) for bucket, key in objects if read_object(test_storage, bucket, key) is not None]


async def test_a_rejection_of_a_dead_job_removes_what_unrecorded_attempts_left(
    uploader: Uploader, make_context: Factory, test_storage: TestStorage
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    left = await asyncio.to_thread(leave, test_storage, upload)

    assert await IngestProcessor(make_context()).fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
    )

    assert await asyncio.to_thread(remaining, test_storage, left) == []
    # The upload itself is the retention purge's.
    assert (
        await asyncio.to_thread(read_object, test_storage, BUCKETS.incoming, str(upload.intent_id))
        == upload.data
    )


@pytest.mark.parametrize(
    ("data", "options", "status"),
    [
        pytest.param(PHOTO + QUARANTINE_MARKER, {}, "QUARANTINED", id="quarantined"),
        pytest.param(PHOTO, {"store": False, "stored_instead": PHOTO + b"!"}, "REJECTED", id="rejected"),
    ],
)
async def test_an_outcome_other_than_clean_removes_what_earlier_attempts_left(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    data: bytes,
    options: dict[str, Any],
    status: str,
) -> None:
    upload = await uploader.upload(data, "Etalase.png", "image/png", "IMAGE", **options)
    await asyncio.to_thread(leave, test_storage, upload)

    assert await MediaWorker(make_context()).run_once()

    assert (await version_of(admin_db, upload))["scan_status"] == status
    assert await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix) == []
    quarantined = await asyncio.to_thread(
        read_object, test_storage, BUCKETS.quarantine, f"{upload.unit}/{upload.version_id}"
    )
    # A QUARANTINED version keeps its quarantine copy (this run's) for the retention purge.
    assert quarantined == (data if status == "QUARANTINED" else None)


async def test_a_clean_version_keeps_its_files_whatever_comes_late(
    uploader: Uploader, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context()
    assert await MediaWorker(ctx).run_once()
    stored = await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix)
    assert stored == [f"{upload.prefix}/original.png", f"{upload.prefix}/thumb.jpg"]

    # A late rejection (a reclaim, the sweep) changes nothing: the decision is final, and so are its files.
    assert not await IngestProcessor(ctx).fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
    )

    assert (await version_of(admin_db, upload))["scan_status"] == "CLEAN"
    assert await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix) == stored


@pytest.mark.parametrize("lease", ["held", "lost"])
async def test_a_run_whose_version_was_rejected_meanwhile_removes_what_it_stored(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    monkeypatch: pytest.MonkeyPatch,
    lease: str,
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    ctx = make_context()
    processor = IngestProcessor(ctx)
    job = await claim(ctx)
    process = processor._process

    async def rejected_meanwhile(target: Any) -> Any:
        if lease == "lost":  # this worker stalled past its lease, and the job was reclaimed as dead
            await admin_db.execute("UPDATE app.media_jobs SET status = 'DEAD' WHERE id = $1", job.id)
        # The version is rejected before this run stores its files.
        assert await processor.fail(
            business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
        )
        return await process(target)

    monkeypatch.setattr(processor, "_process", rejected_meanwhile)
    if lease == "held":
        assert await processor.handle(job) is IngestOutcome.SKIPPED
    else:
        with pytest.raises(LeaseLost):
            await processor.handle(job)

    assert await asyncio.to_thread(keys_under, test_storage, BUCKETS.media, upload.prefix) == []
    version = await version_of(admin_db, upload)
    assert (version["scan_status"], version["reason_code"]) == ("REJECTED", "INGEST_UNAVAILABLE")
    assert len(await audit_of(admin_db, upload)) == 1


async def test_leftovers_a_storage_outage_keeps_are_logged_and_the_rejection_stands(
    uploader: Uploader,
    make_context: Factory,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload = await uploader.upload(PHOTO, "Etalase.png", "image/png", "IMAGE")
    left = await asyncio.to_thread(leave, test_storage, upload)
    captured = CapturingLogger()
    monkeypatch.setattr(ingest_module, "log", structlog.wrap_logger(captured, processors=[]))
    down = make_context(storage_endpoint_url=f"http://127.0.0.1:{closed_port()}")

    assert await IngestProcessor(down).fail(
        business_unit_id=upload.unit, version_id=upload.version_id, code="INGEST_UNAVAILABLE"
    )

    assert (await version_of(admin_db, upload))["scan_status"] == "REJECTED"
    assert await asyncio.to_thread(remaining, test_storage, left) == left
    [kept] = [call.kwargs for call in captured.calls if call.kwargs["event"] == "media_leftovers_kept"]
    assert (kept["prefix"], kept["bucket"]) == (upload.prefix, BUCKETS.media)


async def test_the_spool_keeps_what_the_sandbox_cannot_reach(make_context: Factory) -> None:
    """The real spool as the worker opens it: shared with the sandbox's group, private copies excluded."""
    spool = make_context().spool
    assert isinstance(spool, SpoolClient)
    assert spool.sandbox_alive()
    workspace = spool.open_workspace()
    try:
        assert {entry.name for entry in (SPOOL_DIR / "jobs" / str(workspace.job_id)).iterdir()} == {
            "in",
            "out",
            "private",
        }
    finally:
        spool.remove(workspace)
    assert not (SPOOL_DIR / "jobs" / str(workspace.job_id)).exists()
