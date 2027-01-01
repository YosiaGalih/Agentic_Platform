"""Drafts of a caption (docs/phase-7/DESIGN.md section 5.8): one small call per draft, booked on the version
it is about. A draft is only text on a screen; a person decides what is published."""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.agents.pricing import worst_case_cost_for
from app.domains.video import limits
from app.domains.video.budget import call_lease
from app.domains.video.captions import CaptionWriter
from app.domains.video.director.base import Call, DirectorError
from app.domains.video.director.scripted import ScriptedDirector

from tests.conftest import Harness, SeedUser
from tests.support.agents import make_worker
from tests.support.assets import error_of, last_denial
from tests.support.creative import Member, member
from tests.support.stock import stock_events
from tests.support.video_desk import CALL_COST, VideoDesk, open_desk, reply

DRAFT = {"caption": "Pagi dimulai dari sini \u2615", "hashtags": ["#kopi", "pagi"]}


@pytest.fixture
async def desk(
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


def path(version: uuid.UUID) -> str:
    return f"/api/v1/stock/video-versions/{version}/caption"


async def ask(who: Member, version: uuid.UUID, platform: str = "tiktok") -> httpx.Response:
    return await who.client.post(path(version), json={"platform": platform})


async def latest(who: Member, version: uuid.UUID) -> dict[str, Any]:
    response = await who.client.get(path(version))
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def writer(desk: VideoDesk) -> CaptionWriter:
    return CaptionWriter(desk.worker.ctx)


async def calls_of(desk: VideoDesk, version: uuid.UUID) -> list[asyncpg.Record]:
    return [row for row in await desk.ledger(version) if row["agent_key"] == "video.caption"]


async def test_a_draft_is_written_for_a_finished_video(
    desk: VideoDesk, operator: Member, admin_db: asyncpg.Connection
) -> None:
    made = await desk.finished()
    assert (await operator.client.get(path(made.version_id))).json() is None
    asked = await ask(operator, made.version_id)
    assert asked.status_code == 200, asked.text
    waiting = asked.json()
    assert (waiting["status"], waiting["caption"], waiting["hashtags"]) == ("PENDING", None, [])

    desk.director.will(Call.CAPTION, json.dumps(DRAFT))
    assert await writer(desk).run_once() is True
    assert await writer(desk).run_once() is False

    done = await latest(operator, made.version_id)
    assert (done["id"], done["status"], done["platform"]) == (waiting["id"], "DONE", "tiktok")
    assert (done["caption"], done["hashtags"]) == ("Pagi dimulai dari sini \u2615", ["kopi", "pagi"])

    [question] = desk.director.asked(Call.CAPTION)
    assert question.task["script"].startswith("Matahari terbit")
    assert question.task["platform"] == "TikTok"
    assert "Matahari terbit" not in question.system
    [call] = await calls_of(desk, made.version_id)
    assert (call["status"], call["outcome"], call["cost_usd"]) == ("SETTLED", "ok", CALL_COST)
    assert call["requested_by"] == operator.user.id

    [(_, actor, recorded)] = await stock_events(
        admin_db, "video_project", made.project_id, "stock.video.caption_requested"
    )
    assert actor == operator.user.id
    assert recorded["platform"] == "tiktok"


async def test_one_draft_at_a_time(desk: VideoDesk, operator: Member) -> None:
    made = await desk.finished()
    first = (await ask(operator, made.version_id)).json()
    assert (await ask(operator, made.version_id)).json()["id"] == first["id"]
    assert error_of(await ask(operator, made.version_id, "facebook")) == (409, "CAPTION_IN_PROGRESS")
    await writer(desk).run_once()
    second = (await ask(operator, made.version_id, "facebook")).json()
    assert second["id"] != first["id"]
    assert (await latest(operator, made.version_id))["id"] == second["id"]


@pytest.mark.parametrize(
    "answer",
    [
        "Ini teksnya.",
        json.dumps({**DRAFT, "caption": "Klik www.contoh.test sekarang"}),
        json.dumps({**DRAFT, "caption": "Klik https://contoh.test"}),
        json.dumps({**DRAFT, "caption": "Ikuti @oranglain"}),
        json.dumps({**DRAFT, "caption": "Pesan di bit.ly/abc"}),
        json.dumps({**DRAFT, "caption": "Lihat menunya di kopi-kami.co.id"}),
        json.dumps({**DRAFT, "caption": "Pesan lewat WA 0812-3456-7890"}),
        json.dumps({**DRAFT, "caption": "Telepon +62 812 3456 7890"}),
        json.dumps({**DRAFT, "caption": "Es\u200bkopi"}),
        json.dumps({**DRAFT, "caption": "a" * 2300}),
        json.dumps({**DRAFT, "hashtags": ["dua kata"]}),
        json.dumps({**DRAFT, "perintah": "unggah"}),
    ],
)
async def test_an_answer_that_cannot_be_used_is_paid_and_not_shown(
    desk: VideoDesk, operator: Member, answer: str
) -> None:
    made = await desk.finished()
    await ask(operator, made.version_id)
    desk.director.will(Call.CAPTION, answer)
    await writer(desk).run_once()
    failed = await latest(operator, made.version_id)
    assert (failed["status"], failed["error_code"], failed["caption"]) == ("FAILED", "CAPTION_INVALID", None)
    assert failed["error"]
    assert [call["outcome"] for call in await calls_of(desk, made.version_id)] == ["invalid"]
    assert await writer(desk).run_once() is False  # no second call on its own


async def test_a_stored_plan_that_makes_no_sense_does_not_hold_up_the_rest(
    desk: VideoDesk, operator: Member, admin_db: asyncpg.Connection
) -> None:
    broken, fine = await desk.finished(), await desk.finished()
    for made in (broken, fine):
        await ask(operator, made.version_id)
        desk.harness.clock.advance(timedelta(seconds=1))
    async with admin_db.transaction():  # as after a rule became stricter
        await admin_db.execute("SET LOCAL session_replication_role = replica")
        await admin_db.execute(
            "UPDATE app.video_versions SET plan = '{\"lama\": 1}' WHERE id = $1", broken.version_id
        )
    desk.director.will(Call.CAPTION, json.dumps(DRAFT))
    while await writer(desk).run_once():
        pass
    assert (await latest(operator, broken.version_id))["error_code"] == "WORKER_ERROR"
    assert (await latest(operator, fine.version_id))["status"] == "DONE"


async def test_a_person_asks_for_so_many_drafts_an_hour(
    make_harness: Callable[..., Awaitable[Harness]],
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    harness = await make_harness(video_versions_per_user_per_hour=2)
    desk = await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])
    who = await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")
    made = await desk.finished()
    for _ in range(2):
        assert (await ask(who, made.version_id)).status_code == 200
        await writer(desk).run_once()
    assert error_of(await ask(who, made.version_id)) == (429, "RATE_LIMITED")


async def test_a_draft_stays_inside_the_limit_of_the_day(
    harness: Harness, desk: VideoDesk, operator: Member
) -> None:
    made = await desk.finished()
    spent = sum(call["cost_usd"] for call in await desk.ledger(made.version_id))
    worker = make_worker(harness, director=desk.director, video_daily_budget_usd=str(spent + Decimal("0.05")))
    await ask(operator, made.version_id)
    await CaptionWriter(worker.ctx).run_once()
    assert (await latest(operator, made.version_id))["error_code"] == "VIDEO_DAILY_BUDGET_EXCEEDED"
    assert desk.director.asked(Call.CAPTION) == []


async def test_a_model_that_declines_or_is_away(desk: VideoDesk, operator: Member) -> None:
    made = await desk.finished()
    await ask(operator, made.version_id)
    desk.director.will(Call.CAPTION, reply("", stop_reason="refusal"))
    await writer(desk).run_once()
    assert (await latest(operator, made.version_id))["error_code"] == "MODEL_REFUSED"

    await ask(operator, made.version_id)
    away = DirectorError("overloaded", transient=True, status=529)
    desk.director.will(Call.CAPTION, away, away, away)
    for _ in range(3):
        assert (await latest(operator, made.version_id))["status"] == "PENDING"
        assert await writer(desk).run_once() is True
        desk.harness.clock.advance(timedelta(minutes=5))
    assert (await latest(operator, made.version_id))["error_code"] == "MODEL_UNAVAILABLE"
    assert [call["cost_usd"] for call in (await calls_of(desk, made.version_id))[1:]] == [Decimal(0)] * 3


async def test_a_draft_stays_inside_the_limit_of_its_version(
    harness: Harness, desk: VideoDesk, operator: Member
) -> None:
    made = await desk.finished()
    spent = sum(call["cost_usd"] for call in await desk.ledger(made.version_id))
    worker = make_worker(
        harness, director=desk.director, video_version_budget_usd=str(spent + Decimal("0.05"))
    )
    await ask(operator, made.version_id)
    await CaptionWriter(worker.ctx).run_once()
    assert (await latest(operator, made.version_id))["error_code"] == "VIDEO_BUDGET_EXCEEDED"
    assert desk.director.asked(Call.CAPTION) == []


async def test_a_worker_that_died_is_replaced(
    desk: VideoDesk, operator: Member, admin_db: asyncpg.Connection
) -> None:
    made = await desk.finished()
    await ask(operator, made.version_id)

    async def dies(request: Any) -> Any:
        raise SystemExit

    desk.director.prepared[Call.CAPTION] = [dies]
    with pytest.raises(SystemExit):
        await writer(desk).run_once()
    assert (await latest(operator, made.version_id))["status"] == "RUNNING"
    assert await writer(desk).run_once() is False
    desk.harness.clock.advance(call_lease(desk.worker.ctx.settings) + timedelta(seconds=1))
    desk.director.will(Call.CAPTION, json.dumps(DRAFT))
    await writer(desk).run_once()
    assert (await latest(operator, made.version_id))["status"] == "DONE"
    lost, paid = await calls_of(desk, made.version_id)
    assert (lost["outcome"], lost["cost_usd"]) == ("abandoned", lost["reserved_usd"])
    assert paid["outcome"] == "ok"


async def test_the_pause_and_a_lost_permission_stop_a_draft(
    desk: VideoDesk, operator: Member, admin_db: asyncpg.Connection
) -> None:
    made = await desk.finished()
    await ask(operator, made.version_id)
    await desk.pause()
    assert await writer(desk).run_once() is False
    assert error_of(await ask(operator, made.version_id)) == (409, "AGENTS_PAUSED")
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = false")
    await admin_db.execute("UPDATE app.users SET status = 'SUSPENDED' WHERE id = $1", operator.user.id)
    await writer(desk).run_once()
    row = await admin_db.fetchrow("SELECT status, error_code FROM app.video_captions")
    assert row is not None
    assert tuple(row) == ("FAILED", "REQUESTER_NOT_AUTHORIZED")


async def test_the_simulator_does_not_write_for_a_real_video(
    harness: Harness, desk: VideoDesk, operator: Member
) -> None:
    made = await desk.finished()
    await ask(operator, made.version_id)
    simulator = make_worker(harness, director=ScriptedDirector())
    await CaptionWriter(simulator.ctx).run_once()
    assert (await latest(operator, made.version_id))["error_code"] == "ENGINE_CHANGED"


async def test_the_simulator_writes_for_its_own_video_for_free(
    harness: Harness, desk: VideoDesk, operator: Member
) -> None:
    desk.director.name = "scripted"
    made = await desk.finished()
    await ask(operator, made.version_id)
    await CaptionWriter(make_worker(harness, director=ScriptedDirector()).ctx).run_once()
    done = await latest(operator, made.version_id)
    assert done["status"] == "DONE"
    assert "simulasi" in done["caption"].lower()
    assert [call["cost_usd"] for call in await calls_of(desk, made.version_id)] == [Decimal(0)]


async def test_who_may_ask_and_for_what(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    desk: VideoDesk,
    admin_db: asyncpg.Connection,
) -> None:
    made = await desk.finished()
    auditor = await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")
    assert error_of(await ask(auditor, made.version_id)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, auditor.user.id) == (
        "permission_denied",
        "stock.video.caption",
        "stock.videos.generate",
    )
    assert (await auditor.client.get(path(made.version_id))).status_code == 200
    outsider = await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")
    assert error_of(await ask(outsider, made.version_id)) == (404, "NOT_FOUND")
    assert error_of(await outsider.client.get(path(made.version_id))) == (404, "NOT_FOUND")

    operator = await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")
    waiting = await desk.create()
    assert error_of(await ask(operator, waiting.version_id)) == (409, "VERSION_NOT_READY")
    assert error_of(await ask(operator, made.version_id, "youtube")) == (400, "VALIDATION_FAILED")


async def test_no_draft_is_asked_of_an_ai_that_is_not_installed(
    desk: VideoDesk, operator: Member, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = await desk.finished()
    monkeypatch.setitem(harness.settings.__dict__, "ai_installed", False)
    assert error_of(await ask(operator, made.version_id)) == (409, "AI_NOT_INSTALLED")


def test_what_a_call_reserves_is_small() -> None:
    most = worst_case_cost_for(
        "claude-opus-5-5", input_bytes=25_000, max_output_tokens=limits.MAX_OUTPUT_TOKENS["CAPTION"], images=0
    )
    assert most < Decimal("0.35")
