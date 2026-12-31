"""How long the files of automatic videos are kept (docs/phase-7/DESIGN.md section 14), with the media role's
grants, the guards of the database and the real object storage. Time passes through the worker's clock."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import asyncpg
import pytest
from app.core.clock import OffsetClock
from app.domains.media.purge import PurgeReport, PurgeService
from app.domains.video.status import VersionStatus
from app.infrastructure.storage import BUCKETS

from tests.conftest import Harness, SeedUser
from tests.support.media import Factory, closed_port, read_object
from tests.support.storage import TestStorage
from tests.support.video_desk import VideoDesk, open_desk

SEEN = {"watched": True, "nobody_elses": True, "knows_ai": True}

type Sweep = Callable[..., object]


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
def spool(tmp_path: Path) -> Path:
    (tmp_path / "jobs").mkdir()
    return tmp_path


async def sweep(make_context: Factory, spool: Path, *, days: float, **settings: object) -> PurgeReport:
    ctx = make_context(media_spool_dir=str(spool), **settings)
    assert isinstance(ctx.clock, OffsetClock)
    ctx.clock.advance(timedelta(days=days))
    return await PurgeService(ctx).sweep()


async def stored(desk: VideoDesk, storage: TestStorage, version: uuid.UUID) -> str:
    """Give a finished version a real file."""
    key: str = (await desk.version(version))["storage_key"]
    storage.s3(storage.root).put_object(Bucket=BUCKETS.media, Key=key, Body=b"a video")
    return key


async def stills(desk: VideoDesk, version: uuid.UUID) -> int:
    count: int = await desk.admin.fetchval(
        "SELECT count(image) FROM app.video_stills WHERE version_id = $1", version
    )
    return count


async def test_the_versions_that_did_not_become_final_lose_their_files_after_a_month(
    desk: VideoDesk, make_context: Factory, test_storage: TestStorage, spool: Path
) -> None:
    first = await desk.finished()
    second = await desk.revise(first.project_id, first.version_id, "Lebih cerah")
    await desk.finish(second.version_id)
    old, chosen = [await stored(desk, test_storage, one.version_id) for one in (first, second)]
    await desk.finalize(second.version_id, **SEEN)
    await desk.file_final(first.project_id)
    assert await stills(desk, first.version_id)

    assert (await sweep(make_context, spool, days=29)).video_files_removed == 0
    assert read_object(test_storage, BUCKETS.media, old)

    assert (await sweep(make_context, spool, days=31)).video_files_removed == 1

    row = await desk.version(first.version_id)
    assert (row["status"], row["storage_key"], row["files_removed_at"] is None) == ("READY", None, False)
    assert read_object(test_storage, BUCKETS.media, old) is None
    assert await stills(desk, first.version_id) == 0
    scenes = "SELECT count(*) FROM app.video_scenes WHERE version_id = $1 AND data IS NOT NULL"
    assert await desk.admin.fetchval(scenes, first.version_id) > 0
    # The one that became final keeps everything, whatever happens later.
    assert (await sweep(make_context, spool, days=400)).video_files_removed == 0
    assert read_object(test_storage, BUCKETS.media, chosen)
    event = await desk.admin.fetchrow(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'media.purged' ORDER BY seq DESC LIMIT 1"
    )
    assert event is not None
    assert event["safe_metadata"]["video_files_removed"] == 1


async def test_a_video_nobody_touches_loses_its_files_after_ninety_days(
    desk: VideoDesk, make_context: Factory, test_storage: TestStorage, spool: Path
) -> None:
    made = await desk.finished()
    key = await stored(desk, test_storage, made.version_id)

    assert (await sweep(make_context, spool, days=89)).video_files_removed == 0
    assert (await sweep(make_context, spool, days=91)).video_files_removed == 1

    assert read_object(test_storage, BUCKETS.media, key) is None
    [version] = (await desk.show(made.project_id)).versions
    assert (version.file_removed, version.can_redraw, version.can_finalize) == (True, True, False)


async def test_what_was_wrong_with_the_pictures_is_still_said_after_a_redraw(
    desk: VideoDesk, make_context: Factory, test_storage: TestStorage, spool: Path
) -> None:
    """Whoever makes the version final later promises that they looked at it."""
    made = await desk.finished()
    found = {"scene": 1, "code": "TEXT_LOW_CONTRAST", "where": "judul", "detail": "Kontras 1,8"}
    await desk.admin.execute(
        "UPDATE app.video_stills SET findings = $2 WHERE version_id = $1", made.version_id, [found]
    )
    await stored(desk, test_storage, made.version_id)
    [before] = (await desk.show(made.project_id)).versions
    assert [note.code for note in before.notes].count("TEXT_LOW_CONTRAST") == 1

    assert (await sweep(make_context, spool, days=91)).video_files_removed == 1
    assert await stills(desk, made.version_id) == 0
    await desk.redraw(made.version_id)
    await desk.draw_video(made.version_id)

    [after] = (await desk.show(made.project_id)).versions
    assert after.notes == before.notes


async def test_what_can_still_go_on_keeps_what_it_needs(
    desk: VideoDesk, make_context: Factory, spool: Path
) -> None:
    """A version that stopped is reviewed from its stills when a person lets it go on. One that a person
    stopped never goes on."""
    failed, cancelled, working = [await desk.create(f"Kopi susu gula aren nomor {n}.") for n in range(3)]
    for one in (failed, cancelled, working):
        while (await desk.version(one.version_id))["status"] != VersionStatus.STILLS:
            await desk.work()
        await desk.draw_stills(one.version_id)
    await desk.admin.execute(
        "UPDATE app.video_versions SET status = 'FAILED', resume_status = 'REVIEWING', failure_code = "
        "'MODEL_ERROR', finished_at = now() WHERE id = $1",
        failed.version_id,
    )
    await desk.admin.execute(
        "UPDATE app.video_projects SET status = 'REVIEW' WHERE id = $1", failed.project_id
    )
    await desk.cancel(cancelled.version_id)

    assert (await sweep(make_context, spool, days=400)).video_files_removed == 1

    kept = [await stills(desk, one.version_id) for one in (failed, cancelled, working)]
    assert kept == [1, 0, 1]


async def test_storage_that_does_not_answer_changes_nothing(
    desk: VideoDesk, make_context: Factory, test_storage: TestStorage, spool: Path
) -> None:
    made = await desk.finished()
    key = await stored(desk, test_storage, made.version_id)

    report = await sweep(
        make_context, spool, days=91, storage_endpoint_url=f"http://127.0.0.1:{closed_port()}"
    )

    assert (report.video_files_removed, len(report.errors)) == (0, 1)
    assert (await desk.version(made.version_id))["storage_key"] == key
    assert await stills(desk, made.version_id)

    assert (await sweep(make_context, spool, days=91)).video_files_removed == 1
