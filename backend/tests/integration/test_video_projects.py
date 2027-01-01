"""What people may ask of the automatic video of the stock unit (docs/phase-7/DESIGN.md sections 5 to 9): new
videos, revisions, stopping, trying again, what it will cost and what they see. No model is asked here."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.errors import (
    AppError,
    Conflict,
    NotFound,
    PermissionDenied,
    RateLimited,
    ScopeDenied,
    ValidationFailed,
)
from app.domains.identity.principal import Principal
from app.domains.video.director.base import Call
from app.domains.video.estimate import Basis
from app.domains.video.projects import NewVideo

from tests.conftest import Harness, HarnessFactory, SeedUser
from tests.support.agents import signed_in
from tests.support.video_desk import SCRIPT, VideoDesk, open_desk, principal_of

KEY = "video-request-1"


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


async def someone(harness: Harness, seed_user: SeedUser, *role: str | None) -> Principal:
    name = f"{role[0]}-{uuid.uuid4().hex[:6]}".replace("_", "-")
    _, client = await signed_in(harness, seed_user, name, (str(role[0]), role[1]))
    return await principal_of(harness, client)


async def test_a_request_starts_a_version_and_its_plan(desk: VideoDesk) -> None:
    started = await desk.create(purpose="STOCK", format="landscape", seconds=20)
    detail = await desk.show(started.project_id)
    assert (detail.script, detail.purpose, detail.format, detail.seconds) == (
        SCRIPT,
        "STOCK",
        "landscape",
        20,
    )
    assert (detail.status, detail.title) == ("WORKING", None)
    [version] = detail.versions
    assert (version.id, version.number, version.status) == (started.version_id, 1, "QUEUED")
    assert (version.cost_usd, version.scenes, version.notes, version.review) == (
        Decimal(0),
        (),
        (),
        "PENDING",
    )
    [step] = await desk.step_rows(started.version_id)
    assert (step["kind"], step["status"]) == ("PLAN", "PENDING")


# ---------------------------------------------------------------- who may ask
@pytest.mark.parametrize(
    ("role", "unit", "refusal"),
    [
        ("owner", None, None),
        ("administrator", None, None),
        ("stock_operator", "STOCK_VIDEO", None),
        ("viewer_auditor", "STOCK_VIDEO", PermissionDenied),
        ("finance", "STOCK_VIDEO", PermissionDenied),
        ("creative_operator", "STOCK_VIDEO", PermissionDenied),
        ("marketing_operator", "STOCK_VIDEO", PermissionDenied),
        ("stock_operator", "CLIENT_SERVICES", ScopeDenied),
    ],
)
async def test_only_permitted_people_of_the_stock_unit_create_and_revise(
    desk: VideoDesk,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    role: str,
    unit: str | None,
    refusal: type[AppError] | None,
) -> None:
    person = await someone(harness, seed_user, role, unit)
    ready = await desk.finished()
    if refusal is None:
        await desk.create(person=person)
        await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1", person=person)
        return
    before = await admin_db.fetchval("SELECT count(*) FROM app.video_versions")
    with pytest.raises(refusal):
        await desk.create(person=person)
    with pytest.raises((PermissionDenied, NotFound)):
        await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1", person=person)
    with pytest.raises((PermissionDenied, NotFound)):
        await desk.cancel(ready.version_id, person)
    with pytest.raises((PermissionDenied, NotFound)):
        await desk.retry(ready.version_id, person)
    assert await admin_db.fetchval("SELECT count(*) FROM app.video_versions") == before
    denied = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        person.user_id,
    )
    assert denied >= 1


async def test_videos_are_made_in_the_stock_unit_only(
    desk: VideoDesk, harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    owner = await someone(harness, seed_user, "owner", None)
    with pytest.raises(Conflict) as refused:
        await desk.create(person=owner, business_unit_id=business_units["CLIENT_SERVICES"])
    assert refused.value.code == "NOT_A_STOCK_UNIT"


async def test_a_reader_sees_a_video_and_others_do_not_learn_that_it_exists(
    desk: VideoDesk, harness: Harness, seed_user: SeedUser
) -> None:
    started = await desk.create()
    reader = await someone(harness, seed_user, "viewer_auditor", "STOCK_VIDEO")
    assert (await desk.show(started.project_id, reader)).script == SCRIPT
    elsewhere = await someone(harness, seed_user, "viewer_auditor", "KOPI_RETAIL")
    for project in (started.project_id, uuid.uuid4()):
        with pytest.raises(NotFound):
            await desk.show(project, elsewhere)


# ---------------------------------------------------------------- what may be asked
@pytest.mark.parametrize(
    ("field", "fields"),
    [
        ("script", {"script": "terlalu"}),
        ("script", {"script": "a" * 6001}),
        ("script", {"script": "Kopi susu dituang\u202e pelan-pelan."}),
        ("purpose", {"purpose": "IKLAN"}),
        ("format", {"format": "bulat"}),
        ("format", {"format": "square", "purpose": "STOCK"}),
        ("seconds", {"seconds": 4}),
        ("seconds", {"seconds": 61}),
    ],
)
async def test_a_request_outside_the_limits_is_refused(
    desk: VideoDesk, field: str, fields: dict[str, Any]
) -> None:
    with pytest.raises(ValidationFailed) as refused:
        await desk.create(**fields)
    assert [error.field for error in refused.value.field_errors] == [field]


async def test_the_script_is_kept_as_it_was_written(desk: VideoDesk) -> None:
    started = await desk.create("  Adegan 1: matahari terbit.\r\nAdegan 2: kopi dituang.  ")
    assert (await desk.show(started.project_id)).script == (
        "Adegan 1: matahari terbit.\nAdegan 2: kopi dituang."
    )


@pytest.mark.parametrize(
    ("field", "text", "scene"),
    [("text", "ya", None), ("text", "a" * 2001, None), ("scene", "Lebih gelap", 4)],
)
async def test_a_revision_outside_the_limits_is_refused(
    desk: VideoDesk, field: str, text: str, scene: int | None
) -> None:
    ready = await desk.finished()  # three scenes
    with pytest.raises(ValidationFailed) as refused:
        await desk.revise(ready.project_id, ready.version_id, text, scene=scene)
    assert [error.field for error in refused.value.field_errors] == [field]


# ---------------------------------------------------------------- once, and one at a time
async def test_the_same_key_creates_one_version(desk: VideoDesk, admin_db: asyncpg.Connection) -> None:
    first, second = await asyncio.gather(desk.create(key=KEY), desk.create(key=KEY))
    assert first.version_id == second.version_id
    assert {first.replayed, second.replayed} == {False, True}
    assert (await desk.create(key=KEY)).version_id == first.version_id
    assert await admin_db.fetchval("SELECT count(*) FROM app.video_projects") == 1
    with pytest.raises(Conflict) as refused:
        await desk.create("Naskah lain dengan kunci yang sama.", key=KEY)
    assert refused.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_the_same_key_revises_once(desk: VideoDesk) -> None:
    ready = await desk.finished()
    asked = (ready.project_id, ready.version_id, "Hapus adegan 1")
    first, second = await asyncio.gather(desk.revise(*asked, key=KEY), desk.revise(*asked, key=KEY))
    assert first.version_id == second.version_id
    assert {first.replayed, second.replayed} == {False, True}
    with pytest.raises(Conflict) as refused:
        await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 2", key=KEY)
    assert refused.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_a_second_version_is_refused_while_one_runs(desk: VideoDesk) -> None:
    ready = await desk.finished()
    outcomes = await asyncio.gather(
        *(desk.revise(ready.project_id, ready.version_id, f"Hapus adegan {n}") for n in (1, 2)),
        return_exceptions=True,
    )
    [refused] = [outcome for outcome in outcomes if isinstance(outcome, Conflict)]
    assert refused.code == "VERSION_IN_PROGRESS"
    assert [version.number for version in (await desk.show(ready.project_id)).versions] == [2, 1]


async def test_a_revision_starts_from_a_finished_version_of_the_same_video(desk: VideoDesk) -> None:
    ready, other = await desk.finished(), await desk.create()
    with pytest.raises(NotFound):
        await desk.revise(ready.project_id, other.version_id, "Hapus adegan 1")
    await desk.cancel(other.version_id)
    with pytest.raises(Conflict) as refused:
        await desk.revise(other.project_id, other.version_id, "Hapus adegan 1")
    assert refused.value.code == "VERSION_NOT_READY"


@pytest.mark.parametrize(("stage", "allowed"), [("DRAWING", True), ("STILLS", True), ("WRITING", False)])
async def test_a_version_that_only_failed_to_be_drawn_can_be_revised(
    desk: VideoDesk, stage: str, allowed: bool
) -> None:
    """Its scenes are written and paid for; drawing the same data again may fail again."""
    made = await desk.create()
    await desk.work()
    await desk.admin.execute(
        "ALTER TABLE app.video_versions DISABLE TRIGGER USER;"
        "UPDATE app.video_versions SET status = 'FAILED', failure_code = 'DRAWING_TOO_HEAVY', "
        f"resume_status = '{stage}', finished_at = now();"
        "ALTER TABLE app.video_versions ENABLE TRIGGER USER"
    )
    if not allowed:
        with pytest.raises(Conflict) as refused:
            await desk.revise(made.project_id, made.version_id, "Hapus adegan 1")
        assert refused.value.code == "VERSION_NOT_READY"
        return
    revised = await desk.revise(made.project_id, made.version_id, "Hapus adegan 1")
    await desk.finish(revised.version_id)
    [version, _] = (await desk.show(made.project_id)).versions
    assert (version.status, len(version.scenes)) == ("READY", 2)


async def test_a_person_starts_ten_versions_an_hour(desk: VideoDesk, harness: Harness) -> None:
    for _ in range(10):
        await desk.create()
    with pytest.raises(RateLimited) as refused:
        await desk.create()
    assert 0 < int(refused.value.headers["Retry-After"]) <= 3601
    harness.clock.advance(timedelta(hours=1, seconds=1))
    await desk.create()


async def test_nothing_starts_while_the_ai_is_paused(desk: VideoDesk, admin_db: asyncpg.Connection) -> None:
    ready, running = await desk.finished(), await desk.create()
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = true")
    for act in (
        lambda: desk.create(),
        lambda: desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1"),
    ):
        with pytest.raises(Conflict) as refused:
            await act()
        assert refused.value.code == "AGENTS_PAUSED"
    await desk.cancel(running.version_id)  # stopping always works


async def test_nothing_starts_where_no_ai_is_installed(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    harness = await make_harness(ai_installed=False)
    desk = await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])
    with pytest.raises(Conflict) as refused:
        await desk.create()
    assert refused.value.code == "AI_NOT_INSTALLED"


async def test_what_was_started_before_the_ai_was_taken_away(
    desk: VideoDesk, harness: Harness, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What only has to be drawn needs no AI; what has to be asked would wait for ever."""
    ready = await desk.finished()
    asked = await desk.create()
    drawn = await desk.create()
    monkeypatch.setitem(harness.settings.__dict__, "ai_installed", False)
    with pytest.raises(Conflict) as refused:
        await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1")
    assert refused.value.code == "AI_NOT_INSTALLED"

    # Where each of them stopped; the guard of the table wants the steps in between.
    for version, stages in ((asked, ["PLANNING"]), (drawn, ["PLANNING", "STILLS", "DRAWING"])):
        for stage in stages:
            await admin_db.execute(
                "UPDATE app.video_versions SET status = $2 WHERE id = $1", version.version_id, stage
            )
        await admin_db.execute(
            "UPDATE app.video_versions SET status = 'FAILED', resume_status = $2, finished_at = now(), "
            "failure_code = 'DRAWING_FAILED' WHERE id = $1",
            version.version_id,
            stages[-1],
        )
    with pytest.raises(Conflict) as refused:
        await desk.retry(asked.version_id)
    assert refused.value.code == "AI_NOT_INSTALLED"
    await desk.retry(drawn.version_id)
    assert (await desk.version(drawn.version_id))["status"] == "DRAWING"


async def test_a_video_is_revised_with_the_engine_it_was_made_with(desk: VideoDesk) -> None:
    """Otherwise real drawings and those of the simulator would share a video, and its mark would be wrong."""
    ready = await desk.finished()
    await desk.worker.heartbeat()  # the worker of the test plans with the simulator
    with pytest.raises(Conflict) as refused:
        await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1")
    assert refused.value.code == "ENGINE_CHANGED"


# ---------------------------------------------------------------- stopping and trying again
async def test_a_running_version_is_cancelled_once(desk: VideoDesk) -> None:
    started = await desk.create()
    await desk.cancel(started.version_id)
    detail = await desk.show(started.project_id)
    assert (detail.status, detail.versions[0].status) == ("REVIEW", "CANCELLED")
    with pytest.raises(Conflict) as refused:
        await desk.cancel(started.version_id)
    assert refused.value.code == "VERSION_FINISHED"
    with pytest.raises(Conflict) as refused:
        await desk.retry(started.version_id)
    assert refused.value.code == "VERSION_NOT_FAILED"


@pytest.mark.parametrize(("stage", "job"), [("STILLS", "DRAW_STILLS"), ("DRAWING", "DRAW_VIDEO")])
async def test_a_failed_drawing_is_drawn_again(
    desk: VideoDesk, admin_db: asyncpg.Connection, stage: str, job: str
) -> None:
    started = await desk.create()
    await desk.work()
    if stage == "DRAWING":
        await desk.draw_stills(started.version_id)
        await desk.work()
    await admin_db.execute("UPDATE app.media_jobs SET status = 'DEAD'")
    await admin_db.execute(
        "UPDATE app.video_versions SET status = 'FAILED', resume_status = $2, finished_at = now(), "
        "failure_code = 'DRAWING_FAILED' WHERE id = $1",
        started.version_id,
        stage,
    )
    await admin_db.execute("UPDATE app.video_projects SET status = 'REVIEW'")
    await desk.retry(started.version_id)
    assert (await desk.version(started.version_id))["status"] == stage
    assert await desk.media_jobs(started.version_id) == [job]
    assert (await desk.show(started.project_id)).status == "WORKING"


async def test_a_failed_version_waits_for_the_one_that_runs(
    desk: VideoDesk, admin_db: asyncpg.Connection
) -> None:
    ready = await desk.finished()
    failed = await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1")
    desk.director.will(Call.REVISE, "{}", "{}")
    await desk.work()
    await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 2")
    with pytest.raises(Conflict) as refused:
        await desk.retry(failed.version_id)
    assert refused.value.code == "VERSION_IN_PROGRESS"


# ---------------------------------------------------------------- what it will cost
async def test_the_cost_is_estimated_before_anything_is_asked(desk: VideoDesk) -> None:
    async def estimate(seconds: int | None = None, base: uuid.UUID | None = None) -> Any:
        return await desk.as_person(
            lambda service, uow, who: service.estimate(uow, who, desk.unit, seconds=seconds, base=base)
        )

    short, long, open_ = await estimate(10), await estimate(60), await estimate()
    assert short.basis is Basis.TABLE
    assert Decimal(0) < short.low_usd < short.high_usd < long.high_usd
    assert (open_.low_usd, open_.high_usd) == (short.low_usd, long.high_usd)
    assert (short.version_limit_usd, short.daily_limit_usd) == (Decimal("5.00"), Decimal("8.00"))
    ready = await desk.finished()
    revision = await estimate(base=ready.version_id)
    assert revision.high_usd < short.high_usd
    assert revision.spent_today_usd == (await desk.show(ready.project_id)).versions[0].cost_usd > 0


async def test_the_simulator_is_free(desk: VideoDesk) -> None:
    await desk.worker.heartbeat()  # it plans with the simulator
    estimate = await desk.as_person(
        lambda service, uow, who: service.estimate(uow, who, desk.unit, seconds=60, base=None)
    )
    assert (estimate.low_usd, estimate.high_usd, estimate.basis) == (Decimal(0), Decimal(0), Basis.SIMULATED)


async def test_twenty_videos_replace_the_table_by_their_average(desk: VideoDesk, harness: Harness) -> None:
    ready = await desk.finished()
    cost = (await desk.show(ready.project_id)).versions[0].cost_usd
    for number in range(19):
        if number % 9 == 8:
            harness.clock.advance(timedelta(hours=1, seconds=1))
        await desk.finished()
    estimate = await desk.as_person(
        lambda service, uow, who: service.estimate(uow, who, desk.unit, seconds=10, base=None)
    )
    assert (estimate.basis, estimate.low_usd, estimate.high_usd) == (Basis.AVERAGE, cost, cost)
    revision = await desk.as_person(
        lambda service, uow, who: service.estimate(uow, who, desk.unit, seconds=None, base=ready.version_id)
    )
    assert revision.basis is Basis.TABLE  # no revision was finished yet


# ---------------------------------------------------------------- the list
async def test_the_list_shows_the_newest_first_in_pages(
    desk: VideoDesk, harness: Harness, seed_user: SeedUser
) -> None:
    projects = []
    for number in range(3):
        projects.append((await desk.create(f"Naskah nomor {number} tentang kopi.")).project_id)
        harness.clock.advance(timedelta(seconds=1))

    async def page(cursor: str | None = None, person: Principal | None = None) -> Any:
        return await desk.as_person(
            lambda service, uow, who: service.list(
                uow, who, business_unit_id=None, status=None, limit=2, cursor=cursor
            ),
            person,
        )

    first = await page()
    assert [item.id for item in first.items] == projects[:0:-1]
    assert first.items[0].latest.number == 1
    second = await page(first.next_cursor)
    assert ([item.id for item in second.items], second.next_cursor) == (projects[:1], None)
    elsewhere = await someone(harness, seed_user, "viewer_auditor", "KOPI_RETAIL")
    assert (await page(person=elsewhere)).items == []


async def test_what_people_ask_is_in_the_audit_log_without_their_words(
    desk: VideoDesk, admin_db: asyncpg.Connection
) -> None:
    ready = await desk.finished()
    revised = await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1")
    await desk.cancel(revised.version_id)
    rows = await admin_db.fetch(
        "SELECT action, safe_metadata FROM app.audit_logs WHERE resource_type = 'video_project' "
        "AND resource_id = $1 ORDER BY seq",
        str(ready.project_id),
    )
    assert [row["action"] for row in rows] == [
        "stock.video.requested",
        "stock.video.revised",
        "stock.video.cancelled",
    ]
    assert rows[1]["safe_metadata"]["base_version"] == 1
    kept = str([row["safe_metadata"] for row in rows])
    assert "kebun" not in kept
    assert "Hapus" not in kept


def test_the_request_names_everything_it_depends_on() -> None:
    """A field that the fingerprint forgets would replay another request under a reused key."""
    unit = uuid.uuid4()
    base = NewVideo(unit, SCRIPT, "SOCIAL", "vertical", None)
    others = [
        NewVideo(uuid.uuid4(), SCRIPT, "SOCIAL", "vertical", None),
        NewVideo(unit, SCRIPT + "!", "SOCIAL", "vertical", None),
        NewVideo(unit, SCRIPT, "STOCK", "vertical", None),
        NewVideo(unit, SCRIPT, "SOCIAL", "landscape", None),
        NewVideo(unit, SCRIPT, "SOCIAL", "vertical", 10),
    ]
    assert len({new.fingerprint() for new in [base, *others]}) == 6
