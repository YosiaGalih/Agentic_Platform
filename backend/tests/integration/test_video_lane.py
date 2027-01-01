"""The AI steps of a video in the agent worker (docs/phase-7/DESIGN.md sections 5.1, 5.3, 5.5 and 6): from a
script to scenes that wait to be drawn, one correction, crashes, cancelling, budgets, the one round of review
and revisions. The media worker is played by the desk."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any

import asyncpg
import pytest
from app.domains.video import calls, steps
from app.domains.video.director.base import Call, DirectorError, DirectorReply, DirectorRequest
from app.domains.video.steps import VideoSteps
from sqlalchemy.exc import OperationalError
from structlog.testing import CapturingLogger

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, make_worker, signed_in, start_run
from tests.support.video_desk import (
    CALL_COST,
    MODEL,
    SCRIPT,
    Answer,
    VideoDesk,
    for_scene,
    open_desk,
    reply,
    simulated,
)

LEASE = timedelta(seconds=1260)
NOT_AN_ANSWER = "Maaf, ini rencananya: satu, dua, tiga."
OVERLOADED = DirectorError("overloaded", transient=True, status=529)


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


class Died(BaseException):
    """The worker is gone: nothing after the call happens."""


def problems_sent(request: DirectorRequest) -> list[str]:
    return [problem["code"] for problem in request.task.get("problems_of_your_last_answer", ())]


async def spend(desk: VideoDesk, version: uuid.UUID, amount: str) -> None:
    await desk.admin.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, video_version_id, agent_key, "
        "requested_by, model_alias, model_id, status, reserved_usd, cost_usd, created_at, settled_at) VALUES "
        "($1, $2, $3, 'video.plan', $4, 'video', $5, 'SETTLED', $6, $6, $7, $7)",
        uuid.uuid4(),
        desk.unit,
        version,
        desk.person.user_id,
        MODEL,
        Decimal(amount),
        desk.harness.clock.now(),
    )


# ---------------------------------------------------------------- the whole way
@pytest.mark.parametrize(("purpose", "format"), [("SOCIAL", "vertical"), ("STOCK", "landscape")])
async def test_a_script_becomes_stills_work_with_every_scene_written(
    desk: VideoDesk, purpose: str, format: str
) -> None:
    started = await desk.create(purpose=purpose, format=format)
    await desk.work()
    version = await desk.version(started.version_id)
    assert version["status"] == "STILLS"
    assert (version["provider"], version["model_id"]) == ("anthropic", MODEL)
    assert (version["effort"], version["prompt_version"]) == ("medium", "director.v2")
    assert version["review_positions"] == [1, 2, 3]
    scenes = await desk.scenes(started.version_id)
    assert [scene["action"] for scene in scenes] == ["TAMBAH"] * 3
    assert all(sha256(scene["data"].encode()).hexdigest() == scene["data_sha256"] for scene in scenes)
    assert {step["status"] for step in await desk.step_rows(started.version_id)} == {"DONE"}
    assert await desk.media_jobs(started.version_id) == ["DRAW_STILLS"]
    assert [request.call for request in desk.director.requests] == ["PLAN", "SYMBOLS", *["SCENE"] * 3]
    ledger = await desk.ledger(started.version_id)
    assert {row["agent_key"] for row in ledger} == {"video.plan", "video.symbols", "video.scene"}
    assert [(row["status"], row["cost_usd"]) for row in ledger] == [("SETTLED", CALL_COST)] * 5
    detail = await desk.show(started.project_id)
    assert detail.title == "Simulasi: Matahari terbit di kebun."
    assert [scene.description for scene in detail.versions[0].scenes] == [
        "Matahari terbit di kebun.",
        "Biji kopi jatuh ke cangkir!",
        "Es kopi siap diminum.",
    ]
    assert detail.versions[0].cost_usd == 5 * CALL_COST


async def test_a_video_without_shared_drawings_skips_that_step(desk: VideoDesk) -> None:
    palette = {"ink": "#20150F", "cream": "#FFF3E0", "leaf": "#2E7D4F", "sun": "#FFB300"}
    plan = {
        "title": "Kopi pagi",
        "palette": [{"name": name, "color": color} for name, color in palette.items()],
        "symbols": [],
        "scenes": [{"description": "Matahari terbit", "seconds": 6, "uses": []}],
        "omitted": None,
    }
    sun = {"type": "ellipse", "x": 540, "y": 900, "rx": 200, "ry": 200, "fill": "sun"}
    scene = {"background": "cream", "layers": [{"shapes": [sun]}], "transition": {"kind": "cut"}}
    desk.director.will(Call.PLAN, json.dumps(plan))
    desk.director.will(Call.SCENE, json.dumps(scene))
    started = await desk.create()
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    assert not desk.director.asked(Call.SYMBOLS)


async def test_the_simulator_makes_a_video_for_nothing(desk: VideoDesk, harness: Harness) -> None:
    desk.steps = VideoSteps(make_worker(harness, worker_id="test-worker-2").ctx)
    started = await desk.create()
    await desk.finish(started.version_id)
    [version] = (await desk.show(started.project_id)).versions
    assert (version.status, version.simulated, version.cost_usd) == ("READY", True, 0)


# ---------------------------------------------------------------- many shared drawings
CUT = reply('{"symbols": {"s4": {"layers": [', stop_reason="max_tokens")


def plan_with(drawings: int) -> str:
    names = [f"s{n}" for n in range(drawings)]
    colours = {"ink": "#20150F", "cream": "#FFF3E0", "clay": "#C8643C", "clay-light": "#F0B48C"}
    more = {"leaf": "#2E7D4F", "sun": "#FFB300"}
    return json.dumps(
        {
            "title": "Sehari di kedai",
            "palette": [{"name": name, "color": color} for name, color in (colours | more).items()],
            "symbols": [{"id": name, "description": "Sebuah benda"} for name in names],
            "scenes": [
                {"description": "Kedai dibuka", "seconds": 5, "uses": names[:3]},
                {"description": "Pelanggan datang", "seconds": 5, "uses": names[3:]},
            ],
            "omitted": None,
        }
    )


async def a_scene(request: DirectorRequest) -> DirectorReply:
    """The last of the drawings, wherever it was drawn."""
    last = [*(request.shared or {})["symbols"]][-1]
    shapes = [{"type": "symbol", "id": last, "x": 540, "y": 900}]
    return reply(json.dumps({"background": "cream", "layers": [{"shapes": shapes}]}))


def drawn_per_call(desk: VideoDesk) -> list[list[str]]:
    return [[item["id"] for item in request.task["draw"]] for request in desk.director.asked(Call.SYMBOLS)]


async def test_many_shared_drawings_are_drawn_a_few_at_a_time(desk: VideoDesk) -> None:
    """A long video has a dozen of them. In one answer they were cut off twice (quality test, 2026-12-31)."""
    desk.director.will(Call.PLAN, plan_with(10))
    desk.director.will(Call.SCENE, a_scene, a_scene)
    started = await desk.create()
    await desk.work()
    version = await desk.version(started.version_id)
    assert version["status"] == "STILLS"
    names = [f"s{n}" for n in range(10)]
    assert drawn_per_call(desk) == [names[:4], names[4:8], names[8:]]
    seen = [sorted(request.task.get("drawn", ())) for request in desk.director.asked(Call.SYMBOLS)]
    assert seen == [[], names[:4], names[:8]]
    assert sorted(json.loads(version["symbols"])["symbols"]) == names
    [step] = await desk.step_rows(started.version_id, Call.SYMBOLS)
    assert (step["status"], step["attempts"]) == ("DONE", 1)


async def test_every_call_says_in_the_log_what_it_was_and_what_it_cost(
    desk: VideoDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A video takes a quarter of an hour and costs real money: the log shows that it goes on, and nothing
    of the script."""
    logger = CapturingLogger()
    monkeypatch.setattr(steps, "log", logger)
    started = await desk.create()
    await desk.work()
    told = [call.kwargs for call in logger.calls if call.args == ("video_call_done",)]
    assert [one["kind"] for one in told][:2] == ["PLAN", "SYMBOLS"]
    assert {one["version_id"] for one in told} == {str(started.version_id)}
    assert {frozenset(one) for one in told} == {frozenset({"version_id", "kind", "outcome", "cost_usd"})}
    assert all("E" not in one["cost_usd"] for one in told)


async def test_drawings_that_are_finished_are_not_paid_again(
    desk: VideoDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = CapturingLogger()  # capture_logs() misses a logger that an earlier test has used already
    monkeypatch.setattr(steps, "log", logger)
    desk.director.will(Call.PLAN, plan_with(6))
    desk.director.will(Call.SYMBOLS, simulated, CUT, CUT)
    desk.director.will(Call.SCENE, a_scene, a_scene)
    started = await desk.create()
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["resume_status"]) == ("FAILED", "DESIGNING")
    assert problems_sent(desk.director.asked(Call.SYMBOLS)[2]) == ["ANSWER_CUT"]
    [told] = [call.kwargs for call in logger.calls if call.args == ("video_step_given_up",)]
    assert (told["kind"], told["problems"]) == ("SYMBOLS", ["ANSWER_CUT"])
    first = json.loads(version["symbols"])["symbols"]
    assert sorted(first) == ["s0", "s1", "s2", "s3"]
    await desk.retry(started.version_id)
    await desk.work()
    version = await desk.version(started.version_id)
    assert version["status"] == "STILLS"
    assert drawn_per_call(desk) == [["s0", "s1", "s2", "s3"], *[["s4", "s5"]] * 3]
    assert first.items() <= json.loads(version["symbols"])["symbols"].items()


async def test_a_correction_belongs_to_the_drawings_it_was_about(desk: VideoDesk) -> None:
    desk.director.will(Call.PLAN, plan_with(9))
    desk.director.will(Call.SYMBOLS, NOT_AN_ANSWER, simulated, NOT_AN_ANSWER)
    desk.director.will(Call.SCENE, a_scene, a_scene)
    started = await desk.create()
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    sent = [problems_sent(request) for request in desk.director.asked(Call.SYMBOLS)]
    assert sent == [[], ["NOT_JSON"], [], ["NOT_JSON"], []]


async def test_many_drawings_that_change_are_drawn_again_a_few_at_a_time(desk: VideoDesk) -> None:
    desk.director.will(Call.PLAN, plan_with(6))
    desk.director.will(Call.SCENE, a_scene, a_scene)
    ready = await desk.finished()
    before = json.loads((await desk.version(ready.version_id))["symbols"])["symbols"]
    asked = len(desk.director.asked(Call.SYMBOLS))
    changes = [
        {"action": "UBAH_SIMBOL", "symbol": f"s{n}", "recolor": [], "change": "lebih bulat"} for n in range(5)
    ]
    desk.director.will(Call.REVISE, json.dumps({"actions": changes}))
    revised = await desk.revise(ready.project_id, ready.version_id, "Semua benda lebih bulat")
    await desk.work()
    version = await desk.version(revised.version_id)
    assert version["status"] == "STILLS"
    assert drawn_per_call(desk)[asked:] == [["s0", "s1", "s2", "s3"], ["s4"]]
    after = json.loads(version["symbols"])["symbols"]
    assert [name for name in sorted(after) if after[name] != before[name]] == ["s0", "s1", "s2", "s3", "s4"]
    assert {scene["action"] for scene in await desk.scenes(revised.version_id)} == {"TETAP"}


# ---------------------------------------------------------------- answers that cannot be used
@pytest.mark.parametrize(
    ("call", "stage", "code"),
    [
        (Call.PLAN, "PLANNING", "PLAN_INVALID"),
        (Call.SYMBOLS, "DESIGNING", "SCENE_INVALID"),
        (Call.SCENE, "WRITING", "SCENE_INVALID"),
    ],
)
async def test_a_plan_or_scene_gets_one_correction_and_then_fails_clearly(
    desk: VideoDesk, call: Call, stage: str, code: str
) -> None:
    corrected = await desk.create()
    desk.director.will(call, NOT_AN_ANSWER)
    await desk.work()
    assert (await desk.version(corrected.version_id))["status"] == "STILLS"
    assert problems_sent(desk.director.asked(call)[0]) == []
    [correction] = [request for request in desk.director.asked(call) if problems_sent(request)]
    assert problems_sent(correction) == ["NOT_JSON"]
    assert correction.task["your_last_answer"] == NOT_AN_ANSWER

    failed = await desk.create()
    asked = len(desk.director.asked(call))
    desk.director.will(call, *[NOT_AN_ANSWER] * 6)  # for scenes: whichever comes, twice
    await desk.work()
    version = await desk.version(failed.version_id)
    assert (version["status"], version["resume_status"], version["failure_code"]) == ("FAILED", stage, code)
    assert len(desk.director.asked(call)) - asked <= (2 if call is not Call.SCENE else 6)
    assert (await desk.show(failed.project_id)).status == "REVIEW"
    notice = await desk.admin.fetchrow(
        "SELECT kind, body, link_path FROM app.notifications WHERE recipient_user_id = $1",
        desk.person.user_id,
    )
    assert notice["kind"] == "VIDEO_FAILED"
    assert notice["link_path"] == f"/stock/videos/{failed.project_id}"
    assert code not in notice["body"]  # words, not codes
    outcome = await desk.admin.fetchval(
        "SELECT reason_code FROM app.audit_logs WHERE action = 'stock.video.failed' AND resource_id = $1",
        str(failed.project_id),
    )
    assert outcome == code


@pytest.mark.parametrize(
    ("refused", "shown"),
    [
        (reply("{" + "x" * 65_536), None),  # too large to send back
        (reply('{"title": "Kopi', stop_reason="max_tokens"), None),  # cut: its length was the mistake
        (reply("Maaf\x00, tidak"), "Maaf, tidak"),  # PostgreSQL keeps no NUL
    ],
)
async def test_an_answer_goes_back_only_when_it_helps(
    desk: VideoDesk, refused: DirectorReply, shown: str | None
) -> None:
    async def answer(request: DirectorRequest) -> DirectorReply:
        return refused

    started = await desk.create()
    desk.director.will(Call.PLAN, answer)
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    assert desk.director.asked(Call.PLAN)[1].task.get("your_last_answer") == shown


async def test_an_answer_that_took_too_long_is_said_to_be_that(desk: VideoDesk) -> None:
    started = await desk.create()
    desk.director.will(Call.PLAN, DirectorError("answer_timeout", transient=False))
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_UNAVAILABLE")
    assert len(desk.director.asked(Call.PLAN)) == 1


async def test_a_refusal_is_not_asked_again(desk: VideoDesk) -> None:
    desk.director.will(Call.SYMBOLS, reply("", stop_reason="refusal"))
    started = await desk.create()
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_REFUSED")
    assert len(desk.director.asked(Call.SYMBOLS)) == 1
    assert (await desk.ledger(started.version_id))[-1]["cost_usd"] == CALL_COST  # a refusal is billed


# ---------------------------------------------------------------- outages and crashes
async def test_an_outage_is_waited_out_three_times(desk: VideoDesk, harness: Harness) -> None:
    started = await desk.create()
    desk.director.will(Call.PLAN, OVERLOADED, OVERLOADED)
    for _ in range(3):
        assert await desk.steps.run_once()
        assert (await desk.version(started.version_id))["status"] != "FAILED"
        harness.clock.advance(timedelta(minutes=5))
    assert (await desk.version(started.version_id))["status"] == "DESIGNING"
    desk.director.will(Call.SYMBOLS, OVERLOADED, OVERLOADED, OVERLOADED)
    for _ in range(3):
        assert await desk.steps.run_once()
        assert not await desk.steps.run_once()  # it waits before it tries again
        harness.clock.advance(timedelta(minutes=5))
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_UNAVAILABLE")
    # An answer of the provider that says "overloaded" is not billed.
    assert sum(row["cost_usd"] for row in await desk.ledger(started.version_id)) == CALL_COST


async def test_an_error_that_will_not_pass_is_not_repeated(desk: VideoDesk) -> None:
    desk.director.will(Call.PLAN, DirectorError("bad_request", transient=False, status=400))
    started = await desk.create()
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_ERROR")
    assert len(desk.director.requests) == 1


async def test_a_crash_after_the_answer_repeats_one_step_and_books_it_in_full(
    desk: VideoDesk, harness: Harness
) -> None:
    started = await desk.create()
    desk.director.will(Call.SCENE, for_scene(2, Died()), for_scene(2, Died()))  # type: ignore[arg-type]
    with pytest.raises(Died):
        await desk.work()
    [held] = [row for row in await desk.ledger(started.version_id) if row["status"] == "RESERVED"]
    await desk.work()  # another scene goes on; the lost one is still leased
    assert (await desk.version(started.version_id))["status"] == "WRITING"
    harness.clock.advance(LEASE + timedelta(seconds=1))
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    assert sorted(request.task["scene"] for request in desk.director.asked(Call.SCENE)) == [1, 2, 2, 3]
    ledger = {row["id"]: row for row in await desk.ledger(started.version_id)}
    lost = ledger[held["id"]]
    assert (lost["cost_usd"], lost["outcome"]) == (held["reserved_usd"], "abandoned")
    assert len(ledger) == 6


async def test_a_step_that_kills_the_worker_is_given_up(desk: VideoDesk, harness: Harness) -> None:
    started = await desk.create()
    desk.director.will(Call.PLAN, *[_die] * 3)
    for _ in range(3):
        with pytest.raises(Died):
            await desk.work()
        harness.clock.advance(LEASE + timedelta(seconds=1))
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "WORKER_ERROR")
    assert len(desk.director.requests) == 3


async def _die(_: DirectorRequest) -> DirectorReply:
    raise Died


async def test_the_sweeper_settles_what_nobody_takes_up(desk: VideoDesk, harness: Harness) -> None:
    started = await desk.create()
    desk.director.will(Call.PLAN, _die)
    with pytest.raises(Died):
        await desk.work()
    await desk.cancel(started.version_id)
    await desk.worker.sweeper.sweep()
    assert [row["status"] for row in await desk.ledger(started.version_id)] == ["RESERVED"]
    harness.clock.advance(LEASE + timedelta(seconds=1))
    await desk.worker.sweeper.sweep()
    [row] = await desk.ledger(started.version_id)
    assert (row["status"], row["cost_usd"]) == ("SETTLED", row["reserved_usd"])


async def test_an_answer_after_the_lease_is_not_kept_twice(desk: VideoDesk, harness: Harness) -> None:
    """The worker was only slow: another one took the step in the meantime."""
    other = VideoSteps(make_worker(harness, worker_id="test-worker-2", director=desk.director).ctx)

    async def slow(request: DirectorRequest) -> DirectorReply:
        harness.clock.advance(LEASE + timedelta(seconds=1))
        assert await other.run_once()
        return await simulated(request)

    started = await desk.create()
    desk.director.will(Call.PLAN, slow)
    assert await desk.steps.run_once()
    assert len(await desk.scenes(started.version_id)) == 3
    assert len(await desk.step_rows(started.version_id, Call.SYMBOLS)) == 1
    assert [row["outcome"] for row in await desk.ledger(started.version_id)] == ["abandoned", "ok"]


# ---------------------------------------------------------------- trying again
async def test_retry_pays_only_for_unfinished_steps(desk: VideoDesk) -> None:
    started = await desk.create()
    desk.director.will(Call.SCENE, *[for_scene(2, NOT_AN_ANSWER)] * 4)
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "SCENE_INVALID")
    written = {row["position"]: row["data"] for row in await desk.scenes(started.version_id)}
    assert [number for number, data in written.items() if data] == [1, 3]
    asked = len(desk.director.requests)
    await desk.retry(started.version_id)
    assert (await desk.show(started.project_id)).status == "WORKING"
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    [again] = desk.director.requests[asked:]
    assert (again.call, again.task["scene"], problems_sent(again)) == (Call.SCENE, 2, [])
    kept = {row["position"]: row["data"] for row in await desk.scenes(started.version_id)}
    assert (kept[1], kept[3]) == (written[1], written[3])


async def test_scenes_that_are_being_written_are_kept_when_another_fails(desk: VideoDesk) -> None:
    """What is paid is kept: the version fails when nothing of it is running any more."""
    first_is_running, let_first_go = asyncio.Event(), asyncio.Event()

    async def first(request: DirectorRequest) -> DirectorReply:
        first_is_running.set()
        await let_first_go.wait()
        return await simulated(request)

    started = await desk.create()
    for _ in range(2):  # the plan and the drawings
        await desk.steps.run_once()
    desk.director.will(Call.SCENE, first, reply("", stop_reason="refusal"))
    running = asyncio.create_task(desk.steps.run_once())
    await first_is_running.wait()
    await desk.steps.run_once()
    assert not await desk.steps.run_once()  # the third scene is not started
    assert (await desk.version(started.version_id))["status"] == "WRITING"
    let_first_go.set()
    await running
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_REFUSED")
    assert [bool(scene["data"]) for scene in await desk.scenes(started.version_id)] == [True, False, False]


# ---------------------------------------------------------------- people and switches
async def test_the_kill_switch_stops_between_steps(desk: VideoDesk) -> None:
    started = await desk.create()
    assert await desk.steps.run_once()
    await desk.admin.execute("UPDATE app.agent_controls SET all_runs_paused = true")
    assert not await desk.steps.run_once()
    assert (await desk.version(started.version_id))["status"] == "DESIGNING"
    assert len(desk.director.requests) == 1
    await desk.admin.execute("UPDATE app.agent_controls SET all_runs_paused = false")
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"


async def test_cancel_stops_the_rest_and_ignores_a_late_answer(desk: VideoDesk) -> None:
    started = await desk.create()

    async def cancelled_meanwhile(request: DirectorRequest) -> DirectorReply:
        await desk.cancel(started.version_id)
        return await simulated(request)

    desk.director.will(Call.PLAN, cancelled_meanwhile)
    assert await desk.steps.run_once()
    assert not await desk.steps.run_once()
    version = await desk.version(started.version_id)
    assert (version["status"], version["plan"]) == ("CANCELLED", None)
    [step] = await desk.step_rows(started.version_id)
    assert (step["status"], step["error_code"]) == ("FAILED", "VERSION_CLOSED")
    [row] = await desk.ledger(started.version_id)
    assert (row["status"], row["cost_usd"]) == ("SETTLED", CALL_COST)  # it was billed
    assert (await desk.show(started.project_id)).title is None


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM app.user_roles WHERE user_id = $1",
        "UPDATE app.users SET status = 'SUSPENDED' WHERE id = $1",
    ],
)
async def test_nothing_is_asked_for_someone_who_may_no_longer(desk: VideoDesk, change: str) -> None:
    started = await desk.create()
    await desk.steps.run_once()
    await desk.admin.execute(change, desk.person.user_id)
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "REQUESTER_NOT_AUTHORIZED")
    assert len(desk.director.requests) == 1


async def test_another_engine_does_not_go_on_with_a_video(desk: VideoDesk, harness: Harness) -> None:
    ready, begun = await desk.finished(), await desk.create()
    await desk.steps.run_once()
    revised = await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1")
    asked = len(desk.director.requests)
    desk.steps = VideoSteps(make_worker(harness, worker_id="test-worker-2").ctx)  # the simulator
    await desk.work()
    for version in (begun, revised):
        assert (await desk.version(version.version_id))["failure_code"] == "ENGINE_CHANGED"
    assert len(desk.director.requests) == asked


# ---------------------------------------------------------------- budgets
async def test_a_call_that_does_not_fit_is_not_made(desk: VideoDesk, harness: Harness) -> None:
    started = await desk.create()
    await spend(desk, started.version_id, "4.90")
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "VIDEO_BUDGET_EXCEEDED")
    other = await desk.create()
    await spend(desk, other.version_id, "2.90")
    await desk.work()
    assert (await desk.version(other.version_id))["failure_code"] == "VIDEO_DAILY_BUDGET_EXCEEDED"
    assert not desk.director.requests
    harness.clock.advance(timedelta(days=1))
    await desk.retry(other.version_id)
    await desk.work()
    assert (await desk.version(other.version_id))["status"] == "STILLS"


async def test_a_call_waits_for_what_others_hold(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    desk = await open_desk(
        harness, seed_user, admin_db, business_units["STOCK_VIDEO"], video_version_budget_usd=Decimal("1.10")
    )
    started = await desk.create()
    for _ in range(2):
        await desk.steps.run_once()

    async def first(request: DirectorRequest) -> DirectorReply:
        assert await desk.steps.run_once()  # the second scene does not fit beside this one
        assert len(desk.director.asked(Call.SCENE)) == 1
        return await simulated(request)

    desk.director.will(Call.SCENE, first)
    await desk.steps.run_once()
    [waiting] = [
        step for step in await desk.step_rows(started.version_id, Call.SCENE) if step["position"] == 2
    ]
    assert (waiting["status"], waiting["attempts"]) == ("PENDING", 0)
    assert timedelta(0) < waiting["run_after"] - harness.clock.now() <= timedelta(seconds=15)
    harness.clock.advance(timedelta(seconds=16))
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"


# ---------------------------------------------------------------- the one round of review
def finding(scene: int, code: str = "TEXT_CONTRAST") -> dict[str, Any]:
    return {
        "scene": scene,
        "code": code,
        "where": "layers[3].shapes[1]",
        "detail": "contrast 2.1, needed 4.5",
    }


async def test_flagged_scenes_are_rewritten_once_and_a_bad_rewrite_keeps_the_old_scene(
    desk: VideoDesk,
) -> None:
    started = await desk.create()
    await desk.work()
    before = [scene["data"] for scene in await desk.scenes(started.version_id)]
    await desk.draw_stills(started.version_id, finding(3))
    desk.director.will(Call.REVIEW, '{"notes": [{"scene": 1, "note": "Matahari menutupi cangkir."}]}')
    desk.director.will(Call.SCENE, before[1], NOT_AN_ANSWER, NOT_AN_ANSWER)
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["round"]) == ("STILLS", 2)
    [review] = desk.director.asked(Call.REVIEW)
    assert (review.task["look_at"], review.image) == ([1, 2, 3], b"\xff\xd8 sheet")
    again = desk.director.asked(Call.SCENE)[3:]
    assert [request.task["scene"] for request in again] == [1, 3, 3]
    assert again[0].task["current"] == json.loads(before[0])
    assert again[0].task["notes"] == ("Matahari menutupi cangkir.",)
    assert "contrast 2.1" in again[1].task["notes"][0]
    after = [scene["data"] for scene in await desk.scenes(started.version_id)]
    assert after == [before[1], before[1], before[2]]

    await desk.draw_stills(started.version_id, finding(3))
    assert (await desk.version(started.version_id))["status"] == "DRAWING"  # nobody looks a second time
    await desk.draw_video(started.version_id)
    detail = (await desk.show(started.project_id)).versions[0]
    assert (detail.status, detail.review) == ("READY", "DONE")
    assert [(note.scene, note.code, note.note) for note in detail.notes] == [
        (3, "TEXT_CONTRAST", "contrast 2.1, needed 4.5")
    ]


async def test_a_clean_video_is_drawn_at_once(desk: VideoDesk) -> None:
    started = await desk.create()
    await desk.work()
    await desk.draw_stills(started.version_id)
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "DRAWING"
    assert await desk.media_jobs(started.version_id) == ["DRAW_VIDEO"]
    assert (await desk.show(started.project_id)).versions[0].review == "DONE"


@pytest.mark.parametrize(
    "answer",
    [
        NOT_AN_ANSWER,
        reply("", stop_reason="refusal"),
        DirectorError("bad_request", transient=False, status=400),
        None,  # no money left for it
    ],
    ids=["unreadable", "refused", "error", "budget"],
)
async def test_a_paid_video_never_fails_because_of_its_review(desk: VideoDesk, answer: Answer | None) -> None:
    started = await desk.create()
    await desk.work()
    await desk.draw_stills(started.version_id)
    if answer is None:
        await spend(desk, started.version_id, "4.70")
    else:
        desk.director.will(Call.REVIEW, answer)
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "DRAWING"
    assert len(desk.director.asked(Call.REVIEW)) == (answer is not None)
    assert (await desk.show(started.project_id)).versions[0].review == "SKIPPED"


async def test_notes_stay_when_there_is_no_money_for_the_rewrite(desk: VideoDesk) -> None:
    started = await desk.create()
    await desk.work()
    await desk.draw_stills(started.version_id)
    await spend(desk, started.version_id, "4.30")  # the review fits, a scene does not
    desk.director.will(Call.REVIEW, '{"notes": [{"scene": 2, "note": "Tutup cangkir terlepas."}]}')
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    [note] = (await desk.show(started.project_id)).versions[0].notes
    assert (note.scene, note.note) == (2, "Tutup cangkir terlepas.")


# ---------------------------------------------------------------- revisions
async def test_a_revision_copies_untouched_scenes_byte_for_byte(desk: VideoDesk) -> None:
    ready = await desk.finished()
    before = await desk.scenes(ready.version_id)
    asked = len(desk.director.requests)
    revised = await desk.revise(ready.project_id, ready.version_id, "Beri tulisan yang lebih besar", scene=2)
    await desk.work()
    after = await desk.scenes(revised.version_id)
    assert [scene["action"] for scene in after] == ["TETAP", "UBAH", "TETAP"]
    assert [scene["source_position"] for scene in after] == [1, 2, 3]
    assert [a["data_sha256"] == b["data_sha256"] for a, b in zip(after, before, strict=True)] == [
        True,
        False,
        True,
    ]
    assert (after[0]["data"], after[2]["data"]) == (before[0]["data"], before[2]["data"])
    revise, scene = desk.director.requests[asked:]
    assert (revise.call, revise.task["request"], revise.task["about_scene"]) == (
        Call.REVISE,
        "Beri tulisan yang lebih besar",
        2,
    )
    assert (scene.call, scene.task["current"]) == (Call.SCENE, json.loads(before[1]["data"]))
    assert scene.task["change"] == "Beri tulisan yang lebih besar"
    await desk.draw_stills(revised.version_id)
    await desk.work()
    assert desk.director.asked(Call.REVIEW)[-1].task["look_at"] == [2]
    versions = (await desk.show(ready.project_id)).versions
    assert [(version.number, version.base_number) for version in versions] == [(2, 1), (1, None)]


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        ("Ganti warna gelas jadi hijau", [1, 2, 3]),
        ("Hapus adegan 2", [1, 3]),
        ("Pindah adegan 1 ke 3", [2, 3, 1]),
    ],
)
async def test_colour_and_order_need_no_new_drawing(desk: VideoDesk, text: str, sources: list[int]) -> None:
    ready = await desk.finished()
    before = {scene["position"]: scene["data"] for scene in await desk.scenes(ready.version_id)}
    asked = len(desk.director.requests)
    revised = await desk.revise(ready.project_id, ready.version_id, text)
    await desk.work()
    assert [request.call for request in desk.director.requests[asked:]] == [Call.REVISE]
    scenes = await desk.scenes(revised.version_id)
    assert [scene["source_position"] for scene in scenes] == sources
    assert [scene["data"] for scene in scenes] == [before[number] for number in sources]
    assert await desk.media_jobs(revised.version_id) == ["DRAW_STILLS"]
    await desk.draw_stills(revised.version_id)
    assert (await desk.version(revised.version_id))["status"] == "DRAWING"  # nothing for the review


async def test_a_shared_drawing_is_drawn_again_alone(desk: VideoDesk) -> None:
    ready = await desk.finished()
    asked = len(desk.director.requests)
    revised = await desk.revise(ready.project_id, ready.version_id, "Gambar ulang gelasnya, lebih tinggi")
    await desk.work()
    calls = desk.director.requests[asked:]
    assert [request.call for request in calls] == [Call.REVISE, Call.SYMBOLS]
    assert [item["id"] for item in calls[1].task["draw"]] == ["cup"]
    assert calls[1].task["drawn"].keys() == {"cup"}
    version, base = await desk.version(revised.version_id), await desk.version(ready.version_id)
    assert version["symbols"] != base["symbols"]
    assert version["review_positions"] == [1, 2, 3]  # every scene shows it
    assert {scene["action"] for scene in await desk.scenes(revised.version_id)} == {"TETAP"}


async def test_a_revision_nobody_understands_fails_with_its_own_words(desk: VideoDesk) -> None:
    ready = await desk.finished()
    desk.director.will(Call.REVISE, '{"actions": []}', '{"actions": []}')
    revised = await desk.revise(ready.project_id, ready.version_id, "Bikin lebih bagus")
    await desk.work()
    version = await desk.version(revised.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "REVISION_INVALID")
    assert problems_sent(desk.director.asked(Call.REVISE)[1]) == ["NO_ACTION"]


# ---------------------------------------------------------------- the lane beside the agents
async def until(happened: Callable[[], Awaitable[bool]]) -> None:
    while not await happened():  # noqa: ASYNC110 - the worker tells nobody when it is done
        await asyncio.sleep(0.05)


async def run_finished(desk: VideoDesk, run_id: str) -> bool:
    finished = "SELECT finished_at IS NOT NULL FROM app.agent_runs WHERE id = $1"
    return bool(await desk.admin.fetchval(finished, uuid.UUID(run_id)))


async def in_state(desk: VideoDesk, version: uuid.UUID, status: str) -> bool:
    return bool((await desk.version(version))["status"] == status)


async def test_three_scenes_are_written_at_the_same_time_and_agent_runs_do_not_wait(
    desk: VideoDesk, harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    together, let_go = asyncio.Barrier(4), asyncio.Event()

    async def scene(request: DirectorRequest) -> DirectorReply:
        await together.wait()
        await let_go.wait()
        return await simulated(request)

    desk.director.will(Call.SCENE, scene, scene, scene)
    started = await desk.create()
    _, client = await signed_in(harness, seed_user, "owner", ("owner", None))
    task = await create_task(client, business_units["STOCK_VIDEO"])
    stop = asyncio.Event()
    worker = asyncio.create_task(desk.worker.run_forever(stop))
    try:
        async with asyncio.timeout(20):
            await together.wait()  # all three are being written
            run = (await start_run(client, task["id"], mode="PLAN_ONLY")).json()
            await until(lambda: run_finished(desk, run["id"]))
            assert (await desk.version(started.version_id))["status"] == "WRITING"
            let_go.set()
            await until(lambda: in_state(desk, started.version_id, "STILLS"))
    finally:
        let_go.set()
        stop.set()
        await worker


async def test_stopping_the_worker_does_not_wait_for_a_long_call(
    desk: VideoDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.worker.VIDEO_STOP_GRACE_SECONDS", 0.1)
    asked = asyncio.Event()

    async def endless(_: DirectorRequest) -> DirectorReply:
        asked.set()
        await asyncio.Event().wait()
        raise AssertionError

    desk.director.will(Call.PLAN, endless)
    started = await desk.create()
    stop = asyncio.Event()
    worker = asyncio.create_task(desk.worker.run_forever(stop))
    async with asyncio.timeout(10):
        await asked.wait()
        stop.set()
        await worker
    [row] = await desk.ledger(started.version_id)
    assert row["status"] == "RESERVED"  # settled in full when the lease ends


def test_the_script_has_three_sentences() -> None:
    assert SCRIPT.count(".") + SCRIPT.count("!") == 3


# ---------------------------------------------------------------- what only a mistake of ours can cause
async def test_a_version_that_cannot_be_read_does_not_hold_up_the_others(desk: VideoDesk) -> None:
    broken = await desk.create()
    await desk.steps.run_once()
    await desk.admin.execute(
        "UPDATE app.video_versions SET plan = $2 WHERE id = $1", broken.version_id, {"title": "Kopi"}
    )
    other = await desk.create()
    await desk.work()
    version = await desk.version(broken.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "WORKER_ERROR")
    assert (await desk.version(other.version_id))["status"] == "STILLS"


async def test_an_answer_that_cannot_be_stored_is_not_paid_three_times(
    desk: VideoDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_: Any) -> None:
        raise ValueError("no such column")

    started = await desk.create()
    monkeypatch.setattr("app.domains.video.calls.keep", refuse)
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "WORKER_ERROR")
    assert len(desk.director.requests) == 1
    [row] = await desk.ledger(started.version_id)
    assert (row["status"], row["cost_usd"]) == ("SETTLED", row["reserved_usd"])


async def test_an_answer_is_asked_again_when_the_database_was_away(
    desk: VideoDesk, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep, away = calls.keep, [OperationalError("COMMIT", {}, ConnectionResetError())]

    async def flaky(*given: Any) -> None:
        if away:
            raise away.pop()
        await keep(*given)

    started = await desk.create()
    monkeypatch.setattr("app.domains.video.calls.keep", flaky)
    assert await desk.steps.run_once()
    assert (await desk.version(started.version_id))["status"] == "PLANNING"
    harness.clock.advance(timedelta(minutes=5))
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    assert len(desk.director.asked(Call.PLAN)) == 2
