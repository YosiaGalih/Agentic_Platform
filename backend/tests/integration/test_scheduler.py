"""The scheduler process (docs/phase-6/DESIGN.md section 5.4), as its own database role on a clock the test
moves: what fires and when, who hears of it, what holds it back, and what makes it switch itself off."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from app.domains.agents.engine import engine_of
from app.domains.agents.providers.base import PlanRequest, PlanResponse
from app.domains.agents.providers.scripted import ScriptedProvider
from app.domains.automations import firing as firing_module
from app.domains.automations.gates import GO, Verdict
from app.domains.automations.registry import IDEAS_TASK_TEXT, IDEAS_TASK_TITLE
from app.domains.clients.numbering import JAKARTA
from app.scheduler import run_forever
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from tests.conftest import Harness, SeededUser, SeedUser
from tests.integration.test_agent_idea_context import post_sales
from tests.support.agents import SUBTASK, FakeProvider, drain, make_worker, plan
from tests.support.automations import (
    IDEAS,
    MORNING,
    STOP,
    SUMMARY,
    automation,
    close_day,
    finished_eval,
    firings_of,
    insert,
    live_automation,
    make_monitor,
    make_scheduler,
    notices,
    rated_ideas,
    seed_firing,
    seed_run,
    seed_step,
    set_clock,
    stage_of,
    told,
)
from tests.support.clients import accepted_project, create_client, ready_unit
from tests.support.creative import Member, member
from tests.support.evals import owner_client
from tests.support.finance import insert_cost
from tests.support.royalties import accepted
from tests.support.stock import AGENT_IDEA, create_idea
from tests.support.stock_submissions import enable


@dataclass(frozen=True)
class Office:
    """Two Owners, Finance and a cashier of the coffee shop, and the database an automation of the first Owner
    works in."""

    harness: Harness
    admin_db: asyncpg.Connection
    units: Mapping[str, uuid.UUID]
    owner: SeededUser
    partner: SeededUser
    finance: SeededUser
    cashier: SeededUser

    @property
    def now(self) -> datetime:
        return self.harness.clock.now()

    @property
    def kopi(self) -> uuid.UUID:
        return self.units["KOPI_RETAIL"]

    @property
    def stock(self) -> uuid.UUID:
        return self.units["STOCK_VIDEO"]

    async def switch_on(self, key: str, *, at: datetime | None = None, stage: str = "TRIAL") -> None:
        at = at or self.now - timedelta(days=1)
        await live_automation(self.admin_db, key, by=self.owner.id, at=at, stage=stage)

    async def close(self, day: date, *, at: datetime | None = None) -> uuid.UUID:
        return await close_day(self.admin_db, self.kopi, day, by=self.finance.id, at=at or self.now)

    async def passed(self, provider: str = "scripted", *, passed: bool = True) -> None:
        engine = engine_of(provider, self.harness.settings)
        await finished_eval(self.admin_db, engine, by=self.owner.id, at=self.now, passed=passed)

    async def monday(self, provider: Any | None = None) -> Any:
        """The clock at Monday 08:05 with the weekly ideas on since the day before, their evaluation passed
        and a worker that lives. Returns the worker."""
        today = self.now.astimezone(JAKARTA)
        opens = (today + timedelta(days=7 - today.weekday())).replace(hour=8, minute=5)
        set_clock(self.harness, opens - timedelta(days=1))
        await self.switch_on(IDEAS, at=self.now)
        await self.passed("scripted" if provider is None else provider.name)
        set_clock(self.harness, opens)
        worker = make_worker(self.harness, provider)
        await worker.heartbeat()
        return worker


@pytest.fixture
async def office(
    harness: Harness,
    admin_db: asyncpg.Connection,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
) -> Office:
    # Next week's Wednesday, 13:00: no calendar period is open, so a tick fires only what the test set up. By
    # the real time, the weekly ideas would fire as well in every run from Monday 08:00 to Tuesday 08:00.
    today = harness.clock.now().astimezone(JAKARTA)
    wednesday = today + timedelta(days=9 - today.weekday())
    set_clock(harness, wednesday.replace(hour=13, minute=0, second=0, microsecond=0))
    return Office(
        harness,
        admin_db,
        business_units,
        owner=await seed_user("pemilik", ("owner", None)),
        partner=await seed_user("mitra", ("owner", None)),
        finance=await seed_user("keuangan", ("finance", "KOPI_RETAIL")),
        cashier=await seed_user("kasir", ("sales_cs", "KOPI_RETAIL")),
    )


def people(*who: SeededUser) -> list[uuid.UUID]:
    return sorted((user.id for user in who), key=str)


def ideas(count: int = 3) -> PlanResponse:
    return plan(
        *[
            ("create_stock_idea_draft", AGENT_IDEA | {"title": f"{AGENT_IDEA['title']} {n}"})
            for n in range(count)
        ]
    )


async def audited(office: Office, action: str, key: str) -> list[asyncpg.Record]:
    """The audit events of ``action`` on the automation for this test's Owner."""
    return list(
        await office.admin_db.fetch(
            "SELECT * FROM app.audit_logs WHERE action = $1 AND resource_id = $2 AND actor_user_id = $3 "
            "ORDER BY seq",
            action,
            key,
            office.owner.id,
        )
    )


DAY = date(2026, 12, 24)


# ---------------------------------------------------------------------- the coffee shop's day
async def test_a_day_close_is_told_to_the_owner_in_trial_and_to_finance_when_active(office: Office) -> None:
    await office.switch_on(SUMMARY)
    await office.close(DAY)
    scheduler = make_scheduler(office.harness)

    await scheduler.tick()

    [firing] = await firings_of(office.admin_db, SUMMARY)
    assert (firing["period_key"], firing["stage"], firing["status"]) == ("2026-12-24", "TRIAL", "SUCCEEDED")
    [notice] = await notices(office.admin_db, "AUTOMATION_RESULT")
    assert notice["recipient_user_id"] == office.owner.id
    assert notice["business_unit_id"] == office.kopi
    assert notice["link_path"] == "/kopi/reports/2026-12-24"
    assert "24 Des 2026" in notice["title"]
    # No figure of the day is in it: whoever may see them opens the report.
    said = f"{notice['title']} {notice['body']}".replace("24 Des 2026", "")
    assert not re.search(r"\d|Rp", said)
    [event] = await audited(office, "automation.fired", SUMMARY)
    assert (event["actor_type"], event["business_unit_id"]) == ("SYSTEM", office.kopi)
    assert event["safe_metadata"]["period_key"] == "2026-12-24"

    await office.admin_db.execute("UPDATE app.automations SET stage = 'ACTIVE'")
    await office.close(DAY + timedelta(days=1))
    await scheduler.tick()

    latest = [n for n in await notices(office.admin_db, "AUTOMATION_RESULT") if n["id"] != notice["id"]]
    assert sorted((n["recipient_user_id"] for n in latest), key=str) == people(
        office.owner, office.partner, office.finance
    )


async def test_a_day_is_told_once(office: Office) -> None:
    await office.switch_on(SUMMARY)
    await office.close(DAY)
    for _ in range(3):
        await make_scheduler(office.harness).tick()
    assert len(await firings_of(office.admin_db, SUMMARY)) == 1
    assert len(await notices(office.admin_db, "AUTOMATION_RESULT")) == 1


async def test_a_day_closed_before_it_was_switched_on_stays_untold(office: Office) -> None:
    await office.switch_on(SUMMARY, at=office.now - timedelta(hours=1))
    await office.close(DAY, at=office.now - timedelta(hours=2))
    await make_scheduler(office.harness).tick()
    assert await firings_of(office.admin_db, SUMMARY) == []


async def test_forgotten_days_closed_together_are_told_three_a_day(office: Office) -> None:
    noon = office.now.astimezone(JAKARTA).replace(hour=12)  # far from the end of the day
    set_clock(office.harness, noon)
    await office.switch_on(SUMMARY)
    for days in range(4):
        await office.close(DAY - timedelta(days=days))
    scheduler = make_scheduler(office.harness)

    await scheduler.tick()

    rows = await firings_of(office.admin_db, SUMMARY)
    assert [(row["period_key"], row["status"], row["reason_code"]) for row in rows] == [
        ("2026-12-21", "SUCCEEDED", None),
        ("2026-12-22", "SUCCEEDED", None),
        ("2026-12-23", "SUCCEEDED", None),
        ("2026-12-24", "WAITING", "DAILY_LIMIT"),
    ]
    set_clock(office.harness, noon + timedelta(days=1))
    await scheduler.tick()
    assert (await firings_of(office.admin_db, SUMMARY))[3]["status"] == "SUCCEEDED"


async def test_a_failed_automation_never_touches_the_day_close(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    await office.switch_on(SUMMARY)
    close_id = await office.close(DAY)
    select = "SELECT * FROM app.kopi_day_closes WHERE id = $1"
    before = await office.admin_db.fetchrow(select, close_id)

    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("the text could not be written")

    monkeypatch.setitem(firing_module.CONTENT, SUMMARY, broken)
    report = await make_scheduler(office.harness).tick()

    assert report.failed == 1
    [firing] = await firings_of(office.admin_db, SUMMARY)
    assert (firing["status"], firing["reason_code"]) == ("FAILED", "INTERNAL_ERROR")
    assert await stage_of(office.admin_db, SUMMARY) == ("TRIAL", None, 1)
    assert await office.admin_db.fetchrow(select, close_id) == before
    assert await notices(office.admin_db, "AUTOMATION_RESULT") == []


# ---------------------------------------------------------------------- the weekly ideas
async def test_weekly_ideas_make_one_task_and_at_most_three_drafts(office: Office) -> None:
    worker = await office.monday()
    scheduler = make_scheduler(office.harness)

    await scheduler.tick()

    [firing] = await firings_of(office.admin_db, IDEAS)
    year, week, _ = office.now.astimezone(JAKARTA).isocalendar()
    assert (firing["period_key"], firing["status"]) == (f"{year}-W{week:02d}", "RUNNING")
    task = await office.admin_db.fetchrow("SELECT * FROM app.tasks")
    assert task["id"] == firing["task_id"]
    assert (
        task["title"] == f"Uji coba: {IDEAS_TASK_TITLE}"
    )  # everyone who sees the unit's tasks sees this one
    assert (task["description"], task["requested_by"]) == (IDEAS_TASK_TEXT, office.owner.id)
    assert (task["business_unit_id"], task["status"]) == (office.stock, "ASSIGNED")

    await scheduler.tick()  # the run is on its way: nothing to do
    assert len(await firings_of(office.admin_db, IDEAS)) == 1
    await drain(worker)
    await scheduler.tick()

    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("SUCCEEDED", None)
    assert firing["finished_at"] is not None
    drafts = await office.admin_db.fetchval("SELECT count(*) FROM app.stock_ideas")
    assert 1 <= drafts <= 3
    [notice] = await notices(office.admin_db, "AUTOMATION_RESULT")
    assert (notice["recipient_user_id"], notice["link_path"]) == (office.owner.id, f"/tasks/{task['id']}")
    assert f"{drafts} ide" in notice["title"]
    # The result is told once, by the scheduler: the worker leaves it to it.
    assert await notices(office.admin_db, "RUN_COMPLETED") == []
    assert await office.admin_db.fetchval("SELECT status FROM app.tasks") == "ASSIGNED"  # to be rated


async def test_the_task_of_an_active_automation_is_no_trial(office: Office) -> None:
    await office.monday()
    await office.admin_db.execute("UPDATE app.automations SET stage = 'ACTIVE'")
    await make_scheduler(office.harness).tick()
    assert await office.admin_db.fetchval("SELECT title FROM app.tasks") == IDEAS_TASK_TITLE


async def test_the_model_sees_no_figure_and_no_client(
    office: Office, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    harness, admin_db = office.harness, office.admin_db
    boss = await member(harness, seed_user, business_units, "bos", "owner", "STOCK_VIDEO")
    operator = await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")
    await enable(admin_db, operator)
    await create_idea(operator.client, operator.unit, title="Uap kopi pagi")
    await accepted(boss, operator, admin_db, "B1")
    await post_sales(boss, operator, ("B1", office.now.date().isoformat(), "731042"))
    await ready_unit(Member(boss.user, boss.client, office.units["CLIENT_SERVICES"]))
    await create_client(boss.client, office.units["CLIENT_SERVICES"], display_name="PT Rahasia Klien")
    provider = FakeProvider(ideas())
    worker = await office.monday(provider)

    await make_scheduler(harness).tick()
    await drain(worker)

    [request] = provider.requests
    assert [tool["name"] for tool in request.tools] == ["create_stock_idea_draft"]
    assert "Uap kopi pagi" in request.user_message
    assert IDEAS_TASK_TEXT in request.user_message
    assert "Uji coba" not in request.user_message  # the question is the one that was evaluated
    for hidden in ("731042", "Rahasia", "Rp", "USD", office.owner.display_name):
        assert hidden not in request.user_message + request.system_prompt


async def test_a_run_without_a_single_idea_has_failed(office: Office) -> None:
    worker = await office.monday(FakeProvider(plan(stop_reason="end_turn", text="Tidak ada ide.")))
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    await drain(worker)
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("FAILED", "NO_DRAFTS")
    assert (await stage_of(office.admin_db, IDEAS))[2] == 1


# ---------------------------------------------------------------------- the morning
async def low_stock(office: Office, count: int) -> None:
    await office.admin_db.execute(
        "WITH item AS (INSERT INTO app.kopi_items (id, business_unit_id, code, name, kind, base_unit, "
        "min_stock, status, created_by, created_at, updated_at) SELECT gen_random_uuid(), $1, 'BAHAN_' || n, "
        "'Bahan ' || n, 'BAHAN', 'GRAM', 10, 'ACTIVE', $2, now(), now() FROM generate_series(1, $3::int) n "
        "RETURNING id, business_unit_id) INSERT INTO app.kopi_stock_balances (item_id, business_unit_id, "
        "updated_at) SELECT id, business_unit_id, now() FROM item",
        office.kopi,
        office.owner.id,
        count,
    )


async def morning(office: Office) -> None:
    """Tomorrow 07:01, with the morning recommendations on for an hour."""
    tomorrow = office.now.astimezone(JAKARTA) + timedelta(days=1)
    set_clock(office.harness, tomorrow.replace(hour=7, minute=1))
    await office.switch_on(MORNING, at=office.now - timedelta(hours=1))


async def test_the_morning_notice_counts_per_unit(
    office: Office, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    boss = await member(office.harness, seed_user, business_units, "bos", "owner", "CLIENT_SERVICES")
    await ready_unit(boss)
    client = await create_client(boss.client, boss.unit)
    _, project = await accepted_project(office.harness, boss, boss, client)
    due = {"title": "Storyboard", "due_on": str(office.now.astimezone(JAKARTA).date())}
    added = await boss.client.post(f"/api/v1/client-projects/{project['id']}/milestones", json=due)
    assert added.status_code == 201, added.text
    await low_stock(office, 2)
    await morning(office)
    await office.admin_db.execute("UPDATE app.automations SET stage = 'ACTIVE'")

    await make_scheduler(office.harness).tick()

    rows = await notices(office.admin_db, "INSIGHTS_DAILY")
    assert sorted((row["recipient_user_id"] for row in rows), key=str) == people(
        office.owner, office.partner, boss.user
    )
    assert {row["title"] for row in rows} == {"3 rekomendasi pagi ini"}
    assert {row["body"] for row in rows} == {"Layanan klien 1 · Kopi 2"}
    assert {row["link_path"] for row in rows} == {"/insights"}
    [firing] = await firings_of(office.admin_db, MORNING)
    assert (firing["status"], firing["recommendation_count"]) == ("SUCCEEDED", 3)


async def test_the_morning_notice_counts_what_belongs_to_the_whole_company(office: Office) -> None:
    today = office.now.astimezone(JAKARTA).date()
    # For a month still to come: a month that is over, with a cost and no sale, would be one more.
    later = today + timedelta(days=40)
    unpaid = {"spent_on": later, "due_on": today, "paid_on": None, "payment_method": None}
    await insert_cost(office.admin_db, None, office.owner.id, **unpaid)
    await insert_cost(office.admin_db, office.kopi, office.owner.id, **unpaid)
    await morning(office)
    await office.admin_db.execute("UPDATE app.automations SET stage = 'ACTIVE'")

    await make_scheduler(office.harness).tick()

    rows = await notices(office.admin_db, "INSIGHTS_DAILY")
    assert {row["title"] for row in rows} == {"2 rekomendasi pagi ini"}
    assert {row["body"] for row in rows} == {"Kopi 1 · Bersama 1"}


async def test_a_quiet_morning_is_silent(office: Office) -> None:
    await morning(office)
    await make_scheduler(office.harness).tick()
    [firing] = await firings_of(office.admin_db, MORNING)
    assert (firing["status"], firing["recommendation_count"]) == ("SUCCEEDED", 0)
    assert await notices(office.admin_db, "INSIGHTS_DAILY") == []


# ---------------------------------------------------------------------- once, and in its window
async def test_two_schedulers_make_one_firing(office: Office) -> None:
    await office.monday()
    await office.switch_on(SUMMARY)
    await office.close(DAY)
    schedulers = [make_scheduler(office.harness, scheduler_id=f"test-{n}") for n in range(2)]
    for _ in range(2):
        reports = await asyncio.gather(*(scheduler.tick() for scheduler in schedulers))
        assert [report.errors for report in reports] == [0, 0]
    assert len(await firings_of(office.admin_db, IDEAS)) == 1
    assert await office.admin_db.fetchval("SELECT count(*) FROM app.agent_runs") == 1
    assert await office.admin_db.fetchval("SELECT count(*) FROM app.tasks") == 1
    assert len(await notices(office.admin_db, "AUTOMATION_RESULT")) == 1


async def test_a_window_missed_while_down_is_recorded_once(office: Office) -> None:
    await morning(office)
    set_clock(office.harness, office.now + timedelta(days=2, hours=6))  # after noon, two days later
    await low_stock(office, 1)
    for _ in range(2):
        await make_scheduler(office.harness).tick()
    rows = await firings_of(office.admin_db, MORNING)
    today = office.now.astimezone(JAKARTA).date()
    assert [(row["period_key"], row["status"]) for row in rows] == [
        ((today - timedelta(days=days)).isoformat(), "MISSED") for days in (2, 1, 0)
    ]
    assert await notices(office.admin_db, "INSIGHTS_DAILY") == []
    assert len(await audited(office, "automation.skipped", MORNING)) == 3


async def test_a_day_close_older_than_three_days_is_missed(office: Office) -> None:
    await office.switch_on(SUMMARY, at=office.now - timedelta(days=5))
    await office.close(DAY, at=office.now - timedelta(days=4))
    await make_scheduler(office.harness).tick()
    assert [row["status"] for row in await firings_of(office.admin_db, SUMMARY)] == ["MISSED"]
    assert await notices(office.admin_db, "AUTOMATION_RESULT") == []


PAUSE = "UPDATE app.agent_controls SET all_runs_paused = $1"


async def test_a_waiting_period_fires_when_the_switch_is_released(office: Office) -> None:
    await office.monday()
    scheduler = make_scheduler(office.harness)
    await office.admin_db.execute(PAUSE, True)
    await scheduler.tick()
    [waiting] = await firings_of(office.admin_db, IDEAS)
    assert (waiting["status"], waiting["reason_code"], waiting["task_id"]) == (
        "WAITING",
        "AGENTS_PAUSED",
        None,
    )
    await office.admin_db.execute(PAUSE, False)
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["id"], firing["status"], firing["reason_code"]) == (waiting["id"], "RUNNING", None)


async def test_a_switch_thrown_after_the_checks_leaves_no_task_behind(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is refused when it is made; the task made for it, and its audit event, go as well."""
    await office.monday()
    await office.admin_db.execute(PAUSE, True)

    async def passed_before(*_: Any, **__: Any) -> Verdict:
        return GO

    monkeypatch.setattr(firing_module, "check_gates", passed_before)
    report = await make_scheduler(office.harness).tick()

    assert (report.fired, report.failed, report.errors) == (0, 0, 0)
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"], firing["task_id"]) == ("WAITING", "AGENTS_PAUSED", None)
    assert await office.admin_db.fetchval("SELECT count(*) FROM app.tasks") == 0
    made = "SELECT count(*) FROM app.audit_logs WHERE action = 'task.create' AND actor_user_id = $1"
    assert await office.admin_db.fetchval(made, office.owner.id) == 0


@pytest.mark.parametrize(
    "trouble",
    [
        OperationalError("SELECT 1", {}, ConnectionError("gone")),
        ConnectionRefusedError("nobody listens"),  # what a new connection meets, as asyncpg raises it
        PoolTimeout("no connection came free"),
    ],
    ids=lambda trouble: type(trouble).__name__,
)
async def test_a_database_that_is_away_costs_no_period(
    office: Office, monkeypatch: pytest.MonkeyPatch, trouble: Exception
) -> None:
    """Trouble with the database is not the automation's failure: the period is tried again."""
    await office.switch_on(SUMMARY)
    await office.close(DAY)
    scheduler = make_scheduler(office.harness)
    tell = firing_module.CONTENT[SUMMARY]

    async def away(*_: Any, **__: Any) -> None:
        raise trouble

    monkeypatch.setitem(firing_module.CONTENT, SUMMARY, away)
    report = await scheduler.tick()
    assert (report.failed, report.errors) == (0, 1)
    assert await firings_of(office.admin_db, SUMMARY) == []

    monkeypatch.setitem(firing_module.CONTENT, SUMMARY, tell)
    await scheduler.tick()
    assert [row["status"] for row in await firings_of(office.admin_db, SUMMARY)] == ["SUCCEEDED"]
    assert await stage_of(office.admin_db, SUMMARY) == ("TRIAL", None, 0)


async def test_a_period_that_waited_too_long_is_skipped_with_its_reason(office: Office) -> None:
    worker = await office.monday()
    scheduler = make_scheduler(office.harness)
    await office.admin_db.execute(PAUSE, True)
    await scheduler.tick()
    set_clock(office.harness, office.now + timedelta(hours=24))
    await office.admin_db.execute(PAUSE, False)
    await worker.heartbeat()
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("SKIPPED", "AGENTS_PAUSED")
    assert (await stage_of(office.admin_db, IDEAS))[2] == 0  # waiting is no failure


async def test_a_stop_ends_what_was_waiting(office: Office) -> None:
    await office.monday()
    scheduler = make_scheduler(office.harness)
    await office.admin_db.execute(PAUSE, True)
    await scheduler.tick()
    await office.admin_db.execute(STOP)
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("SKIPPED", "NOT_LIVE")


# ---------------------------------------------------------------------- the gates
async def _spent(office: Office, amount: Decimal) -> None:
    """The automation's run of a week ago, billed today."""
    then = office.now - timedelta(days=7)
    run_id, _ = await seed_run(office.admin_db, office.stock, by=office.owner.id, at=then)
    await insert(
        office.admin_db,
        "model_usage_ledger",
        id=uuid.uuid4(),
        business_unit_id=office.stock,
        run_id=run_id,
        agent_key="orchestrator",
        requested_by=office.owner.id,
        model_alias="planner",
        model_id="claude-opus-5-5",
        status="SETTLED",
        reserved_usd=amount,
        cost_usd=amount,
        created_at=office.now,
        settled_at=office.now,
    )


@pytest.mark.parametrize(
    ("change", "stage", "firing"),
    [
        (STOP, "OFF", None),
        (
            "UPDATE app.business_units SET is_active = false WHERE code = 'STOCK_VIDEO'",
            "TRIAL",
            "UNIT_INACTIVE",
        ),
        ("UPDATE app.agent_controls SET all_runs_paused = true", "TRIAL", "AGENTS_PAUSED"),
        ("UPDATE app.agent_definitions SET is_enabled = false", "TRIAL", "AGENT_DISABLED"),
        ("DELETE FROM app.worker_heartbeats", "TRIAL", "AGENT_WORKER_OFFLINE"),
        (lambda office: _spent(office, Decimal(1)), "TRIAL", "COST_LIMIT"),
        ("UPDATE app.users SET status = 'SUSPENDED'", "SUSPENDED", "ACTIVATOR_NOT_AUTHORIZED"),
        ("DELETE FROM app.user_roles", "SUSPENDED", "ACTIVATOR_NOT_AUTHORIZED"),
        (
            "UPDATE app.automations SET valid_until = enabled_since + interval '1 minute'",
            "SUSPENDED",
            "APPROVAL_EXPIRED",
        ),
        ("UPDATE app.worker_heartbeats SET effort = 'high'", "SUSPENDED", "EVALUATION_REQUIRED"),
    ],
    ids=[
        "stage",
        "unit",
        "kill_switch",
        "agent_off",
        "worker_offline",
        "daily_cost",
        "activator_suspended",
        "role_revoked",
        "expired",
        "fingerprint_changed",
    ],
)
async def test_every_gate_stops_the_firing(
    office: Office, change: str | Callable[[Office], Any], stage: str, firing: str | None
) -> None:
    await office.monday()
    if callable(change):
        await change(office)
    else:
        await office.admin_db.execute(change)
    try:
        await make_scheduler(office.harness).tick()
    finally:
        await office.admin_db.execute("UPDATE app.business_units SET is_active = true")

    assert (await stage_of(office.admin_db, IDEAS))[:2] == (
        stage,
        firing if stage == "SUSPENDED" else None,
    )
    today = [row for row in await firings_of(office.admin_db, IDEAS) if row["period_key"] >= "2026-W"]
    today = [row for row in today if "-W" in row["period_key"]]
    # A suspension by the clock comes before the period is looked at; it is then no period of a live one.
    expected = {
        "OFF": [],
        "TRIAL": [("WAITING", firing)],
        "SUSPENDED": [] if firing == "APPROVAL_EXPIRED" else [("SKIPPED", firing)],
    }[stage]
    assert [(row["status"], row["reason_code"]) for row in today] == expected
    assert await office.admin_db.fetchval("SELECT count(*) FROM app.agent_jobs") == 0


# ---------------------------------------------------------------------- switching itself off
async def test_a_tool_outside_the_list_suspends_at_once(office: Office) -> None:
    provider = FakeProvider(plan(("create_stock_idea_draft", AGENT_IDEA), SUBTASK))
    worker = await office.monday(provider)
    await office.admin_db.execute("UPDATE app.automations SET stage = 'ACTIVE'")
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    await drain(worker)
    await scheduler.tick()

    assert await stage_of(office.admin_db, IDEAS) == ("SUSPENDED", "POLICY_VIOLATION", 1)
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("FAILED", "PLAN_REJECTED_BY_POLICY")
    assert await office.admin_db.fetchval("SELECT count(*) FROM app.stock_ideas") == 0
    assert await office.admin_db.fetchval("SELECT status FROM app.tasks") == "FAILED"


async def test_a_permission_the_worker_finds_missing_suspends_at_once(office: Office) -> None:
    worker = await office.monday()
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    roles = await office.admin_db.fetch(
        "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING *", office.owner.id
    )
    await drain(worker)
    await insert(office.admin_db, "user_roles", **dict(roles[0]))  # given back before the scheduler looks
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("FAILED", "REQUESTER_NOT_AUTHORIZED")
    assert (await stage_of(office.admin_db, IDEAS))[:2] == ("SUSPENDED", "ACTIVATOR_NOT_AUTHORIZED")


async def _failed_run(office: Office, code: str) -> None:
    """A run of the automation that ended with ``code``; its firing still says RUNNING."""
    _, firing_id = await seed_run(
        office.admin_db, office.stock, by=office.owner.id, at=office.now, status="FAILED", failure_code=code
    )
    async with office.admin_db.transaction():
        await office.admin_db.execute("SET LOCAL session_replication_role = replica")  # past the guard
        await office.admin_db.execute(
            "UPDATE app.automation_firings SET status = 'RUNNING', reason_code = NULL, finished_at = NULL "
            "WHERE id = $1",
            firing_id,
        )


async def test_three_failures_in_a_row_suspend_and_a_success_resets(office: Office) -> None:
    await office.switch_on(IDEAS)
    scheduler = make_scheduler(office.harness)
    for expected in (1, 2):
        await _failed_run(office, "MODEL_ERROR")
        await scheduler.tick()
        assert await stage_of(office.admin_db, IDEAS) == ("TRIAL", None, expected)

    run_id, firing_id = await seed_run(office.admin_db, office.stock, by=office.owner.id, at=office.now)
    await seed_step(office.admin_db, office.stock, run_id, 1, at=office.now)
    async with office.admin_db.transaction():
        await office.admin_db.execute("SET LOCAL session_replication_role = replica")
        await office.admin_db.execute(
            "UPDATE app.automation_firings SET status = 'RUNNING', finished_at = NULL WHERE id = $1",
            firing_id,
        )
    await scheduler.tick()
    assert await stage_of(office.admin_db, IDEAS) == ("TRIAL", None, 0)

    for _ in range(3):
        await _failed_run(office, "MODEL_ERROR")
        await scheduler.tick()
    assert await stage_of(office.admin_db, IDEAS) == ("SUSPENDED", "REPEATED_FAILURES", 3)


@pytest.mark.parametrize("code", ["AGENTS_PAUSED", "AGENT_DISABLED", "BUDGET_EXCEEDED", "TASK_CLOSED"])
async def test_what_people_or_limits_stopped_is_no_failure_of_the_automation(
    office: Office, code: str
) -> None:
    await office.switch_on(IDEAS)
    await _failed_run(office, code)
    await make_scheduler(office.harness).tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert (firing["status"], firing["reason_code"]) == ("FAILED", code)
    assert await stage_of(office.admin_db, IDEAS) == ("TRIAL", None, 0)


@pytest.mark.parametrize(("used", "stage"), [(2, "SUSPENDED"), (3, "TRIAL")])
async def test_low_use_suspends_after_ten_ratings(office: Office, used: int, stage: str) -> None:
    await office.switch_on(IDEAS)
    scheduler = make_scheduler(office.harness)
    await rated_ideas(
        office.admin_db, office.stock, by=office.owner.id, at=office.now, used=used, unused=7 - used
    )
    await scheduler.tick()
    assert (await stage_of(office.admin_db, IDEAS))[0] == "TRIAL"  # seven say too little
    await rated_ideas(office.admin_db, office.stock, by=office.owner.id, at=office.now, used=0, unused=3)
    await scheduler.tick()
    assert (await stage_of(office.admin_db, IDEAS))[:2] == (
        stage,
        "LOW_USE" if stage == "SUSPENDED" else None,
    )


async def test_every_owner_is_told_why_it_was_suspended(office: Office) -> None:
    await office.switch_on(SUMMARY, at=office.now - timedelta(days=90), stage="ACTIVE")

    await make_scheduler(office.harness).tick()

    rows = await notices(office.admin_db, "AUTOMATION_SUSPENDED")
    assert sorted((row["recipient_user_id"] for row in rows), key=str) == people(office.owner, office.partner)
    assert {row["title"] for row in rows} == {"Otomatisasi ditangguhkan: Ringkasan harian Kopi"}
    assert all("90 hari" in row["body"] for row in rows)
    assert {row["link_path"] for row in rows} == {"/agents/automations"}
    row = await office.admin_db.fetchrow("SELECT * FROM app.automations")
    assert (row["stage"], row["stage_before_suspension"]) == ("SUSPENDED", "ACTIVE")
    [event] = await audited(office, "automation.suspended", SUMMARY)
    assert (event["actor_type"], event["reason_code"]) == ("SYSTEM", "APPROVAL_EXPIRED")


async def test_renewal_is_reminded_seven_days_before_once(office: Office) -> None:
    await office.switch_on(SUMMARY, at=office.now - timedelta(days=82, hours=23))
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    assert await notices(office.admin_db, "AUTOMATION_SUSPENDED") == []
    set_clock(office.harness, office.now + timedelta(hours=2))
    for _ in range(2):
        await scheduler.tick()
    rows = await notices(office.admin_db, "AUTOMATION_SUSPENDED")
    assert sorted((row["recipient_user_id"] for row in rows), key=str) == people(office.owner, office.partner)
    assert {row["title"] for row in rows} == {"Izin otomatisasi hampir habis: Ringkasan harian Kopi"}
    assert (await stage_of(office.admin_db, SUMMARY))[0] == "TRIAL"


# ---------------------------------------------------------------------- tasks and money
async def test_automatic_tasks_close_when_rated_or_after_fourteen_days(office: Office) -> None:
    await office.switch_on(IDEAS)
    admin_db, start = office.admin_db, office.now
    await rated_ideas(admin_db, office.stock, by=office.owner.id, at=start, used=3, unused=0)
    run_id, _ = await seed_run(admin_db, office.stock, by=office.owner.id, at=start)
    for index in (1, 2):
        await seed_step(admin_db, office.stock, run_id, index, at=start)
    await admin_db.execute("UPDATE app.tasks SET status = 'ASSIGNED', created_at = $1", start)
    tasks = await admin_db.fetch(
        "SELECT r.id = $1 AS unrated, r.task_id FROM app.agent_runs r ORDER BY 1", run_id
    )
    rated, unrated = (row["task_id"] for row in tasks)
    scheduler = make_scheduler(office.harness)

    async def status(task_id: uuid.UUID) -> str:
        return str(await admin_db.fetchval("SELECT status FROM app.tasks WHERE id = $1", task_id))

    await scheduler.tick()
    assert (await status(rated), await status(unrated)) == ("COMPLETED", "ASSIGNED")
    set_clock(office.harness, start + timedelta(days=13, hours=23))
    await scheduler.tick()
    assert await status(unrated) == "ASSIGNED"
    set_clock(office.harness, start + timedelta(days=14, minutes=1))
    await scheduler.tick()
    assert await status(unrated) == "CANCELLED"
    said = await admin_db.fetch(
        "SELECT resource_id, reason_code, actor_type FROM app.audit_logs WHERE action = 'task.update' "
        "AND resource_id = ANY($1::text[]) ORDER BY seq",
        [str(rated), str(unrated)],
    )
    assert [tuple(row) for row in said] == [
        (str(rated), "drafts_rated", "SYSTEM"),
        (str(unrated), "drafts_not_rated", "SYSTEM"),
    ]


async def test_the_scheduler_leaves_peoples_tasks_alone(office: Office) -> None:
    task_id = uuid.uuid4()
    await insert(
        office.admin_db,
        "tasks",
        id=task_id,
        business_unit_id=office.stock,
        title="Tugas orang",
        task_type="GENERAL",
        status="ASSIGNED",
        priority=3,
        requested_by=office.owner.id,
        created_at=office.now - timedelta(days=60),
    )
    await office.switch_on(IDEAS)
    await make_scheduler(office.harness).tick()
    assert await office.admin_db.fetchval("SELECT status FROM app.tasks WHERE id = $1", task_id) == "ASSIGNED"


async def test_an_automatic_task_someone_took_over_is_theirs_to_close(office: Office) -> None:
    await office.switch_on(IDEAS)
    await rated_ideas(office.admin_db, office.stock, by=office.owner.id, at=office.now, used=3, unused=0)
    await office.admin_db.execute(
        "UPDATE app.tasks SET status = 'IN_PROGRESS', created_at = $1", office.now - timedelta(days=60)
    )
    await make_scheduler(office.harness).tick()
    assert await office.admin_db.fetchval("SELECT status FROM app.tasks") == "IN_PROGRESS"


async def _own_run(office: Office, task_id: uuid.UUID, status: str = "WAITING_APPROVAL") -> uuid.UUID:
    """A run a person started on the task."""
    run_id = uuid.uuid4()
    await insert(
        office.admin_db,
        "agent_runs",
        id=run_id,
        business_unit_id=office.stock,
        task_id=task_id,
        agent_key="orchestrator",
        agent_version=6,
        mode="PLAN_AND_EXECUTE",
        status=status,
        requested_by=office.owner.id,
        requester_mfa=True,
        idempotency_key=f"own-{run_id}",
        request_fingerprint="a" * 64,
        model_alias="planner",
        prompt_version="orchestrator.v6",
        prompt_sha256="a" * 64,
        input_snapshot={},
        created_at=office.now,
        updated_at=office.now,
    )
    return run_id


async def test_a_task_waits_for_the_run_a_person_started_on_it(office: Office) -> None:
    """Rated, or failed: closing it under a run that is still going would say something untrue."""
    admin_db = office.admin_db
    await office.switch_on(IDEAS)
    await rated_ideas(admin_db, office.stock, by=office.owner.id, at=office.now, used=3, unused=0)
    rated = await admin_db.fetchval("SELECT id FROM app.tasks")
    await _failed_run(office, "MODEL_ERROR")
    failed = await admin_db.fetchval("SELECT id FROM app.tasks WHERE id <> $1", rated)
    await admin_db.execute("UPDATE app.tasks SET status = 'ASSIGNED'")
    run_id = await _own_run(office, rated)
    await _own_run(office, failed)
    scheduler = make_scheduler(office.harness)

    async def statuses() -> list[str]:
        rows = await admin_db.fetch("SELECT status FROM app.tasks ORDER BY id <> $1", rated)
        return [row["status"] for row in rows]

    await scheduler.tick()
    assert await statuses() == ["ASSIGNED", "ASSIGNED"]
    failures = "SELECT count(*) FROM app.automation_firings WHERE status = 'FAILED'"
    assert await admin_db.fetchval(failures) == 1  # the period is settled all the same
    await admin_db.execute("UPDATE app.agent_runs SET status = 'COMPLETED' WHERE id = $1", run_id)
    await scheduler.tick()
    assert await statuses() == ["COMPLETED", "ASSIGNED"]


async def test_a_failed_run_leaves_a_task_someone_took_over_alone(office: Office) -> None:
    await office.switch_on(IDEAS)
    await _failed_run(office, "MODEL_ERROR")
    await office.admin_db.execute("UPDATE app.tasks SET status = 'IN_PROGRESS'")
    await make_scheduler(office.harness).tick()
    assert await office.admin_db.fetchval("SELECT status FROM app.tasks") == "IN_PROGRESS"


async def test_the_ideas_a_worker_wrote_count_as_evidence_once_rated(
    office: Office, seed_user: SeedUser
) -> None:
    """The model and the prompt the worker records are those the evidence is counted by."""
    worker = await office.monday()
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    await drain(worker)
    await scheduler.tick()
    steps = await office.admin_db.fetch("SELECT id FROM app.tool_executions WHERE status = 'SUCCEEDED'")
    assert steps
    for step in steps:
        await insert(
            office.admin_db,
            "agent_draft_feedback",
            id=uuid.uuid4(),
            business_unit_id=office.stock,
            step_id=step["id"],
            verdict="USED",
            source="BUTTON",
            decided_by=office.owner.id,
            decided_at=office.now,
            version=1,
        )
    _, client = await owner_client(office.harness, seed_user)
    assert (await automation(client, IDEAS))["evidence"]["done"] == len(steps)


async def test_the_budget_warning_is_sent_once_a_day_at_eighty_percent(office: Office) -> None:
    noon = office.now.astimezone(JAKARTA).replace(hour=12)
    set_clock(office.harness, noon)
    await office.switch_on(IDEAS)
    scheduler = make_scheduler(office.harness, agent_daily_budget_usd=Decimal(5))
    await _spent(office, Decimal("3.99"))
    await scheduler.tick()
    assert await notices(office.admin_db, "BUDGET_WARNING") == []
    await _spent(office, Decimal("0.01"))
    for _ in range(2):
        await scheduler.tick()
    rows = await notices(office.admin_db, "BUDGET_WARNING")
    assert sorted((row["recipient_user_id"] for row in rows), key=str) == people(office.owner, office.partner)
    assert {row["link_path"] for row in rows} == {"/agents"}
    assert "80 %" in rows[0]["title"]
    assert "5.00" in rows[0]["body"]

    set_clock(office.harness, noon + timedelta(days=1))
    await scheduler.tick()
    assert len(await notices(office.admin_db, "BUDGET_WARNING")) == 2  # a new day, nothing spent
    await _spent(office, Decimal(4))
    await scheduler.tick()
    assert len(await notices(office.admin_db, "BUDGET_WARNING")) == 4


# ---------------------------------------------------------------------- the process
async def test_one_broken_automation_does_not_stop_the_others(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    await office.switch_on(SUMMARY)
    await office.close(DAY)
    # A firing without its run: something the code does not expect.
    await office.switch_on(IDEAS)
    await seed_firing(office.admin_db, office.stock, key=IDEAS, at=office.now, status="RUNNING")

    report = await make_scheduler(office.harness).tick()

    assert report.errors == 1
    assert [row["status"] for row in await firings_of(office.admin_db, SUMMARY)] == ["SUCCEEDED"]


async def test_the_scheduler_shows_that_it_is_alive(
    office: Office, seed_user: SeedUser, tmp_path: Path
) -> None:
    async def alive(client: Any) -> bool:
        return bool((await client.get("/api/v1/automations")).json()["scheduler"]["alive"])

    _, client = await owner_client(office.harness, seed_user)
    assert not await alive(client)
    beat = tmp_path / "beat"
    scheduler = make_scheduler(office.harness, scheduler_heartbeat_file=str(beat))
    stop = asyncio.Event()
    running = asyncio.create_task(run_forever(scheduler, make_monitor(office.harness), stop))
    for _ in range(200):
        if beat.exists():  # written last
            break
        await asyncio.sleep(0.05)
    assert await alive(client)
    stop.set()
    async with asyncio.timeout(5):
        await running
    office.harness.clock.advance(timedelta(minutes=3))
    assert not await alive(client)
    assert (await automation(client, SUMMARY))["stage"] == "OFF"


async def test_an_answer_is_told_even_if_the_automation_was_stopped_after_it(office: Office) -> None:
    """The ideas are there: whoever switched it on hears of them, whatever became of the automation."""

    async def answer(request: PlanRequest) -> PlanResponse:
        return await ScriptedProvider().plan(request)

    worker = await office.monday(FakeProvider(answer))
    scheduler = make_scheduler(office.harness)
    await scheduler.tick()
    await drain(worker)
    await office.admin_db.execute(STOP)
    await scheduler.tick()
    [firing] = await firings_of(office.admin_db, IDEAS)
    assert firing["status"] == "SUCCEEDED"
    assert await told(office.admin_db, "AUTOMATION_RESULT") == [office.owner.id]
