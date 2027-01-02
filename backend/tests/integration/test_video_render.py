"""The drawing of a video in the media worker (docs/phase-7/DESIGN.md sections 5.1, 5.5 and 9): stills with
their findings, then the video, drawn by the real sandbox, scanned, checked again by the worker and stored.
Whatever stops it, the version says so, can go on from there, and nothing half-made is kept.

Needs the test services (``make test-services``). The agent worker's AI steps are answered by the desk."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app import media_worker
from app.domains.media.context import MediaContext
from app.domains.media.errors import LeaseLost, SpoolFull
from app.domains.media.jobs import MediaJobKind, claim_media_job, reclaim_expired_media_leases
from app.domains.media.scanner import ScanKind, ScanVerdict
from app.domains.media.spool import Workspace
from app.domains.media.video_render import VideoRenderProcessor
from app.domains.video.director.base import Call
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.steps import VideoSteps
from app.infrastructure.storage import BUCKETS
from app.media_sandbox.protocol import (
    MAX_STILLS_BYTES,
    RENDER_OUTPUT,
    STILLS_OUTPUT,
    JobEnvelope,
)
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support import sandbox
from tests.support.agents import make_worker
from tests.support.media import Factory, keys_under, read_object, spool_jobs
from tests.support.storage import TestStorage
from tests.support.video_desk import CALL_COST, VideoDesk, open_desk
from tests.support.video_drawing import (
    PALETTE,
    SECRET,
    Forge,
    ScannerStandIn,
    SpoolStandIn,
    StorageStandIn,
    answered,
    circle,
    events_of,
    handed_over,
    jobs_of,
    notices,
    prefix_of,
    reviewed,
    written,
)


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
def media(harness: Harness, make_context: Factory) -> Callable[..., MediaContext]:
    """The media worker's context on the clock of the desk; ``changes`` replace a part of it."""

    def build(**changes: Any) -> MediaContext:
        return dataclasses.replace(make_context(), **({"clock": harness.clock} | changes))

    return build


# ---------------------------------------------------------------- helpers
def label(colour: str) -> dict[str, Any]:
    """Letters in ``colour`` on a cream background."""
    scene = circle("leaf")
    words = {"type": "text", "text": "Kopi", "x": 540, "y": 300, "size": 90, "font": "sans", "fill": colour}
    scene["layers"].append({"shapes": [words]})
    return scene


async def assert_failed(
    desk: VideoDesk,
    project: uuid.UUID,
    version: uuid.UUID,
    *,
    stage: str,
    code: str,
    detail: str | None = None,
) -> None:
    row = await desk.version(version)
    assert (row["status"], row["resume_status"], row["failure_code"]) == ("FAILED", stage, code)
    assert row["storage_key"] is None
    [event] = await events_of(desk, project, "stock.video.failed")
    metadata = event["safe_metadata"]
    assert (event["reason_code"], metadata["stage"], metadata.get("detail")) == (code, stage, detail)
    assert await notices(desk) == [("VIDEO_FAILED", f"/stock/videos/{project}")]
    assert (await desk.show(project)).status == "REVIEW"
    assert spool_jobs() == set()


# ---------------------------------------------------------------- stills
async def test_stills_reach_the_review_with_their_findings(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    project, version = await written(desk, circle("leaf"), label("cream"))
    worker = MediaWorker(media())

    assert await worker.run_once()

    sheet = await desk.admin.fetchrow("SELECT * FROM app.video_stills WHERE version_id = $1", version)
    assert sheet is not None
    assert sheet["round"] == 1
    assert sheet["image"][:3] == b"\xff\xd8\xff"
    [finding] = sheet["findings"]
    assert (finding["scene"], finding["code"]) == (2, "TEXT_LOW_CONTRAST")
    assert (finding["where"], bool(finding["detail"])) == ("layers[1].shapes[0]", True)
    assert (await desk.version(version))["status"] == "REVIEWING"
    [step] = await desk.step_rows(version, Call.REVIEW)
    assert (step["status"], step["round"], step["position"]) == ("PENDING", 1, None)
    assert await jobs_of(desk, version) == [("DRAW_STILLS", "DONE", None)]

    desk.director.will(Call.SCENE, json.dumps(label("ink")))  # the only scene that is written again
    await desk.work()
    [look] = desk.director.asked(Call.REVIEW)
    assert look.image == sheet["image"]
    assert await desk.media_jobs(version) == ["DRAW_STILLS"]

    assert await worker.run_once()

    sheet = await desk.admin.fetchrow("SELECT * FROM app.video_stills WHERE version_id = $1", version)
    assert sheet is not None
    assert (sheet["round"], sheet["findings"]) == (2, [])
    assert (await desk.version(version))["status"] == "DRAWING"
    assert await desk.media_jobs(version) == ["DRAW_VIDEO"]
    assert len(await desk.step_rows(version, Call.REVIEW)) == 1
    assert (await desk.show(project)).versions[0].notes == ()
    assert spool_jobs() == set()


async def test_a_version_without_a_new_scene_is_drawn_without_a_review(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    project, version = await reviewed(desk)
    await desk.draw_video(version)
    changed = await desk.revise(project, version, "Pindahkan adegan 1 setelah adegan 2")
    await desk.work()
    assert (await desk.version(changed.version_id))["review_positions"] == []

    assert await MediaWorker(media()).run_once()

    assert (await desk.version(changed.version_id))["status"] == "DRAWING"
    assert await desk.step_rows(changed.version_id, Call.REVIEW) == []


async def test_a_simulated_video_says_so_in_its_pictures(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    documents: list[dict[str, Any]] = []

    async def look(workspace: Workspace, envelope: JobEnvelope) -> None:
        [handle] = workspace.files
        handle.seek(0)
        documents.append(json.loads(handle.read()))

    ctx = media()
    worker = MediaWorker(dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, before=look)))  # type: ignore[arg-type]
    await written(desk)
    assert await worker.run_once()
    simulated = await desk.create("Kopi siap diminum.", format="square", seconds=5)
    steps = VideoSteps(make_worker(desk.harness, director=ScriptedDirector()).ctx)
    while await steps.run_once():
        pass
    assert (await desk.version(simulated.version_id))["status"] == "STILLS"
    assert await worker.run_once()

    assert [document["simulated"] for document in documents] == [False, True]
    assert all(SECRET not in json.dumps(document) for document in documents)


# ---------------------------------------------------------------- the video
async def test_a_reviewed_version_becomes_a_ready_video(
    desk: VideoDesk,
    media: Callable[..., MediaContext],
    test_storage: TestStorage,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    project, version = await reviewed(desk)

    assert await MediaWorker(media()).run_once()

    row = await desk.version(version)
    assert (row["status"], row["failure_code"]) == ("READY", None)
    assert row["storage_key"] == f"{prefix_of(desk, project, version)}video.mp4"
    data = read_object(test_storage, BUCKETS.media, row["storage_key"])
    assert data is not None
    assert (row["size_bytes"], row["sha256"]) == (len(data), hashlib.sha256(data).hexdigest())
    assert (float(row["duration_seconds"]), row["renderer"]) == (5.0, "scene-1")
    assert "ffmpeg" in row["tool_versions"]
    report = row["qa_report"]
    assert (report["failures"], report["expected_duration_ms"], report["format"]["width"]) == ([], 5000, 1080)
    assert row["finished_at"] is not None
    assert await jobs_of(desk, version) == [("DRAW_STILLS", "DONE", None), ("DRAW_VIDEO", "DONE", None)]
    assert await notices(desk) == [("VIDEO_READY", f"/stock/videos/{project}")]
    [event] = await events_of(desk, project, "stock.video.completed")
    metadata = event["safe_metadata"]
    assert (event["outcome"], metadata["version_id"], metadata["sha256"]) == (
        "SUCCESS",
        str(version),
        row["sha256"],
    )
    assert (Decimal(metadata["cost_usd"]), metadata["seconds"]) == (
        4 * CALL_COST,
        "5.000",
    )  # a plan, two scenes, a look
    assert "Pak Broto" not in json.dumps(metadata) + caplog.text
    shown = await desk.show(project)
    assert (shown.status, shown.versions[0].size_bytes) == ("REVIEW", len(data))
    assert spool_jobs() == set()


async def test_a_dark_and_still_video_is_a_video_all_the_same(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    """The person decides whether it is too dark or too calm; what was measured is kept."""
    night = {"type": "rect", "w": 1080, "h": 1080, "fill": "ink"}
    scene = {"background": "ink", "transition": {"kind": "cut"}, "layers": [{"shapes": [night]}]}
    _, version = await reviewed(desk, scene, palette={**PALETTE, "ink": "#000000"})

    assert await MediaWorker(media()).run_once()

    row = await desk.version(version)
    assert row["status"] == "READY"
    analysis = row["qa_report"]["analysis"]
    assert (analysis["black_ms"] > 4900, analysis["frozen_ms"]) == (True, 5000)


# ---------------------------------------------------------------- cancelled meanwhile
@pytest.mark.parametrize("stage", ["STILLS", "DRAWING"])
async def test_a_version_cancelled_before_its_turn_is_not_drawn(
    desk: VideoDesk, media: Callable[..., MediaContext], stage: str
) -> None:
    _, version = await (written(desk) if stage == "STILLS" else reviewed(desk))
    await desk.cancel(version)

    async def never(workspace: Workspace, envelope: JobEnvelope) -> None:
        raise AssertionError("the sandbox was asked")

    ctx = media()
    assert await MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, before=never))  # type: ignore[arg-type]
    ).run_once()

    assert (await desk.version(version))["status"] == "CANCELLED"
    assert (await jobs_of(desk, version))[-1][1:] == ("DONE", None)


async def test_a_drawing_stops_when_its_version_is_cancelled(
    desk: VideoDesk, media: Callable[..., MediaContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A video takes minutes and other uploads wait for it."""
    monkeypatch.setattr("app.domains.media.video_render.WATCH_SECONDS", 0.05)
    _, version = await reviewed(desk)
    stopped = False

    async def drawing(workspace: Workspace, envelope: JobEnvelope) -> None:
        nonlocal stopped
        await desk.cancel(version)
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped = True
            raise

    ctx = media()
    worker = MediaWorker(dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, before=drawing)))  # type: ignore[arg-type]
    async with asyncio.timeout(20):
        assert await worker.run_once()

    assert stopped
    assert (await desk.version(version))["status"] == "CANCELLED"
    assert (await jobs_of(desk, version))[-1] == ("DRAW_VIDEO", "DONE", None)
    assert spool_jobs() == set()  # which is what makes the sandbox drop the job


async def test_a_cancelled_version_drops_what_was_drawn(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await reviewed(desk)
    ctx = media()
    storage = StorageStandIn(ctx.storage, stored=lambda: desk.cancel(version))

    assert await MediaWorker(dataclasses.replace(ctx, storage=storage)).run_once()  # type: ignore[arg-type]

    row = await desk.version(version)
    assert (row["status"], row["storage_key"]) == ("CANCELLED", None)
    assert keys_under(test_storage, BUCKETS.media, prefix_of(desk, project, version)) == []
    assert (await jobs_of(desk, version))[-1] == ("DRAW_VIDEO", "DONE", None)
    assert await events_of(desk, project, "stock.video.completed") == []
    assert await notices(desk) == []


# ---------------------------------------------------------------- what stops it
async def test_a_dead_drawing_job_fails_the_version_and_retry_draws_again(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage
) -> None:
    project, version = await reviewed(desk)
    paid = len(await desk.ledger(version))
    ctx = media()
    full = MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, refuses=SpoolFull("SPOOL_FULL")))
    )  # type: ignore[arg-type]

    for _ in range(3):
        assert (await desk.version(version))["status"] == "DRAWING"
        assert await full.run_once()
        desk.harness.clock.advance(timedelta(minutes=30))

    assert (await jobs_of(desk, version))[-1] == ("DRAW_VIDEO", "DEAD", "SPOOL_FULL")
    await assert_failed(desk, project, version, stage="DRAWING", code="DRAWING_UNAVAILABLE")

    await desk.retry(version)
    assert await MediaWorker(media()).run_once()

    row = await desk.version(version)
    assert (row["status"], row["failure_code"]) == ("READY", None)
    assert keys_under(test_storage, BUCKETS.media, prefix_of(desk, project, version)) == [row["storage_key"]]
    assert len(await desk.ledger(version)) == paid  # no AI step was asked again


async def test_a_bug_fails_the_version_at_once(desk: VideoDesk, media: Callable[..., MediaContext]) -> None:
    project, version = await written(desk)
    ctx = media()
    broken = SpoolStandIn(ctx.spool, refuses=ValueError("a bug"))

    assert await MediaWorker(dataclasses.replace(ctx, spool=broken)).run_once()  # type: ignore[arg-type]

    assert await jobs_of(desk, version) == [("DRAW_STILLS", "DEAD", "VALUE_ERROR")]
    await assert_failed(desk, project, version, stage="STILLS", code="WORKER_ERROR")


@pytest.mark.parametrize("stage", ["STILLS", "DRAWING"])
async def test_a_stranded_version_is_picked_up(
    desk: VideoDesk, media: Callable[..., MediaContext], stage: str
) -> None:
    """Its job died and the failure that should have followed did not happen (the worker stopped)."""
    project, version = await (written(desk) if stage == "STILLS" else reviewed(desk))
    _, waiting = await written(desk)
    await desk.admin.execute(
        "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = 'SPOOL_FULL' WHERE target_id = $1",
        version,
    )
    ctx = media()

    await MediaWorker(ctx).reclaim()

    await assert_failed(desk, project, version, stage=stage, code="DRAWING_UNAVAILABLE")
    assert (await desk.version(waiting))["status"] == "STILLS"  # its job will do it
    assert await VideoRenderProcessor(ctx).stranded() == []


@pytest.mark.parametrize("stage", ["STILLS", "DRAWING"])
async def test_an_infected_result_is_never_stored(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage, stage: str
) -> None:
    project, version = await (written(desk) if stage == "STILLS" else reviewed(desk))
    before = await desk.admin.fetchval("SELECT count(*) FROM app.video_stills")
    ctx = media()
    scanner = ScannerStandIn(ctx.clamd, ScanVerdict(ScanKind.INFECTED, signature="Test.Signature"))

    assert await MediaWorker(dataclasses.replace(ctx, clamd=scanner)).run_once()  # type: ignore[arg-type]

    await assert_failed(
        desk, project, version, stage=stage, code="DRAWING_FAILED", detail="DRAWING_OUTPUT_INFECTED"
    )
    assert keys_under(test_storage, BUCKETS.media, prefix_of(desk, project, version)) == []
    assert await desk.admin.fetchval("SELECT count(*) FROM app.video_stills") == before


# ---------------------------------------------------------------- a sandbox that cannot be trusted
SHEET = {"renderer": "scene-1", "frames": 6, "seconds": 5.0}
DRAWN = {"frame_ms": 10, "findings": []}
FORGED_STILLS = {
    "over one megabyte": handed_over(STILLS_OUTPUT, b"\xff\xd8\xff\xe0" + bytes(MAX_STILLS_BYTES)),
    "no picture": handed_over(STILLS_OUTPUT, b"%PDF-1.7 a document"),
    "a web page": handed_over(STILLS_OUTPUT, b"\xff\xd8\xff\xe0<html><script>alert(1)</script>"),
    "no report": answered("scene_stills", report={}),
    "a scene too few": answered("scene_stills", report={**SHEET, "scenes": [{"index": 0, **DRAWN}]}),
    "a scene twice": answered("scene_stills", report={**SHEET, "scenes": [{"index": 0, **DRAWN}] * 2}),
}
FORGED_VIDEOS = {
    "no video": handed_over(RENDER_OUTPUT, b"<html>not a video</html>"),
    "frames that are missing": answered(
        "scene_video", report={"renderer": "scene-1", "frames": 149, "seconds": 5.0}
    ),
    "no report": answered("scene_video", report={}),
    "a check that says nothing": answered("qa", report={}),
}


async def drawn_by(ctx: MediaContext, forge: Forge) -> None:
    assert await MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, forge=forge))  # type: ignore[arg-type]
    ).run_once()


@pytest.mark.parametrize("name", FORGED_STILLS)
async def test_stills_over_one_megabyte_are_refused(
    desk: VideoDesk, media: Callable[..., MediaContext], name: str
) -> None:
    """The spool holds the sandbox to the size already; the worker does not take anything on trust."""
    project, version = await written(desk)

    await drawn_by(media(), FORGED_STILLS[name])

    await assert_failed(
        desk, project, version, stage="STILLS", code="DRAWING_FAILED", detail="SANDBOX_RESULT_INVALID"
    )
    assert await desk.admin.fetchval("SELECT count(*) FROM app.video_stills") == 0


@pytest.mark.parametrize("name", FORGED_VIDEOS)
async def test_a_video_that_is_not_what_was_asked_for_is_refused(
    desk: VideoDesk, media: Callable[..., MediaContext], test_storage: TestStorage, name: str
) -> None:
    project, version = await reviewed(desk)

    await drawn_by(media(), FORGED_VIDEOS[name])

    await assert_failed(
        desk, project, version, stage="DRAWING", code="DRAWING_FAILED", detail="SANDBOX_RESULT_INVALID"
    )
    assert keys_under(test_storage, BUCKETS.media, prefix_of(desk, project, version)) == []


@pytest.mark.parametrize(
    ("code", "failure"),
    [
        ("SCENE_TIMEOUT", "DRAWING_TOO_HEAVY"),
        ("SCENE_TOO_COMPLEX", "DRAWING_TOO_HEAVY"),
        ("SCENE_FAILED", "DRAWING_FAILED"),
    ],
)
async def test_a_drawing_that_ends_early_says_why(
    desk: VideoDesk, media: Callable[..., MediaContext], code: str, failure: str
) -> None:
    project, version = await written(desk)

    await drawn_by(media(), answered("scene_stills", ok=False, code=code, report={}, outputs=()))

    await assert_failed(desk, project, version, stage="STILLS", code=failure, detail=code)


async def test_a_video_that_fails_its_checks_keeps_the_report(
    desk: VideoDesk, media: Callable[..., MediaContext]
) -> None:
    """The file handed to the checks is another one: two seconds, with sound."""
    project, version = await reviewed(desk)
    clip = (sandbox.FIXTURES / "clip_a.mp4").read_bytes()

    await drawn_by(media(), handed_over(RENDER_OUTPUT, clip))

    row = await desk.version(version)
    failures = row["qa_report"]["failures"]
    assert "QA_AUDIO_INVALID" in failures
    await assert_failed(desk, project, version, stage="DRAWING", code="DRAWING_FAILED", detail=failures[0])


# ---------------------------------------------------------------- the lease
async def test_the_lease_is_renewed_during_a_long_drawing(
    desk: VideoDesk, media: Callable[..., MediaContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_worker, "LEASE_RENEW_SECONDS", 0.05)
    _, version = await written(desk)
    ctx = media()
    clock, lease = desk.harness.clock, timedelta(seconds=ctx.settings.media_job_lease_seconds)

    async def slow(workspace: Workspace, envelope: JobEnvelope) -> None:
        for _ in range(3):
            clock.advance(lease * 0.7)
            async with asyncio.timeout(10):
                while await until() < clock.now() + lease * 0.9:  # noqa: ASYNC110 - another task renews it
                    await asyncio.sleep(0.02)
            async with ctx.database.session() as session:
                assert await reclaim_expired_media_leases(session, now=clock.now()) == []

    async def until() -> Any:
        return await desk.admin.fetchval(
            "SELECT locked_until FROM app.media_jobs WHERE target_id = $1", version
        )

    assert await MediaWorker(
        dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, before=slow))  # type: ignore[arg-type]
    ).run_once()

    assert (await desk.version(version))["status"] == "REVIEWING"


@pytest.mark.parametrize("stage", ["STILLS", "DRAWING"])
async def test_a_claim_that_lost_its_lease_writes_nothing(
    desk: VideoDesk, media: Callable[..., MediaContext], stage: str
) -> None:
    project, version = await (written(desk) if stage == "STILLS" else reviewed(desk))
    before = dict(await desk.version(version))
    ctx = media()
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.DRAW_STILLS, MediaJobKind.DRAW_VIDEO),
        )
        await session.commit()
    assert job is not None
    assert job.target_id == version
    await desk.admin.execute(
        "UPDATE app.media_jobs SET lease_token = gen_random_uuid() WHERE id = $1", job.id
    )
    processor = VideoRenderProcessor(ctx)

    with pytest.raises(LeaseLost):
        await (processor.stills(job) if stage == "STILLS" else processor.video(job))

    assert dict(await desk.version(version)) == before
    assert await events_of(desk, project, "stock.video.completed") == []
