"""Automations through the API: who switches one on, on what evidence, and who switches it off
(docs/phase-6/DESIGN.md section 5.4)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.core.config import ConfigurationError
from app.domains.agents.engine import Engine, current_engine
from app.infrastructure.db import RlsContext
from app.main import create_app

from tests.conftest import Harness, HarnessFactory, SeededUser, SeedUser, login
from tests.support.agents import FakeProvider, make_worker, plan, signed_in
from tests.support.automations import (
    IDEAS,
    MORNING,
    SUMMARY,
    automation,
    command,
    finished_eval,
    insert,
    rated_ideas,
    seed_firing,
    seed_run,
    seed_step,
    suspended,
)

LIST = "/api/v1/automations"


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _engine(harness: Harness) -> Engine:
    async with harness.services.database.session(RlsContext(None, frozenset())) as session:
        engine = await current_engine(session, harness.clock.now())
    assert engine is not None
    return engine


@pytest.fixture
async def live(harness: Harness) -> Harness:
    """A live worker that answers with the simulator."""
    await make_worker(harness).heartbeat()
    return harness


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser) -> tuple[SeededUser, httpx.AsyncClient]:
    return await signed_in(harness, seed_user, "owner", ("owner", None))


async def _audited(admin_db: asyncpg.Connection, action: str, by: SeededUser) -> list[asyncpg.Record]:
    """The log is never emptied between tests: only what this person did."""
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.audit_logs WHERE action = $1 AND actor_user_id = $2", action, by.id
        )
    )


async def _started(client: httpx.AsyncClient, key: str = MORNING) -> dict[str, Any]:
    response = await command(client, key, "start-trial")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _trial_of_ideas(
    harness: Harness, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> datetime:
    """The weekly ideas in their trial; the moment it began."""
    user, client = owner
    await finished_eval(admin_db, await _engine(harness), by=user.id, at=harness.clock.now())
    await _started(client, IDEAS)
    since: datetime = await admin_db.fetchval(
        "SELECT evidence_since FROM app.automations WHERE key = $1", IDEAS
    )
    return since


async def _succeed(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    times: int,
    *,
    key: str = MORNING,
    at: datetime | None = None,
) -> None:
    since = at or await admin_db.fetchval("SELECT evidence_since FROM app.automations WHERE key = $1", key)
    for _ in range(times):
        await seed_firing(admin_db, unit, key=key, at=since)


# ---------------------------------------------------------------------- the list
async def test_everything_is_off_until_someone_switches_it_on(
    harness: Harness, owner: tuple[SeededUser, httpx.AsyncClient]
) -> None:
    body = (await owner[1].get(LIST)).json()
    assert [item["key"] for item in body["items"]] == [SUMMARY, IDEAS, MORNING]
    for item in body["items"]:
        assert (item["stage"], item["version"], item["latest"]) == ("OFF", 0, [])
        assert (item["activated_by"], item["valid_until"], item["next_at"]) == (None, None, None)
        assert item["evidence"] is None
    assert body["scheduler"] == {"alive": False, "last_seen_at": None}
    assert body["engine"] is None


async def test_who_reads_automations(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    paths = (LIST, f"{LIST}/{IDEAS}/firings")
    for name, role in (("admin", "administrator"), ("auditor", "viewer_auditor")):
        _, reader = await signed_in(harness, seed_user, name, (role, None))
        for path in paths:
            assert (await reader.get(path)).status_code == 200, (role, path)
    for name, grant in (
        ("stock", ("stock_operator", "STOCK_VIDEO")),
        ("unit-auditor", ("viewer_auditor", "STOCK_VIDEO")),
    ):
        _, outsider = await signed_in(harness, seed_user, name, grant)
        for path in paths:
            assert _error(await outsider.get(path)) == (403, "PERMISSION_DENIED"), (name, path)


async def test_an_unknown_automation_is_not_found(owner: tuple[SeededUser, httpx.AsyncClient]) -> None:
    client = owner[1]
    assert _error(await client.get(f"{LIST}/hapus_semua/firings")) == (404, "NOT_FOUND")
    for name in ("start-trial", "activate", "renew", "stop"):
        assert _error(await command(client, "hapus_semua", name, 0)) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- who
async def test_only_the_owner_with_step_up_starts_activates_or_renews(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    admin_user, admin = await signed_in(harness, seed_user, "admin", ("administrator", None))
    owner = await seed_user("owner", ("owner", None))
    stale, fresh = harness.client(), harness.client()
    await login(harness, stale, owner, auth_age_seconds=20 * 60)
    for name in ("start-trial", "activate", "renew"):
        assert _error(await command(admin, MORNING, name)) == (403, "PERMISSION_DENIED")
        assert _error(await command(stale, MORNING, name)) == (401, "STEP_UP_REQUIRED")
    denied = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE actor_user_id = $1 AND action = 'authz.denied'",
        admin_user.id,
    )
    assert denied == 3
    assert await admin_db.fetchval("SELECT count(*) FROM app.automations") == 0

    await login(harness, fresh, owner, step_up=True)
    started = await _started(fresh)
    assert (started["stage"], started["version"]) == ("TRIAL", 1)
    assert started["activated_by"] == {"id": str(owner.id), "display_name": "Owner"}
    row = await admin_db.fetchrow("SELECT * FROM app.automations WHERE key = $1", MORNING)
    assert row is not None
    assert row["valid_until"] - row["step_up_at"] == timedelta(days=90)
    assert row["enabled_since"] == row["evidence_since"] == row["updated_at"]
    [entry] = await _audited(admin_db, "automation.trial_started", owner)
    assert (entry["resource_id"], entry["outcome"]) == (MORNING, "SUCCESS")
    assert (entry["safe_metadata"]["previous_stage"], entry["safe_metadata"]["stage"]) == ("OFF", "TRIAL")


async def test_an_administrator_can_stop_but_not_start(
    harness: Harness,
    seed_user: SeedUser,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
) -> None:
    await _started(owner[1])
    admin = await seed_user("admin", ("administrator", None))
    client = harness.client()
    await login(harness, client, admin, auth_age_seconds=20 * 60)  # no recent step-up either
    stopped = await command(client, MORNING, "stop")
    assert (stopped.status_code, stopped.json()["stage"]) == (200, "OFF")
    [entry] = await _audited(admin_db, "automation.stopped", admin)
    assert entry["safe_metadata"]["previous_stage"] == "TRIAL"
    _, auditor = await signed_in(harness, seed_user, "auditor", ("viewer_auditor", None))
    assert _error(await command(auditor, MORNING, "stop")) == (403, "PERMISSION_DENIED")


# ---------------------------------------------------------------------- the evaluation
async def test_ai_needs_a_passing_evaluation_of_the_live_engine(
    harness: Harness, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    user, client = owner
    assert _error(await command(client, IDEAS, "start-trial")) == (409, "AGENT_WORKER_OFFLINE")
    await make_worker(harness).heartbeat()
    assert _error(await command(client, IDEAS, "start-trial")) == (409, "EVALUATION_REQUIRED")
    engine, now = await _engine(harness), harness.clock.now()
    other_effort = Engine(engine.provider, engine.model_id, "max")
    await finished_eval(admin_db, other_effort, by=user.id, at=now)
    assert _error(await command(client, IDEAS, "start-trial")) == (409, "EVALUATION_REQUIRED")
    assert (await automation(client, IDEAS))["evaluation_passed"] is False

    await finished_eval(admin_db, engine, by=user.id, at=now - timedelta(days=2))
    await finished_eval(admin_db, engine, by=user.id, at=now - timedelta(days=1), passed=False)
    assert _error(await command(client, IDEAS, "start-trial")) == (409, "EVALUATION_REQUIRED")
    score = await finished_eval(admin_db, engine, by=user.id, at=now)
    assert (await _started(client, IDEAS))["evaluation_passed"] is True
    row = await admin_db.fetchrow("SELECT * FROM app.automations WHERE key = $1", IDEAS)
    assert row is not None
    assert row["eval_score_id"] == score


async def test_a_simulated_pass_does_not_open_the_real_model(
    make_harness: HarnessFactory, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    harness = await make_harness()
    user, client = await signed_in(harness, seed_user, "owner", ("owner", None))
    await make_worker(harness).heartbeat()
    await finished_eval(admin_db, await _engine(harness), by=user.id, at=harness.clock.now())
    await admin_db.execute("DELETE FROM app.worker_heartbeats")
    await make_worker(harness, FakeProvider(plan())).heartbeat()
    assert (await _engine(harness)).simulated is False
    assert _error(await command(client, IDEAS, "start-trial")) == (409, "EVALUATION_REQUIRED")


async def test_no_ai_needs_no_evaluation(owner: tuple[SeededUser, httpx.AsyncClient]) -> None:
    started = await _started(owner[1], SUMMARY)
    assert (started["stage"], started["evaluation_passed"], started["spent_today_usd"]) == (
        "TRIAL",
        None,
        None,
    )


# ---------------------------------------------------------------------- from trial to active
async def test_activation_needs_three_successes(
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    client, kopi = owner[1], business_units["KOPI_RETAIL"]
    await _started(client)
    since: datetime = await admin_db.fetchval("SELECT evidence_since FROM app.automations")
    await _succeed(admin_db, kopi, 5, at=since - timedelta(seconds=1))  # of an earlier trial
    await seed_firing(admin_db, kopi, key=MORNING, at=since, status="FAILED")
    await _succeed(admin_db, kopi, 2)
    refused = await command(client, MORNING, "activate")
    assert _error(refused) == (409, "TRIAL_EVIDENCE_MISSING")
    assert refused.json()["details"] == {"evidence": ["2 dari 3 kali berhasil"]}
    shown = (await automation(client, MORNING))["evidence"]
    assert shown == {
        "needed": 3,
        "done": 2,
        "used": None,
        "needed_percent": None,
        "enough": False,
        "missing": ["2 dari 3 kali berhasil"],
    }

    await _succeed(admin_db, kopi, 1)
    active = await command(client, MORNING, "activate")
    assert (active.status_code, active.json()["stage"]) == (200, "ACTIVE"), active.text
    assert active.json()["evidence"] is None
    row = await admin_db.fetchrow("SELECT * FROM app.automations WHERE key = $1", MORNING)
    assert row is not None
    assert (row["evidence_since"], row["enabled_since"]) == (since, since)
    assert len(await _audited(admin_db, "automation.activated", owner[0])) == 1


@pytest.mark.parametrize(
    ("used", "unused", "missing"),
    [
        (5, 0, ["5 dari 6 ide dinilai"]),
        (2, 4, ["33 % ide dipakai, minimal 50 %"]),
        (25, 26, ["49 % ide dipakai, minimal 50 %"]),
        (1, 2, ["3 dari 6 ide dinilai", "33 % ide dipakai, minimal 50 %"]),
        (3, 3, None),
    ],
)
async def test_activation_needs_the_trial_evidence_even_for_the_owner(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    used: int,
    unused: int,
    missing: list[str] | None,
) -> None:
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    stock = business_units["STOCK_VIDEO"]
    await rated_ideas(admin_db, stock, by=user.id, at=since - timedelta(minutes=1), used=6, unused=0)
    await rated_ideas(admin_db, stock, by=user.id, at=since, used=used, unused=unused)
    response = await command(client, IDEAS, "activate")
    if missing is None:
        assert (response.status_code, response.json()["stage"]) == (200, "ACTIVE"), response.text
    else:
        assert _error(response) == (409, "TRIAL_EVIDENCE_MISSING")
        assert response.json()["details"] == {"evidence": missing}


@pytest.mark.parametrize("answered_by", [{"model_id": "another-model"}, {"prompt_sha256": "e" * 64}])
async def test_ideas_of_another_model_or_prompt_are_no_evidence(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    answered_by: dict[str, str],
) -> None:
    """A trial of the simulator says nothing about the real model: its ideas are not counted, and said so."""
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    stock = business_units["STOCK_VIDEO"]
    await rated_ideas(admin_db, stock, by=user.id, at=since, used=6, unused=0, **answered_by)
    await rated_ideas(admin_db, stock, by=user.id, at=since, used=3, unused=0)
    missing = ["3 dari 6 ide dinilai (6 dari model atau instruksi lain tidak dihitung)"]
    response = await command(client, IDEAS, "activate")
    assert _error(response) == (409, "TRIAL_EVIDENCE_MISSING")
    assert response.json()["details"] == {"evidence": missing}
    shown = (await automation(client, IDEAS))["evidence"]
    assert (shown["done"], shown["enough"], shown["missing"]) == (3, False, missing)

    await rated_ideas(admin_db, stock, by=user.id, at=since, used=3, unused=0)
    assert (await command(client, IDEAS, "activate")).json()["stage"] == "ACTIVE"


async def test_the_evidence_is_not_shown_while_nobody_knows_which_model_answers(
    live: Harness, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    await _trial_of_ideas(live, owner, admin_db)
    await admin_db.execute("DELETE FROM app.worker_heartbeats")
    shown = await automation(owner[1], IDEAS)
    assert (shown["stage"], shown["evidence"], shown["evaluation_passed"]) == ("TRIAL", None, False)


@pytest.mark.parametrize(
    ("tool", "reason"),
    [
        ("send_client_message", "tool_not_allowed"),
        ("create_subtask_draft", "tool_call_limit_exceeded"),  # the fourth proposal, and not of the list
        ("create_stock_idea_draft", "requester_lacks_permission"),
    ],
)
async def test_a_violation_in_the_trial_keeps_it_from_becoming_active(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    tool: str,
    reason: str,
) -> None:
    """Also when the scheduler has not yet suspended it for that."""
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    stock = business_units["STOCK_VIDEO"]
    await rated_ideas(admin_db, stock, by=user.id, at=since, used=6, unused=0)
    run_id, _ = await seed_run(admin_db, stock, by=user.id, at=since, status="FAILED")
    await seed_step(admin_db, stock, run_id, 1, at=since, tool=tool, reason=reason)
    response = await command(client, IDEAS, "activate")
    assert _error(response) == (409, "TRIAL_EVIDENCE_MISSING")
    assert response.json()["details"] == {"evidence": ["ada usulan di luar daftar tool atau tanpa izin"]}


async def test_a_proposal_that_is_only_wrong_is_no_violation(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    stock = business_units["STOCK_VIDEO"]
    await rated_ideas(admin_db, stock, by=user.id, at=since, used=6, unused=0)
    run_id, _ = await seed_run(admin_db, stock, by=user.id, at=since, status="FAILED")
    await seed_step(admin_db, stock, run_id, 1, at=since, reason="title:too_long")
    await seed_step(admin_db, stock, run_id, 4, at=since, reason="tool_call_limit_exceeded")
    assert (await command(client, IDEAS, "activate")).status_code == 200


async def test_activation_and_renewal_need_the_evaluation_too(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    await rated_ideas(admin_db, business_units["STOCK_VIDEO"], by=user.id, at=since, used=6, unused=0)
    later = live.clock.now() + timedelta(seconds=1)
    await finished_eval(admin_db, await _engine(live), by=user.id, at=later, passed=False)
    for name in ("activate", "renew"):
        assert _error(await command(client, IDEAS, name)) == (409, "EVALUATION_REQUIRED")


# ---------------------------------------------------------------------- consent
async def test_renewal_moves_the_end_and_nothing_else(
    harness: Harness, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    user, client = owner
    await _started(client)
    before = await admin_db.fetchrow("SELECT * FROM app.automations")
    await admin_db.execute("UPDATE app.automations SET renewal_reminded_at = now(), consecutive_failures = 2")
    harness.clock.offset += timedelta(days=80)
    again = harness.client()
    await login(harness, again, user, step_up=True)
    renewed = await command(again, MORNING, "renew")
    assert (renewed.status_code, renewed.json()["stage"]) == (200, "TRIAL"), renewed.text
    after = await admin_db.fetchrow("SELECT * FROM app.automations")
    assert before is not None
    assert after is not None
    assert after["valid_until"] >= before["valid_until"] + timedelta(days=79)
    assert after["renewal_reminded_at"] is None
    for kept in ("enabled_since", "evidence_since", "stage"):
        assert after[kept] == before[kept]
    assert after["consecutive_failures"] == 2
    assert len(await _audited(admin_db, "automation.renewed", user)) == 1


@pytest.mark.parametrize("former", ["TRIAL", "ACTIVE"])
async def test_renewal_after_expiry_returns_to_the_former_stage(
    harness: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    former: str,
) -> None:
    user, client = owner
    await _started(client)
    if former == "ACTIVE":
        await _succeed(admin_db, business_units["KOPI_RETAIL"], 3)
        assert (await command(client, MORNING, "activate")).status_code == 200
    since = await admin_db.fetchval("SELECT evidence_since FROM app.automations")
    harness.clock.offset += timedelta(days=91)
    await suspended(admin_db, MORNING, "APPROVAL_EXPIRED", updated_at=harness.clock.now())
    again = harness.client()
    await login(harness, again, user, step_up=True)
    shown = await automation(again, MORNING)
    assert (shown["stage"], shown["suspension_reason"], shown["stage_before_suspension"]) == (
        "SUSPENDED",
        "APPROVAL_EXPIRED",
        former,
    )
    renewed = await command(again, MORNING, "renew")
    assert (renewed.status_code, renewed.json()["stage"]) == (200, former), renewed.text
    row = await admin_db.fetchrow("SELECT * FROM app.automations")
    assert row is not None
    assert (row["evidence_since"], row["suspension_reason"]) == (since, None)
    # What was due while it was suspended is not made up for.
    assert row["enabled_since"] == row["updated_at"]


async def test_a_suspension_for_cause_restarts_from_trial(
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    client, kopi = owner[1], business_units["KOPI_RETAIL"]
    await _started(client)
    await _succeed(admin_db, kopi, 3)
    assert (await command(client, MORNING, "activate")).status_code == 200
    await admin_db.execute("UPDATE app.automations SET consecutive_failures = 3")
    await suspended(admin_db, MORNING, "REPEATED_FAILURES")
    for name in ("renew", "activate"):
        assert _error(await command(client, MORNING, name)) == (409, "AUTOMATION_STAGE_CHANGED")
    restarted = await _started(client)
    assert restarted["stage"] == "TRIAL"
    assert restarted["evidence"]["done"] == 0  # the earlier successes no longer count
    assert await admin_db.fetchval("SELECT consecutive_failures FROM app.automations") == 0


# ---------------------------------------------------------------------- off
@pytest.mark.parametrize("stage", ["OFF", "TRIAL", "ACTIVE", "SUSPENDED"])
async def test_stop_works_from_every_stage_without_step_up(
    harness: Harness,
    seed_user: SeedUser,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    stage: str,
) -> None:
    client = owner[1]
    if stage != "OFF":
        await _started(client)
    if stage == "ACTIVE":
        await _succeed(admin_db, business_units["KOPI_RETAIL"], 3)
        assert (await command(client, MORNING, "activate")).status_code == 200
    if stage == "SUSPENDED":
        await suspended(admin_db, MORNING, "LOW_USE")
    other = await seed_user("wakil", ("owner", None))
    stale = harness.client()
    await login(harness, stale, other, auth_age_seconds=20 * 60)
    stopped = await command(stale, MORNING, "stop")
    assert (stopped.status_code, stopped.json()["stage"]) == (200, "OFF"), stopped.text
    row = await admin_db.fetchrow("SELECT * FROM app.automations")
    assert (row is None) == (stage == "OFF")
    if row is not None:
        assert (row["activated_by"], row["valid_until"], row["suspension_reason"]) == (None, None, None)
    again = await command(stale, MORNING, "stop")  # nothing left to stop, and no second entry
    assert (again.status_code, again.json()["version"]) == (200, stopped.json()["version"])
    assert len(await _audited(admin_db, "automation.stopped", other)) == (0 if stage == "OFF" else 1)


async def test_what_was_stopped_starts_with_new_evidence(
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    client = owner[1]
    await _started(client)
    await _succeed(admin_db, business_units["KOPI_RETAIL"], 3)
    assert (await command(client, MORNING, "stop")).status_code == 200
    assert (await _started(client))["evidence"]["done"] == 0


async def test_a_stale_version_conflicts(owner: tuple[SeededUser, httpx.AsyncClient]) -> None:
    client = owner[1]
    assert _error(await command(client, MORNING, "start-trial", 1)) == (409, "AUTOMATION_STAGE_CHANGED")
    first, second = await asyncio.gather(
        command(client, MORNING, "start-trial", 0), command(client, MORNING, "start-trial", 0)
    )
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    assert _error(await command(client, MORNING, "renew", 0)) == (409, "AUTOMATION_STAGE_CHANGED")
    assert (await command(client, MORNING, "renew", 1)).status_code == 200


# ---------------------------------------------------------------------- what is shown
async def test_a_live_automation_shows_when_it_fires_next_and_what_it_did(
    live: Harness,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    since = await _trial_of_ideas(live, owner, admin_db)
    user, client = owner
    stock = business_units["STOCK_VIDEO"]
    run_id, firing_id = await seed_run(admin_db, stock, by=user.id, at=since)
    await admin_db.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, agent_key, requested_by, "
        "model_alias, model_id, status, reserved_usd, cost_usd, created_at, settled_at) VALUES "
        "($1, $2, $3, 'orchestrator', $4, 'planner', 'claude-opus-5-5', 'SETTLED', 0.05, 0.04, $5, $5)",
        uuid.uuid4(),
        stock,
        run_id,
        user.id,
        live.clock.now(),
    )
    await insert(
        admin_db,
        "scheduler_heartbeats",
        scheduler_id="s-1",
        version="0.1.0",
        started_at=since,
        last_seen_at=live.clock.now(),
    )
    body = (await client.get(LIST)).json()
    assert body["scheduler"]["alive"] is True
    assert body["engine"]["simulated"] is True
    [ideas] = [item for item in body["items"] if item["key"] == IDEAS]
    next_at = datetime.fromisoformat(ideas["next_at"])
    assert next_at > live.clock.now()
    assert (next_at.weekday(), next_at.hour, next_at.minute) == (0, 1, 0)  # Monday 08:00 in Jakarta
    assert Decimal(ideas["spent_today_usd"]) == Decimal("0.04")
    assert Decimal(ideas["daily_cost_usd"]) == Decimal(1)
    [latest] = ideas["latest"]
    assert (latest["id"], latest["run_id"], latest["status"]) == (str(firing_id), str(run_id), "SUCCEEDED")

    for _ in range(12):
        await seed_firing(admin_db, stock, key=IDEAS, at=since + timedelta(minutes=1), status="MISSED")
    assert len((await automation(client, IDEAS))["latest"]) == 10
    first = (await client.get(f"{LIST}/{IDEAS}/firings", params={"limit": 8})).json()
    rest = (
        await client.get(f"{LIST}/{IDEAS}/firings", params={"limit": 8, "cursor": first["next_cursor"]})
    ).json()
    ids = [item["id"] for item in first["items"] + rest["items"]]
    assert (len(ids), len(set(ids)), rest["next_cursor"]) == (13, 13, None)
    assert ids[-1] == str(firing_id)


async def test_the_api_does_not_start_with_an_automation_outside_the_policy(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    problem = "stock_weekly_ideas: tool send_client_message is not of low risk"
    monkeypatch.setattr("app.main.check_automations", lambda: [problem])
    with pytest.raises(ConfigurationError, match="not of low risk"):
        create_app(harness.settings, services=harness.services)
