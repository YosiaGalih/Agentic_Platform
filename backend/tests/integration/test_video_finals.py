"""Making a video final, opening it again and drawing a removed file again (docs/phase-7/DESIGN.md sections
5.6 and 5.7): who may, when, and what a person has to say first. The media worker's part is in
``test_video_final_job``."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.errors import AppError, NotFound, PermissionDenied, ValidationFailed
from app.domains.identity.principal import Principal
from app.domains.video.director.base import Call, DirectorError

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.creative import insert_asset
from tests.support.video_desk import VideoDesk, open_desk, principal_of

SEEN = {"watched": True, "nobody_elses": True, "knows_ai": True}


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


async def finals_of(desk: VideoDesk, project: uuid.UUID) -> list[asyncpg.Record]:
    return list(
        await desk.admin.fetch(
            "SELECT * FROM app.video_finals WHERE project_id = $1 ORDER BY created_at", project
        )
    )


async def events_of(desk: VideoDesk, project: uuid.UUID, action: str) -> list[asyncpg.Record]:
    return list(
        await desk.admin.fetch(
            "SELECT * FROM app.audit_logs WHERE resource_id = $1 AND action = $2 ORDER BY seq",
            str(project),
            action,
        )
    )


async def remove_file(desk: VideoDesk, version: uuid.UUID) -> None:
    """What the retention of the media worker does."""
    await desk.admin.execute(
        "UPDATE app.video_versions SET storage_key = NULL, files_removed_at = now() WHERE id = $1", version
    )


async def music(desk: VideoDesk, **fields: Any) -> uuid.UUID:
    values = {"kind": "AUDIO", "rights": "CONFIRMED", "title": "Lagu kedai", "source": "LICENSED"}
    stored = await insert_asset(desk.admin, desk.unit, desk.person.user_id, **(values | fields))
    return stored.id


async def refused(code: str, attempt: Any) -> None:
    with pytest.raises(AppError) as caught:
        await attempt
    assert caught.value.code == code


async def fields_of(attempt: Any) -> list[tuple[str, str]]:
    with pytest.raises(ValidationFailed) as caught:
        await attempt
    return [(error.field, error.code) for error in caught.value.field_errors or ()]


# ---------------------------------------------------------------- asking
async def test_a_watched_version_is_asked_to_become_final(desk: VideoDesk) -> None:
    made = await desk.finished()

    await desk.finalize(made.version_id, **SEEN)

    [final] = await finals_of(desk, made.project_id)
    assert (final["version_id"], final["status"], final["requested_by"], final["music_version_id"]) == (
        made.version_id,
        "WORKING",
        desk.person.user_id,
        None,
    )
    assert (final["watched"], final["nobody_elses"], final["knows_ai"], final["no_writing"]) == (
        True,
        True,
        True,
        None,
    )
    assert await desk.media_jobs(final["id"]) == ["FINALIZE_VIDEO"]
    detail = await desk.show(made.project_id)
    assert detail.status == "FINALIZING"
    [view] = detail.finals
    assert (view.version_number, view.status, view.asset_id, view.failure_text) == (1, "WORKING", None, None)
    [version] = detail.versions
    assert (version.can_finalize, version.can_revise, version.can_retry) == (False, False, False)
    [event] = await events_of(desk, made.project_id, "stock.video.finalize_requested")
    assert event["actor_user_id"] == desk.person.user_id
    assert event["safe_metadata"]["final_id"] == str(final["id"])


async def test_a_ready_version_says_that_it_can_become_final(desk: VideoDesk) -> None:
    made = await desk.finished()
    detail = await desk.show(made.project_id)
    assert (detail.can_reopen, detail.finals) == (False, ())
    [version] = detail.versions
    assert (version.can_finalize, version.can_redraw, version.file_removed) == (True, False, False)


@pytest.mark.parametrize("missing", ["watched", "nobody_elses", "knows_ai"])
async def test_every_promise_is_needed(desk: VideoDesk, missing: str) -> None:
    made = await desk.finished()
    answer = await fields_of(desk.finalize(made.version_id, **(SEEN | {missing: False})))
    assert answer == [(missing, "MUST_BE_CONFIRMED")]
    assert await finals_of(desk, made.project_id) == []
    assert (await desk.show(made.project_id)).status == "REVIEW"


async def test_a_clip_for_marketplaces_shows_no_writing_and_stays_silent(desk: VideoDesk) -> None:
    made = await desk.finished(purpose="STOCK", format="landscape")
    song = await music(desk)
    assert await fields_of(desk.finalize(made.version_id, **SEEN)) == [("no_writing", "MUST_BE_CONFIRMED")]
    assert await fields_of(desk.finalize(made.version_id, **SEEN, no_writing=True, music_asset_id=song)) == [
        ("music_asset_id", "NOT_FOR_STOCK")
    ]

    await desk.finalize(made.version_id, **SEEN, no_writing=True)

    [final] = await finals_of(desk, made.project_id)
    assert final["no_writing"] is True


async def test_only_one_thing_happens_to_a_video_at_a_time(desk: VideoDesk) -> None:
    made = await desk.finished()
    started = await desk.revise(made.project_id, made.version_id, "Lebih cerah")
    await refused("VERSION_IN_PROGRESS", desk.finalize(made.version_id, **SEEN))
    await refused("VERSION_NOT_READY", desk.finalize(started.version_id, **SEEN))
    await desk.cancel(started.version_id)

    await desk.finalize(made.version_id, **SEEN)

    await refused("FINAL_IN_PROGRESS", desk.finalize(made.version_id, **SEEN))
    await refused("FINAL_IN_PROGRESS", desk.revise(made.project_id, made.version_id, "Lebih cerah"))
    await refused("FINAL_IN_PROGRESS", desk.reopen(made.project_id))
    assert len(await finals_of(desk, made.project_id)) == 1


async def test_of_two_requests_at_the_same_moment_one_makes_the_final(desk: VideoDesk) -> None:
    made = await desk.finished()
    answers = await asyncio.gather(
        *(desk.finalize(made.version_id, **SEEN) for _ in range(4)), return_exceptions=True
    )
    codes = sorted("made" if one is None else getattr(one, "code", repr(one)) for one in answers)
    assert codes == ["FINAL_IN_PROGRESS"] * 3 + ["made"]
    assert len(await finals_of(desk, made.project_id)) == 1


async def test_a_final_video_stays_as_it_is_until_it_is_opened_again(desk: VideoDesk) -> None:
    made = await desk.finished()
    stopped = await desk.revise(made.project_id, made.version_id, "Lebih cerah")
    desk.director.will(Call.REVISE, DirectorError("MODEL_REFUSED", transient=False))
    await desk.work()
    await desk.finalize(made.version_id, **SEEN)
    file = await desk.file_final(made.project_id)
    detail = await desk.show(made.project_id)
    assert detail.can_reopen
    [final] = detail.finals
    assert (final.status, final.asset_version_id, final.rights_status, final.stock_item_id) == (
        "DONE",
        file,
        "UNCONFIRMED",
        None,
    )
    assert not any(version.can_revise or version.can_retry for version in detail.versions)
    await refused("VIDEO_IS_FINAL", desk.revise(made.project_id, made.version_id, "Lebih cerah"))
    await refused("VIDEO_IS_FINAL", desk.retry(stopped.version_id))
    await refused("VIDEO_IS_FINAL", desk.finalize(made.version_id, **SEEN))

    await desk.reopen(made.project_id)

    assert (await desk.show(made.project_id)).status == "REVIEW"
    [event] = await events_of(desk, made.project_id, "stock.video.reopened")
    assert event["actor_user_id"] == desk.person.user_id
    await desk.finalize(made.version_id, **SEEN)
    await refused("VIDEO_NOT_FINAL", desk.reopen((await desk.finished()).project_id))


# ---------------------------------------------------------------- music
async def test_music_of_the_library_is_named_by_the_file_it_was(desk: VideoDesk) -> None:
    made = await desk.finished()
    song = await insert_asset(
        desk.admin, desk.unit, desk.person.user_id, kind="AUDIO", rights="CONFIRMED", title="Lagu kedai"
    )

    await desk.finalize(made.version_id, **SEEN, music_asset_id=song.id)

    [final] = await finals_of(desk, made.project_id)
    assert final["music_version_id"] == song.version_id
    [view] = (await desk.show(made.project_id)).finals
    assert (view.music_asset_id, view.music_title) == (song.id, "Lagu kedai")


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"rights": "UNCONFIRMED"}, "MUSIC_RIGHTS_MISSING"),
        ({"rights": "REVOKED"}, "MUSIC_RIGHTS_MISSING"),
        ({"archived": True}, "MUSIC_UNAVAILABLE"),
        ({"status": "PROCESSING"}, "MUSIC_UNAVAILABLE"),
        ({"status": "QUARANTINED"}, "MUSIC_UNAVAILABLE"),
    ],
)
async def test_music_nobody_may_use_makes_no_final(
    desk: VideoDesk, fields: dict[str, Any], code: str
) -> None:
    made = await desk.finished()
    song = await music(desk, **fields)
    await refused(code, desk.finalize(made.version_id, **SEEN, music_asset_id=song))
    assert await finals_of(desk, made.project_id) == []


async def test_music_is_a_sound_of_the_same_unit(
    desk: VideoDesk, business_units: dict[str, uuid.UUID]
) -> None:
    made = await desk.finished()
    clip = await insert_asset(desk.admin, desk.unit, desk.person.user_id, rights="CONFIRMED")
    elsewhere = await insert_asset(
        desk.admin, business_units["KOPI_RETAIL"], desk.person.user_id, kind="AUDIO", rights="CONFIRMED"
    )
    short = await music(desk, duration=Decimal("0.4"))
    for asset, code in (
        (clip.id, "NOT_AUDIO"),
        (elsewhere.id, "NOT_FOUND"),
        (uuid.uuid4(), "NOT_FOUND"),
        (short, "MUSIC_TOO_SHORT"),
    ):
        answer = await fields_of(desk.finalize(made.version_id, **SEEN, music_asset_id=asset))
        assert answer == [("music_asset_id", code)]


# ---------------------------------------------------------------- a removed file
async def test_a_removed_file_is_drawn_again_without_the_ai(desk: VideoDesk) -> None:
    made = await desk.finished()
    spent = await desk.ledger(made.version_id)
    await remove_file(desk, made.version_id)
    [version] = (await desk.show(made.project_id)).versions
    assert (version.status, version.file_removed, version.can_redraw, version.can_finalize) == (
        "READY",
        True,
        True,
        False,
    )
    assert version.can_revise  # its scenes are still there
    await refused("VERSION_FILE_REMOVED", desk.finalize(made.version_id, **SEEN))
    await refused("VERSION_FILE_REMOVED", desk.watch(made.version_id))
    await desk.pause()  # drawing needs no AI

    await desk.redraw(made.version_id)

    assert (await desk.version(made.version_id))["status"] == "DRAWING"
    assert await desk.media_jobs(made.version_id) == ["DRAW_VIDEO"]
    detail = await desk.show(made.project_id)
    assert (detail.status, detail.versions[0].can_cancel) == ("WORKING", True)
    assert await desk.ledger(made.version_id) == spent
    assert len(await events_of(desk, made.project_id, "stock.video.redraw_requested")) == 1


async def test_a_redraw_that_failed_goes_on_without_the_ai(desk: VideoDesk) -> None:
    """Only drawing is left, so neither a pause nor another engine locks up a version that was paid for."""
    made = await desk.finished()
    await remove_file(desk, made.version_id)
    await desk.redraw(made.version_id)
    await desk.admin.execute(
        "UPDATE app.video_versions SET status = 'FAILED', resume_status = 'DRAWING', "
        "failure_code = 'DRAWING_UNAVAILABLE', finished_at = now() WHERE id = $1",
        made.version_id,
    )
    await desk.admin.execute("UPDATE app.video_projects SET status = 'REVIEW' WHERE id = $1", made.project_id)
    await desk.admin.execute(
        "UPDATE app.media_jobs SET status = 'DEAD' WHERE target_id = $1", made.version_id
    )
    await desk.pause()
    await desk.worker.heartbeat()  # the worker of the test plans with the simulator

    await desk.retry(made.version_id)

    assert (await desk.version(made.version_id))["status"] == "DRAWING"
    assert await desk.media_jobs(made.version_id) == ["DRAW_VIDEO"]


async def test_a_redraw_that_is_stopped_leaves_the_version_as_it_was(desk: VideoDesk) -> None:
    made = await desk.finished()
    await remove_file(desk, made.version_id)
    await desk.redraw(made.version_id)

    await desk.cancel(made.version_id)

    row = await desk.version(made.version_id)
    assert (row["status"], row["cancelled_by"], row["storage_key"]) == ("READY", None, None)
    detail = await desk.show(made.project_id)
    assert (detail.status, detail.versions[0].can_redraw) == ("REVIEW", True)
    assert len(await events_of(desk, made.project_id, "stock.video.cancelled")) == 1


async def test_only_a_finished_version_without_its_file_is_drawn_again(desk: VideoDesk) -> None:
    made = await desk.finished()
    await refused("VERSION_HAS_FILE", desk.redraw(made.version_id))
    started = await desk.revise(made.project_id, made.version_id, "Lebih cerah")
    await refused("VERSION_NOT_READY", desk.redraw(started.version_id))
    await remove_file(desk, made.version_id)
    await refused("VERSION_IN_PROGRESS", desk.redraw(made.version_id))
    await desk.cancel(started.version_id)
    other = await desk.revise(made.project_id, made.version_id, "Lebih gelap")
    await desk.finish(other.version_id)
    await desk.finalize(other.version_id, **SEEN)
    await refused("FINAL_IN_PROGRESS", desk.redraw(made.version_id))
    await desk.file_final(made.project_id)
    await refused("VIDEO_IS_FINAL", desk.redraw(made.version_id))


# ---------------------------------------------------------------- who may
async def test_who_may_make_a_video_final(desk: VideoDesk, seed_user: SeedUser) -> None:
    made = await desk.finished()

    async def person(name: str, *roles: tuple[str, str | None]) -> Principal:
        _, client = await signed_in(desk.harness, seed_user, name, *roles)
        return await principal_of(desk.harness, client)

    reader = await person("auditor", ("viewer_auditor", "STOCK_VIDEO"))
    outsider = await person("kopi", ("marketing_operator", "KOPI_RETAIL"))
    for who, error in ((reader, PermissionDenied), (outsider, PermissionDenied)):
        for attempt in (
            desk.finalize(made.version_id, person=who, **SEEN),
            desk.reopen(made.project_id, person=who),
            desk.redraw(made.version_id, person=who),
        ):
            with pytest.raises(error):
                await attempt
    with pytest.raises(NotFound):
        await desk.finalize(uuid.uuid4(), **SEEN)
    assert await finals_of(desk, made.project_id) == []
    colleague = await person("colleague", ("stock_operator", "STOCK_VIDEO"))
    await desk.finalize(made.version_id, person=colleague, **SEEN)
