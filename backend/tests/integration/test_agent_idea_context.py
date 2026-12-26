"""What a stock idea may build on (docs/phase-6/DESIGN.md section 5.4): the unit's enabled marketplaces, its
latest idea titles and its best-selling clips, frozen into the run without a single figure; and an automated
run, which accepts only its automation's tools and proposals."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import asyncpg
import pytest
from app.domains.stock.best_sellers import BestSeller, best_sellers

from tests.conftest import Harness, SeedUser
from tests.integration.test_agent_stock_tools import idea_count, run_task, snapshot_of
from tests.integration.test_stock_reports import UNITS_HEADER, sale
from tests.support.agents import (
    SUBTASK,
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    run_detail,
    start_run,
)
from tests.support.creative import Member, member
from tests.support.eval_shapes import cases_unlike
from tests.support.royalties import COLUMNS, accepted, create_mapping, csv_file, posted
from tests.support.stock import AGENT_IDEA, create_idea, linked_item
from tests.support.stock_submissions import enable

WEEKLY = {"key": "stock_weekly_ideas", "tools": ["create_stock_idea_draft"], "max_proposals": 3}


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


async def post_sales(owner: Member, operator: Member, *sales: tuple[str, str, str]) -> None:
    """Posted royalty lines: (marketplace id, date, units)."""
    mapping = await create_mapping(operator, columns={**COLUMNS, "units": "Units"})
    rows = [sale(asset=asset, date=day, units=units) for asset, day, units in sales]
    await posted(operator, owner, csv_file(*rows, header=UNITS_HEADER), mapping)


# ---------------------------------------------------------------------- best sellers
async def test_best_sellers_are_ranked_by_units_inside_the_window(
    harness: Harness,
    owner: Member,
    operator: Member,
    admin_db: asyncpg.Connection,
    business_units: dict[str, Any],
) -> None:
    items = {}
    for key in ("A1", "A2", "A3", "A4"):
        submission = await accepted(owner, operator, admin_db, key)
        items[key] = uuid.UUID(submission["item_id"])
    await post_sales(
        owner,
        operator,
        ("A1", "2026-11-03", "2"),
        ("A1", "2026-11-20", "2"),
        ("A2", "2026-11-03", "7"),
        ("A3", "2026-11-03", "1"),
        ("A4", "2026-08-01", "50"),  # sold a lot, long ago
    )

    async def ranked(**options: Any) -> list[BestSeller]:
        async with harness.services.database.session(operator_context(operator)) as session:
            return await best_sellers(session, operator.unit, today=date(2026, 12, 1), **options)

    found = await ranked()
    assert [(row.item_id, row.units) for row in found] == [
        (items["A2"], 7),
        (items["A1"], 4),
        (items["A3"], 1),
    ]
    assert found[0].title
    assert found[0].keywords
    assert [row.item_id for row in await ranked(min_units=3)] == [items["A2"], items["A1"]]
    assert [row.item_id for row in await ranked(limit=1)] == [items["A2"]]


def operator_context(who: Member) -> Any:
    from app.infrastructure.db import RlsContext

    return RlsContext(user_id=who.user.id, business_unit_ids=frozenset({who.unit}))


# ---------------------------------------------------------------------- the frozen context
async def test_the_idea_context_holds_thirty_titles_and_five_sellers_at_most(
    harness: Harness, owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    for index in range(32):
        await create_idea(operator.client, operator.unit, title=f"Ide nomor {index}")
    sales = []
    for index in range(6):
        await accepted(owner, operator, admin_db, f"B{index}")
        sales.append((f"B{index}", harness.clock.now().date().isoformat(), str(index + 1)))
    await post_sales(owner, operator, *sales)
    task = await create_task(operator.client, operator.unit, "Ide klip musim hujan")
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, operator, task["id"], provider)

    snapshot = await snapshot_of(admin_db, run_id)
    assert [*cases_unlike(snapshot, "stock_idea"), *cases_unlike(snapshot, "umum")] == []
    context = snapshot["stock_idea_context"]
    assert set(context) == {"platforms", "recent_titles", "best_sellers"}
    assert context["platforms"] == ["adobe_stock"]
    assert context["recent_titles"] == [f"Ide nomor {index}" for index in range(31, 1, -1)]
    assert len(context["best_sellers"]) == 5
    assert all(set(row) == {"title", "keywords"} for row in context["best_sellers"])
    [request] = provider.requests
    assert "<recent_ideas>" in request.user_message
    assert "<stock_idea_context>" in request.system_prompt


async def test_best_sellers_stay_hidden_without_royalty_permission(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    operator: Member,
    admin_db: asyncpg.Connection,
) -> None:
    """What the model is shown never exceeds what the person asking may read."""
    from app.domains.stock import drafts

    await accepted(owner, operator, admin_db, "C1")
    await post_sales(owner, operator, ("C1", harness.clock.now().date().isoformat(), "4"))
    task = await create_task(operator.client, operator.unit, "Ide klip")
    for can_read_royalties, shown in ((True, 1), (False, 0)):
        async with harness.services.database.session(operator_context(operator)) as session:
            context = await drafts.stock_context(
                session,
                task_id=uuid.UUID(task["id"]),
                business_unit_id=operator.unit,
                can_edit=True,
                can_read=True,
                can_read_royalties=can_read_royalties,
                today=harness.clock.now().date(),
            )
        assert len(context["stock_idea_context"]["best_sellers"]) == shown


async def test_a_task_about_one_item_has_no_idea_context(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    """That task is about the item's metadata; with both blocks a long one would not fit the run budget."""
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    await linked_item(operator, admin_db, task["id"])
    run_id, _ = await run_task(harness, operator, task["id"], FakeProvider(plan(SUBTASK)))
    snapshot = await snapshot_of(admin_db, run_id)
    assert snapshot["stock_item"] is not None
    assert snapshot["stock_idea_context"] is None


async def test_a_task_outside_stock_work_has_no_idea_context(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    outsider = await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")
    task = await create_task(outsider.client, outsider.unit, "Ide klip untuk klien")
    run_id, _ = await run_task(harness, outsider, task["id"], FakeProvider(plan(SUBTASK)))
    assert (await snapshot_of(admin_db, run_id))["stock_idea_context"] is None


async def test_the_context_is_cleaned_of_invisible_characters(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    hidden = "Uap" + chr(0x202E) + " kopi" + chr(0x200B)
    await create_idea(operator.client, operator.unit)
    # Written before today's checks existed, or by a restore: the API itself refuses such a title.
    await admin_db.execute("UPDATE app.stock_ideas SET title = $1", hidden)
    task = await create_task(operator.client, operator.unit, "Ide klip")
    run_id, _ = await run_task(harness, operator, task["id"], FakeProvider(plan(SUBTASK)))
    assert (await snapshot_of(admin_db, run_id))["stock_idea_context"]["recent_titles"] == ["Uap kopi"]


# ---------------------------------------------------------------------- an automated run
async def automated_run(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection, provider: FakeProvider, **block: Any
) -> dict[str, Any]:
    """A run whose frozen snapshot carries the automation block the scheduler writes (Task 13)."""
    task = await create_task(operator.client, operator.unit, "Ide video stock minggu 53")
    response = await start_run(operator.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    await admin_db.execute(
        "UPDATE app.agent_runs SET input_snapshot = input_snapshot || $2 WHERE id = $1",
        uuid.UUID(run_id),
        {"automation": {**WEEKLY, **block}},
    )
    await drain(make_worker(harness, provider))
    return await run_detail(operator.client, run_id)


async def test_an_automated_plan_with_another_tool_is_denied_as_tool_not_allowed(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    provider = FakeProvider(plan(("create_stock_idea_draft", AGENT_IDEA), SUBTASK))
    detail = await automated_run(harness, operator, admin_db, provider)
    [request] = provider.requests
    assert [tool["name"] for tool in request.tools] == ["create_stock_idea_draft"]
    assert "at most 3 tool calls" in request.system_prompt
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert [step["policy_reason"] for step in detail["steps"]] == [None, "tool_not_allowed"]
    assert await idea_count(admin_db, operator.unit) == 0


async def test_a_fourth_idea_rejects_the_plan_and_stores_nothing(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    ideas = [("create_stock_idea_draft", {**AGENT_IDEA, "title": f"Ide {n}"}) for n in range(4)]
    detail = await automated_run(harness, operator, admin_db, FakeProvider(plan(*ideas)))
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert detail["steps"][3]["policy_reason"] == "tool_call_limit_exceeded"
    assert await idea_count(admin_db, operator.unit) == 0


async def test_an_automated_run_writes_its_three_ideas(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    ideas = [("create_stock_idea_draft", {**AGENT_IDEA, "title": f"Ide {n}"}) for n in range(3)]
    detail = await automated_run(harness, operator, admin_db, FakeProvider(plan(*ideas)))
    assert detail["run"]["status"] == "COMPLETED"
    assert await idea_count(admin_db, operator.unit) == 3


async def test_an_automated_run_with_an_unreadable_block_may_do_nothing(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    provider = FakeProvider(plan(("create_stock_idea_draft", AGENT_IDEA)))
    detail = await automated_run(harness, operator, admin_db, provider, tools=None)
    assert [request.tools for request in provider.requests] == [()]
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert await idea_count(admin_db, operator.unit) == 0


async def test_a_step_outside_the_automation_is_not_executed_even_if_it_was_planned(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    """The executor narrows again: a snapshot tampered with between planning and executing opens nothing."""
    task = await create_task(operator.client, operator.unit, "Ide klip")
    run_id = str((await start_run(operator.client, task["id"])).json()["id"])
    worker = make_worker(harness, FakeProvider(plan(SUBTASK)))
    assert await worker.run_once()  # planned; the step waits for its own job
    await admin_db.execute(
        "UPDATE app.agent_runs SET input_snapshot = input_snapshot || $2 WHERE id = $1",
        uuid.UUID(run_id),
        {"automation": WEEKLY},
    )
    await drain(worker)
    detail = await run_detail(operator.client, run_id)
    assert detail["run"]["status"] == "FAILED"
    assert await admin_db.fetchval("SELECT count(*) FROM app.tasks") == 1
    assert json.dumps(detail)
