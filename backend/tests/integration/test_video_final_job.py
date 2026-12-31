"""A final video on its way into the library (docs/phase-7/DESIGN.md sections 5.6 and 5.7): the media worker
fetches it, puts the chosen music under it in the real sandbox, scans and checks it, and files it as an asset
whose rights nobody has confirmed. Whatever stops it, the version stays as it was and can be asked again.

Needs the test services (``make test-services``)."""

from __future__ import annotations

import dataclasses
import hashlib
import uuid
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.media.context import MediaContext
from app.domains.media.errors import LeaseLost, SpoolFull
from app.domains.media.jobs import MediaJobKind, claim_media_job
from app.domains.media.scanner import ScanKind, ScanVerdict
from app.domains.media.spool import Workspace
from app.domains.media.video_final import FinalTarget, VideoFinalProcessor
from app.domains.video.status import FINAL_FAILURE_TEXT, FinalFailure, FinalStatus
from app.infrastructure.storage import BUCKETS
from app.media_sandbox.protocol import RENDER_OUTPUT, JobEnvelope
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support import sandbox
from tests.support.creative import StoredAsset, insert_asset
from tests.support.media import Factory, keys_under, read_object, spool_jobs
from tests.support.storage import TestStorage
from tests.support.video_desk import VideoDesk, open_desk
from tests.support.video_drawing import (
    Forge,
    ScannerStandIn,
    SpoolStandIn,
    StorageStandIn,
    answered,
    events_of,
    handed_over,
    jobs_of,
    reviewed,
)

SEEN = {"watched": True, "nobody_elses": True, "knows_ai": True}


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
def media(harness: Harness, make_context: Factory) -> Callable[..., MediaContext]:
    def build(**changes: Any) -> MediaContext:
        return dataclasses.replace(make_context(), **({"clock": harness.clock} | changes))

    return build


# ---------------------------------------------------------------- helpers
async def drawn(desk: VideoDesk, media: Callable[..., MediaContext]) -> tuple[uuid.UUID, uuid.UUID]:
    """A finished video of five seconds whose file is in storage: ``(project, version)``."""
    project, version = await reviewed(desk)
    assert await MediaWorker(media()).run_once()
    assert (await desk.version(version))["status"] == "READY"
    return project, version


async def music(desk: VideoDesk, storage: TestStorage, *, seconds: float = 3) -> StoredAsset:
    """A tone in the library, as ingest leaves it."""
    asset = await insert_asset(
        desk.admin, desk.unit, desk.person.user_id, kind="AUDIO", rights="CONFIRMED", title="Lagu kedai"
    )
    data = sandbox.tone(seconds)
    key = f"{desk.unit}/{asset.id}/{asset.version_id}/original.wav"
    storage.s3(storage.root).put_object(Bucket=BUCKETS.media, Key=key, Body=data)
    await desk.admin.execute(
        "UPDATE app.asset_versions SET storage_key = $2, sha256 = $3, size_bytes = $4, extension = 'wav', "
        "mime_type = 'audio/wav', duration_seconds = $5 WHERE id = $1",
        asset.version_id,
        key,
        hashlib.sha256(data).hexdigest(),
        len(data),
        Decimal(str(seconds)),
    )
    return asset


async def asked(desk: VideoDesk, version: uuid.UUID, music_asset_id: uuid.UUID | None = None) -> uuid.UUID:
    await desk.finalize(version, **SEEN, music_asset_id=music_asset_id)
    final: uuid.UUID = await desk.admin.fetchval(
        "SELECT id FROM app.video_finals WHERE version_id = $1 AND status = 'WORKING'", version
    )
    return final


async def revoke(desk: VideoDesk, asset: StoredAsset) -> None:
    await desk.admin.execute("UPDATE app.assets SET rights_status = 'REVOKED' WHERE id = $1", asset.id)


async def generated(desk: VideoDesk) -> list[asyncpg.Record]:
    return list(
        await desk.admin.fetch(
            "SELECT v.*, a.title, a.kind, a.status AS asset_status, a.source, a.rights_status, "
            "a.license_note, a.created_by, a.current_version_id FROM app.asset_versions v "
            "JOIN app.assets a ON a.id = v.asset_id WHERE v.provenance = 'GENERATED' ORDER BY v.created_at"
        )
    )


async def left_over(desk: VideoDesk, storage: TestStorage, project: uuid.UUID) -> list[str]:
    """What the final of a project has in the library's storage."""
    [final] = (await desk.show(project)).finals
    target = FinalTarget(desk.unit, project, final.version_id, final.id, FinalStatus(final.status))
    return keys_under(storage, BUCKETS.media, f"{target.prefix}/")


async def assert_not_made(
    desk: VideoDesk, project: uuid.UUID, version: uuid.UUID, code: str, detail: str | None = None
) -> None:
    [final] = (await desk.show(project)).finals
    assert (final.status, final.failure_code, final.asset_id) == ("FAILED", code, None)
    assert final.failure_text == FINAL_FAILURE_TEXT[FinalFailure(code)]
    assert await generated(desk) == []
    detail_view = await desk.show(project)
    assert detail_view.status == "REVIEW"
    assert detail_view.versions[0].can_finalize
    [event] = await events_of(desk, project, "stock.video.finalize_failed")
    assert (event["reason_code"], event["safe_metadata"].get("detail")) == (code, detail)
    told = await desk.admin.fetchrow(
        "SELECT kind, title, body FROM app.notifications ORDER BY created_at DESC, id LIMIT 1"
    )
    assert told is not None
    assert (told["kind"], told["title"]) == ("VIDEO_FAILED", "Video final belum jadi (versi 1)")
    assert spool_jobs() == set()


# ---------------------------------------------------------------- the file in the library
async def test_a_silent_final_is_the_same_file_in_the_library(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    before = await desk.version(version)
    final = await asked(desk, version)

    assert await MediaWorker(media()).run_once()

    [file] = await generated(desk)
    assert (file["title"], file["kind"], file["asset_status"], file["source"], file["rights_status"]) == (
        "Kopi pagi",
        "VIDEO",
        "READY",
        "AI_GENERATED",
        "UNCONFIRMED",
    )
    assert (file["video_final_id"], file["created_by"], file["current_version_id"]) == (
        final,
        desk.person.user_id,
        file["id"],
    )
    assert (file["sha256"], file["size_bytes"]) == (before["sha256"], before["size_bytes"])
    assert (file["scan_status"], file["has_audio"], file["duration_seconds"]) == ("CLEAN", False, Decimal(5))
    assert (file["display_width"], file["display_height"]) == (1080, 1080)
    assert "versi 1" in file["license_note"]
    data = read_object(test_storage, BUCKETS.media, file["storage_key"])
    assert data is not None
    assert hashlib.sha256(data).hexdigest() == file["sha256"]
    assert await left_over(desk, test_storage, project) == sorted(
        [file["storage_key"], file["thumbnail_key"], file["preview_key"]]
    )

    detail = await desk.show(project)
    assert (detail.status, detail.can_reopen, detail.versions[0].can_finalize) == ("FINAL", True, False)
    [view] = detail.finals
    assert (view.status, view.asset_id, view.rights_status) == ("DONE", file["asset_id"], "UNCONFIRMED")
    after = await desk.version(version)
    assert (after["storage_key"], after["status"]) == (before["storage_key"], "READY")
    [event] = await events_of(desk, project, "stock.video.finalized")
    assert (event["actor_user_id"], event["safe_metadata"]["asset_id"]) == (None, str(file["asset_id"]))
    told = await desk.admin.fetchval("SELECT title FROM app.notifications ORDER BY created_at DESC LIMIT 1")
    assert told == "Video final siap diunduh (versi 1)"
    assert spool_jobs() == set()


async def test_a_final_with_music_has_sound_and_says_which(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    """The music is shorter than the video: it plays again from its start."""
    project, version = await drawn(desk, media)
    song = await music(desk, test_storage, seconds=3)
    await asked(desk, version, song.id)

    assert await MediaWorker(media()).run_once()

    [file] = await generated(desk)
    assert (file["has_audio"], round(file["duration_seconds"], 1)) == (True, Decimal("5.0"))
    assert file["sha256"] != (await desk.version(version))["sha256"]
    assert file["ffmpeg_version"]
    data = read_object(test_storage, BUCKETS.media, file["storage_key"])
    assert data is not None
    assert (hashlib.sha256(data).hexdigest(), len(data)) == (file["sha256"], file["size_bytes"])
    [used] = await desk.admin.fetch(
        "SELECT * FROM app.version_inputs WHERE output_version_id = $1", file["id"]
    )
    assert (used["input_version_id"], used["input_asset_id"], used["input_kind"]) == (
        song.version_id,
        song.id,
        "AUDIO",
    )
    [view] = (await desk.show(project)).finals
    assert (view.music_asset_id, view.music_title) == (song.id, "Lagu kedai")
    assert spool_jobs() == set()


async def test_an_opened_video_can_become_final_again_beside_the_first(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    await asked(desk, version)
    assert await MediaWorker(media()).run_once()
    [first] = await generated(desk)

    await desk.reopen(project)
    song = await music(desk, test_storage)
    await asked(desk, version, song.id)
    assert await MediaWorker(media()).run_once()

    one, two = await generated(desk)
    assert dict(one) == dict(first)
    assert one["asset_id"] != two["asset_id"]
    assert [final.asset_id for final in (await desk.show(project)).finals] == [
        two["asset_id"],
        one["asset_id"],
    ]


# ---------------------------------------------------------------- the right to use the music
async def test_music_without_its_right_makes_no_final(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    song = await music(desk, test_storage)
    await asked(desk, version, song.id)
    await revoke(desk, song)

    async def never(workspace: Workspace, envelope: JobEnvelope) -> None:
        raise AssertionError("the sandbox was asked")

    ctx = media()
    assert await MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, before=never))  # type: ignore[arg-type]
    ).run_once()

    await assert_not_made(desk, project, version, "MUSIC_RIGHTS_MISSING", "MUSIC_RIGHTS_MISSING")


async def test_music_whose_right_goes_while_it_is_mixed_makes_no_final(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    song = await music(desk, test_storage)
    await asked(desk, version, song.id)
    ctx = media()
    storage = StorageStandIn(ctx.storage, stored=lambda: revoke(desk, song))

    assert await MediaWorker(dataclasses.replace(ctx, storage=storage)).run_once()  # type: ignore[arg-type]

    await assert_not_made(desk, project, version, "MUSIC_RIGHTS_MISSING", "MUSIC_RIGHTS_MISSING")
    assert await left_over(desk, test_storage, project) == []


# ---------------------------------------------------------------- what stops it
@pytest.mark.parametrize(
    ("lost", "change", "code", "detail"),
    [
        ("video", "gone", "VIDEO_FILE_LOST", "INPUT_NOT_FOUND"),
        ("video", "other", "VIDEO_FILE_LOST", "INPUT_INTEGRITY_FAILED"),
        ("music", "gone", "MUSIC_UNAVAILABLE", "INPUT_NOT_FOUND"),
        ("music", "other", "MUSIC_UNAVAILABLE", "INPUT_INTEGRITY_FAILED"),
    ],
)
async def test_a_file_that_is_not_what_it_was_makes_no_final(
    desk: VideoDesk,
    media: Callable[..., MediaContext],
    test_storage: TestStorage,
    lost: str,
    change: str,
    code: str,
    detail: str,
) -> None:
    project, version = await drawn(desk, media)
    song = await music(desk, test_storage)
    await asked(desk, version, song.id)
    key = (
        (await desk.version(version))["storage_key"]
        if lost == "video"
        else f"{desk.unit}/{song.id}/{song.version_id}/original.wav"
    )
    client = test_storage.s3(test_storage.root)
    if change == "gone":
        client.delete_object(Bucket=BUCKETS.media, Key=key)
    else:
        data = bytearray(read_object(test_storage, BUCKETS.media, key) or b"")
        data[-1] ^= 1
        client.put_object(Bucket=BUCKETS.media, Key=key, Body=bytes(data))

    assert await MediaWorker(media()).run_once()

    await assert_not_made(desk, project, version, code, detail)


async def test_an_infected_final_is_never_stored(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    await asked(desk, version)
    ctx = media()
    scanner = ScannerStandIn(ctx.clamd, ScanVerdict(ScanKind.INFECTED, signature="Test.Signature"))

    assert await MediaWorker(dataclasses.replace(ctx, clamd=scanner)).run_once()  # type: ignore[arg-type]

    await assert_not_made(desk, project, version, "FINAL_FAILED", "RENDER_OUTPUT_INFECTED")
    assert await left_over(desk, test_storage, project) == []


FORGED = {
    "the mixing failed": (
        answered("soundtrack", ok=False, code="SOUNDTRACK_FAILED", report={}, outputs=()),
        "SOUNDTRACK_FAILED",
    ),
    "a web page": (handed_over(RENDER_OUTPUT, b"<html>not a video</html>"), "SANDBOX_RESULT_INVALID"),
    "another video": (
        handed_over(RENDER_OUTPUT, (sandbox.FIXTURES / "clip_a.mp4").read_bytes()),
        "QA_RESOLUTION_MISMATCH",
    ),
    "a check that says nothing": (answered("qa", report={}), "SANDBOX_RESULT_INVALID"),
}


@pytest.mark.parametrize("name", FORGED)
async def test_a_sandbox_that_answers_something_else_makes_no_final(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage, name: str
) -> None:
    project, version = await drawn(desk, media)
    song = await music(desk, test_storage)
    await asked(desk, version, song.id)
    forge: Forge
    forge, detail = FORGED[name]
    ctx = media()

    assert await MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, forge=forge))  # type: ignore[arg-type]
    ).run_once()

    await assert_not_made(desk, project, version, "FINAL_FAILED", detail)
    assert await left_over(desk, test_storage, project) == []


async def test_a_dead_job_fails_the_final_and_it_can_be_asked_again(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    project, version = await drawn(desk, media)
    final = await asked(desk, version)
    ctx = media()
    full = SpoolStandIn(ctx.spool, refuses=SpoolFull("SPOOL_FULL"))
    for _ in range(3):
        assert (await desk.show(project)).status == "FINALIZING"
        assert await MediaWorker(dataclasses.replace(ctx, spool=full)).run_once()  # type: ignore[arg-type]
        desk.harness.clock.advance(timedelta(minutes=30))
    assert await jobs_of(desk, final) == [("FINALIZE_VIDEO", "DEAD", "SPOOL_FULL")]
    await assert_not_made(desk, project, version, "FINAL_UNAVAILABLE")

    await asked(desk, version)
    assert await MediaWorker(media()).run_once()

    assert [one.status for one in (await desk.show(project)).finals] == ["DONE", "FAILED"]


async def test_a_bug_fails_the_final_at_once(desk: VideoDesk, media: Callable[..., MediaContext]) -> None:
    project, version = await drawn(desk, media)
    final = await asked(desk, version)
    ctx = media()
    broken = SpoolStandIn(ctx.spool, refuses=ValueError("a bug"))

    assert await MediaWorker(dataclasses.replace(ctx, spool=broken)).run_once()  # type: ignore[arg-type]

    assert await jobs_of(desk, final) == [("FINALIZE_VIDEO", "DEAD", "VALUE_ERROR")]
    await assert_not_made(desk, project, version, "WORKER_ERROR")


async def test_a_stranded_final_is_picked_up(desk: VideoDesk, media: Callable[..., MediaContext]) -> None:
    """Its job died and the worker stopped before it could say so."""
    project, version = await drawn(desk, media)
    final = await asked(desk, version)
    ctx = media()
    assert await VideoFinalProcessor(ctx).stranded() == []  # its job will do it
    await desk.admin.execute(
        "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = 'SPOOL_FULL' WHERE target_id = $1",
        final,
    )

    await MediaWorker(ctx).reclaim()

    await assert_not_made(desk, project, version, "FINAL_UNAVAILABLE")
    assert await VideoFinalProcessor(ctx).stranded() == []


async def test_a_claim_that_lost_its_lease_files_nothing(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    project, version = await drawn(desk, media)
    await asked(desk, version)
    ctx = media()
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.FINALIZE_VIDEO,),
        )
        await session.commit()
    assert job is not None
    await desk.admin.execute(
        "UPDATE app.media_jobs SET lease_token = gen_random_uuid() WHERE id = $1", job.id
    )

    with pytest.raises(LeaseLost):
        await VideoFinalProcessor(ctx).handle(job)

    assert await generated(desk) == []
    assert (await desk.show(project)).status == "FINALIZING"


# ---------------------------------------------------------------- a removed file drawn again
async def remove_file(desk: VideoDesk, storage: TestStorage, version: uuid.UUID) -> str:
    key: str = (await desk.version(version))["storage_key"]
    storage.s3(storage.root).delete_object(Bucket=BUCKETS.media, Key=key)
    await desk.admin.execute(
        "UPDATE app.video_versions SET storage_key = NULL, files_removed_at = now() WHERE id = $1", version
    )
    return key


async def test_a_removed_file_is_drawn_again_without_the_ai(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    spent = len(await desk.ledger(version))
    key = await remove_file(desk, test_storage, version)

    await desk.redraw(version)
    assert await MediaWorker(media()).run_once()

    row = await desk.version(version)
    assert (row["status"], row["storage_key"], row["files_removed_at"]) == ("READY", key, None)
    data = read_object(test_storage, BUCKETS.media, key)
    assert data is not None
    assert hashlib.sha256(data).hexdigest() == row["sha256"]
    assert len(await desk.ledger(version)) == spent
    assert (await desk.show(project)).versions[0].can_finalize


async def test_a_stopped_redraw_keeps_no_file(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await drawn(desk, media)
    key = await remove_file(desk, test_storage, version)
    await desk.redraw(version)
    ctx = media()
    storage = StorageStandIn(ctx.storage, stored=lambda: desk.cancel(version))

    assert await MediaWorker(dataclasses.replace(ctx, storage=storage)).run_once()  # type: ignore[arg-type]

    row = await desk.version(version)
    assert (row["status"], row["storage_key"]) == ("READY", None)
    assert read_object(test_storage, BUCKETS.media, key) is None
    assert (await desk.show(project)).versions[0].can_redraw
