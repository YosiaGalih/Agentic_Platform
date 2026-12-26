"""Used / not used: what people say about the agent's drafts, by a button or by what they do with the draft
(docs/phase-6/DESIGN.md section 5.2)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.agents.ratings import Verdict, rated_since
from app.infrastructure.db import RlsContext

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    run_detail,
    signed_in,
    start_run,
)
from tests.support.automations import IDEAS as WEEKLY_IDEAS
from tests.support.automations import live_automation, seed_firing
from tests.support.clients import create_client
from tests.support.creative import (
    AGENT_BRIEF,
    PROJECTS,
    Member,
    agent_scene,
    approve_brief,
    insert_asset,
    member,
    request_render,
    video_task,
)
from tests.support.stock import AGENT_IDEA, AGENT_METADATA, IDEAS, ITEMS, create_idea, linked_item

USED = {"verdict": "USED", "expected_version": 0}
QUESTION = {"kind": "CLARIFICATION", "text": "Halo, format video apa yang Anda butuhkan?"}
NOT_USED = {"verdict": "NOT_USED", "reason": "INACCURATE", "expected_version": 0}


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@dataclass(frozen=True)
class Draft:
    run_id: str
    step: dict[str, Any]

    @property
    def path(self) -> str:
        return f"/api/v1/agent-runs/{self.run_id}/steps/{self.step['id']}/feedback"

    @property
    def output(self) -> dict[str, Any]:
        return dict(self.step["output"])


async def _run(
    harness: Harness,
    requester: Member,
    task_id: str,
    *proposals: tuple[str, Any],
    mode: str = "PLAN_AND_EXECUTE",
) -> list[Draft]:
    response = await start_run(requester.client, task_id, mode=mode)
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    await drain(make_worker(harness, FakeProvider(plan(*proposals))))
    return [Draft(run_id, step) for step in (await run_detail(requester.client, run_id))["steps"]]


async def _ideas(harness: Harness, requester: Member, count: int = 1) -> list[Draft]:
    """Ideas proposed by the agent in one run."""
    task = await create_task(requester.client, requester.unit, "Ide klip musim hujan")
    proposals = [("create_stock_idea_draft", AGENT_IDEA | {"title": f"Hujan {n}"}) for n in range(count)]
    return await _run(harness, requester, task["id"], *proposals)


async def _rating(client: httpx.AsyncClient, draft: Draft) -> dict[str, Any] | None:
    steps = (await run_detail(client, draft.run_id))["steps"]
    [step] = [step for step in steps if step["id"] == draft.step["id"]]
    return dict(step["feedback"]) if step["feedback"] else None


async def _audited(admin_db: asyncpg.Connection, draft: Draft) -> list[tuple[str, dict[str, Any]]]:
    rows = await admin_db.fetch(
        "SELECT outcome, safe_metadata FROM app.audit_logs WHERE action = 'agent.draft.feedback' "
        "AND resource_id = $1 ORDER BY seq",
        draft.step["id"],
    )
    return [(row["outcome"], dict(row["safe_metadata"])) for row in rows]


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


# ---------------------------------------------------------------------- the button
async def test_a_person_with_the_tools_permission_rates_a_draft_and_may_change_it(
    harness: Harness, operator: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    [draft] = await _ideas(harness, operator)
    assert draft.step["feedback"] is None
    assert draft.step["can_rate"] is True

    body = NOT_USED | {"note": "Sudah pernah dibuat bulan lalu."}
    response = await operator.client.put(draft.path, json=body)
    assert response.status_code == 200, response.text
    first = response.json()
    assert {key: first[key] for key in ("verdict", "reason", "note", "source", "version")} == {
        "verdict": "NOT_USED",
        "reason": "INACCURATE",
        "note": "Sudah pernah dibuat bulan lalu.",
        "source": "BUTTON",
        "version": 1,
    }
    assert first["decided_by"] == {"id": str(operator.user.id), "display_name": operator.user.display_name}
    assert await _rating(operator.client, draft) == first

    assert _error(await owner.client.put(draft.path, json=USED)) == (409, "VERSION_CONFLICT")
    response = await owner.client.put(draft.path, json=USED | {"expected_version": 1})
    assert response.status_code == 200, response.text
    second = response.json()
    assert (second["verdict"], second["reason"], second["note"], second["version"]) == ("USED", None, None, 2)
    assert second["decided_by"]["id"] == str(owner.user.id)

    said = await _audited(admin_db, draft)
    assert [outcome for outcome, _ in said] == ["SUCCESS", "SUCCESS"]
    assert said[0][1] == {
        "tool": "create_stock_idea_draft",
        "verdict": "NOT_USED",
        "reason": "INACCURATE",
        "source": "BUTTON",
        "previous_verdict": None,
        "version": 1,
    }  # never the note: it is a person's own words
    assert (said[1][1]["verdict"], said[1][1]["previous_verdict"]) == ("USED", "NOT_USED")


async def test_a_person_without_it_is_denied_and_audited(
    harness: Harness, operator: Member, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    [draft] = await _ideas(harness, operator)
    auditor, reader = await signed_in(harness, seed_user, "auditor", ("viewer_auditor", None))
    [step] = (await run_detail(reader, draft.run_id))["steps"]
    assert step["can_rate"] is False
    assert _error(await reader.put(draft.path, json=USED)) == (403, "PERMISSION_DENIED")
    assert await _rating(operator.client, draft) is None
    denied = await admin_db.fetchrow(
        "SELECT resource_id, business_unit_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND actor_user_id = $1",
        auditor.id,
    )
    assert denied is not None
    assert (denied["resource_id"], denied["business_unit_id"]) == (draft.step["id"], operator.unit)
    assert denied["safe_metadata"]["attempted_action"] == "agent.draft.feedback"
    assert denied["safe_metadata"]["permission"] == "stock.edit"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"verdict": "NOT_USED", "expected_version": 0}, "reason"),
        ({"verdict": "USED", "reason": "STYLE", "expected_version": 0}, "reason"),
        ({"verdict": "USED", "note": "bagus", "expected_version": 0}, "note"),
        ({"verdict": "MAYBE", "expected_version": 0}, "verdict"),
        ({"verdict": "NOT_USED", "reason": "MAHAL", "expected_version": 0}, "reason"),
        ({"verdict": "USED"}, "expected_version"),
        ({"verdict": "USED", "expected_version": -1}, "expected_version"),
        (USED | {"decided_by": str(uuid.uuid4())}, "decided_by"),
    ],
)
async def test_not_used_needs_a_reason_and_used_takes_none(
    harness: Harness, operator: Member, body: dict[str, Any], field: str
) -> None:
    [draft] = await _ideas(harness, operator)
    response = await operator.client.put(draft.path, json=body)
    assert _error(response) == (400, "VALIDATION_FAILED")
    assert field in response.text
    assert await _rating(operator.client, draft) is None


@pytest.mark.parametrize(
    "note", ["x" * 301, "halo" + chr(0x202E), "nol" + chr(0), "tak" + chr(0x200B) + "terlihat"]
)
async def test_a_hidden_character_or_a_long_note_is_refused(
    harness: Harness, operator: Member, note: str
) -> None:
    [draft] = await _ideas(harness, operator)
    response = await operator.client.put(draft.path, json=NOT_USED | {"note": note})
    assert _error(response) == (400, "VALIDATION_FAILED")
    blank = await operator.client.put(draft.path, json=NOT_USED | {"note": "   "})
    assert (blank.status_code, blank.json()["note"]) == (200, None)


async def test_only_succeeded_low_risk_steps_can_be_rated(
    harness: Harness, operator: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Ide klip")
    [proposed] = await _run(
        harness, operator, task["id"], ("create_stock_idea_draft", AGENT_IDEA), mode="PLAN_ONLY"
    )
    refused = await create_task(operator.client, operator.unit, "Ide klip lain")
    [denied] = await _run(harness, operator, refused["id"], ("drop_table", {}))
    [draft] = await _ideas(harness, operator)
    risky = uuid.uuid4()
    await admin_db.execute(  # a message a person approved and the platform recorded as sent
        "INSERT INTO app.tool_executions (id, business_unit_id, run_id, step_index, tool_name, tool_version, "
        "risk_level, requires_approval, input, input_hash, policy_decision, status, idempotency_key, "
        "created_at) SELECT $1, business_unit_id, run_id, 2, 'send_client_message', 1, 'MEDIUM', true, "
        "'{}'::jsonb, input_hash, 'REQUIRES_APPROVAL', 'SUCCEEDED', 'step-2', now() "
        "FROM app.tool_executions WHERE id = $2",
        risky,
        uuid.UUID(draft.step["id"]),
    )
    for other in (proposed, denied, Draft(draft.run_id, {"id": str(risky)})):
        [step] = [
            step
            for step in (await run_detail(owner.client, other.run_id))["steps"]
            if step["id"] == other.step["id"]
        ]
        assert step["can_rate"] is False
        assert _error(await owner.client.put(other.path, json=USED)) == (409, "NOT_A_DRAFT")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_draft_feedback") == 0


async def test_another_units_step_is_not_found(
    harness: Harness, operator: Member, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    [draft] = await _ideas(harness, operator)
    [other] = await _ideas(harness, operator)
    outsider = await member(
        harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES"
    )
    assert _error(await outsider.client.put(draft.path, json=USED)) == (404, "NOT_FOUND")
    mixed = Draft(other.run_id, draft.step)  # a step of another run
    assert _error(await operator.client.put(mixed.path, json=USED)) == (404, "NOT_FOUND")
    unknown = Draft(draft.run_id, {"id": str(uuid.uuid4())})
    assert _error(await operator.client.put(unknown.path, json=USED)) == (404, "NOT_FOUND")


async def test_of_two_first_ratings_at_once_one_is_told_to_reload(
    harness: Harness, operator: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    [draft] = await _ideas(harness, operator)
    answers = await asyncio.gather(
        operator.client.put(draft.path, json=NOT_USED), owner.client.put(draft.path, json=USED)
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    [kept] = [answer.json() for answer in answers if answer.status_code == 200]
    assert await _rating(operator.client, draft) == kept
    assert len(await _audited(admin_db, draft)) == 1


# ---------------------------------------------------------------------- what people do with a draft
Prepared = tuple[Draft, Callable[[], Awaitable[httpx.Response]], Member, tuple[str, str]]


async def _prepare(
    action: str,
    harness: Harness,
    seed_user: SeedUser,
    units: dict[str, uuid.UUID],
    owner: Member,
    admin_db: asyncpg.Connection,
) -> Prepared:
    """A draft of the agent, the request that uses it, who makes it, and the row that request writes."""
    if action in ("accept_idea", "discard_idea", "adopt_metadata"):
        operator = await member(harness, seed_user, units, "stok", "stock_operator", "STOCK_VIDEO")
        client = operator.client
        if action == "adopt_metadata":
            task = await create_task(client, operator.unit, "Metadata klip barista")
            item = await linked_item(operator, admin_db, task["id"])
            [draft] = await _run(harness, operator, task["id"], ("draft_stock_metadata", AGENT_METADATA))
            version = draft.output["metadata_version_id"]
            adopt = f"{ITEMS}/{item['id']}/metadata-versions/{version}/adopt"
            return (
                draft,
                lambda: client.post(adopt),
                operator,
                ("stock_metadata_versions", f"adopted_from_id = '{version}'"),
            )
        [draft] = await _ideas(harness, operator)
        idea = draft.output["idea_id"]
        move = "accept" if action == "accept_idea" else "discard"
        return (
            draft,
            lambda: client.post(f"{IDEAS}/{idea}/{move}", json={"expected_version": 1}),
            operator,
            ("stock_ideas", f"id = '{idea}'"),
        )
    creative = await member(harness, seed_user, units, "kreatif", "creative_operator", "CLIENT_SERVICES")
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, project = await video_task(creative, clip)
    if action == "approve_brief":
        [draft] = await _run(harness, creative, task["id"], ("draft_creative_brief", AGENT_BRIEF))
        brief = draft.output["brief_id"]
        approve = f"{PROJECTS}/{project['id']}/briefs/{brief}/approve"
        return draft, lambda: owner.client.post(approve), owner, ("creative_briefs", f"id = '{brief}'")
    await approve_brief(creative, owner, project["id"])
    storyboard = {"profile": "square_1080", "scenes": [agent_scene(clip)], "music": None}
    [draft] = await _run(harness, creative, task["id"], ("draft_storyboard", storyboard))
    board = draft.output["storyboard_id"]
    return (
        draft,
        lambda: request_render(creative.client, project["id"], board, key="render-draft-0001"),
        creative,
        ("creative_projects", f"id = '{project['id']}'"),  # the render itself is stored in a savepoint
    )


@pytest.mark.parametrize(
    "action", ["accept_idea", "discard_idea", "adopt_metadata", "approve_brief", "render_storyboard"]
)
async def test_the_action_rates_the_draft_in_the_same_transaction(
    action: str,
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    draft, act, actor, (table, where) = await _prepare(
        action, harness, seed_user, business_units, owner, admin_db
    )
    response = await act()
    assert response.status_code in (200, 201, 202), response.text
    rating = await _rating(actor.client, draft)
    assert rating is not None
    expected = ("NOT_USED", "NOT_NEEDED") if action == "discard_idea" else ("USED", None)
    assert (rating["verdict"], rating["reason"], rating["source"], rating["version"]) == (
        *expected,
        "ACTION",
        1,
    )
    assert rating["decided_by"]["id"] == str(actor.user.id)
    written = await admin_db.fetchval(f"SELECT xmin::text FROM app.{table} WHERE {where}")
    rated = await admin_db.fetchval(
        "SELECT xmin::text FROM app.agent_draft_feedback WHERE step_id = $1", uuid.UUID(draft.step["id"])
    )
    assert written == rated
    [(_, metadata)] = await _audited(admin_db, draft)
    assert (metadata["source"], metadata["verdict"]) == ("ACTION", expected[0])

    if action == "render_storyboard":  # a replay is not another use
        assert (await act()).status_code in (200, 202)
        assert await _rating(actor.client, draft) == rating


async def test_an_action_overrules_the_button_but_keeps_a_reason_that_says_the_same(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    accepted, discarded = await _ideas(harness, operator, 2)
    for draft in (accepted, discarded):
        assert (await operator.client.put(draft.path, json=NOT_USED)).status_code == 200
    for draft, move in ((accepted, "accept"), (discarded, "discard")):
        path = f"{IDEAS}/{draft.output['idea_id']}/{move}"
        assert (await operator.client.post(path, json={"expected_version": 1})).status_code == 200
    now_used = await _rating(operator.client, accepted)
    still_not = await _rating(operator.client, discarded)
    assert now_used is not None
    assert still_not is not None
    assert (now_used["verdict"], now_used["source"], now_used["version"]) == ("USED", "ACTION", 2)
    assert (still_not["reason"], still_not["source"], still_not["version"]) == ("INACCURATE", "BUTTON", 1)
    assert len(await _audited(admin_db, discarded)) == 1


async def test_a_failed_action_leaves_no_rating(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    [draft] = await _ideas(harness, operator)
    path = f"{IDEAS}/{draft.output['idea_id']}"
    refused = await operator.client.post(f"{path}/accept", json={"expected_version": 9})
    assert _error(refused) == (409, "VERSION_CONFLICT")
    refused = await operator.client.post(f"{path}/done", json={"expected_version": 1})
    assert refused.status_code == 409
    assert await _rating(operator.client, draft) is None
    assert await _audited(admin_db, draft) == []


async def test_a_persons_own_idea_is_not_rated(operator: Member, admin_db: asyncpg.Connection) -> None:
    idea = await create_idea(operator.client, operator.unit)
    if idea["status"] == "PROPOSED":
        response = await operator.client.post(f"{IDEAS}/{idea['id']}/accept", json={"expected_version": 1})
        assert response.status_code == 200, response.text
    else:
        response = await operator.client.post(
            f"{IDEAS}/{idea['id']}/discard", json={"expected_version": idea["version"]}
        )
        assert response.status_code == 200, response.text
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_draft_feedback") == 0


# ---------------------------------------------------------------------- how much is used
async def _usage(client: httpx.AsyncClient, tool: str) -> dict[int, tuple[int, int, int]]:
    response = await client.get("/api/v1/agent-draft-usage")
    assert response.status_code == 200, response.text
    return {
        row["days"]: (row["rated"], row["used"], row["unrated"])
        for row in response.json()["items"]
        if row["tool_name"] == tool
    }


async def test_usage_leaves_unrated_drafts_out_of_the_percentage(
    harness: Harness, operator: Member, owner: Member
) -> None:
    assert await _usage(owner.client, "create_stock_idea_draft") == {30: (0, 0, 0), 90: (0, 0, 0)}
    old, older, _ = await _ideas(harness, operator, 3)
    assert (await operator.client.put(old.path, json=USED)).status_code == 200
    assert (await operator.client.put(older.path, json=NOT_USED)).status_code == 200
    harness.clock.offset += timedelta(days=45)
    operator_now, client = operator.user, harness.client()
    await login(harness, client, operator_now, mfa=True)
    fresh, _ = await _ideas(harness, Member(operator_now, client, operator.unit), 2)
    assert (await client.put(fresh.path, json=USED)).status_code == 200
    reader = harness.client()
    await login(harness, reader, owner.user, mfa=True)
    assert await _usage(reader, "create_stock_idea_draft") == {30: (1, 1, 1), 90: (3, 2, 2)}
    response = (await reader.get("/api/v1/agent-draft-usage")).json()
    [recent] = [
        row for row in response["items"] if (row["tool_name"], row["days"]) == ("create_stock_idea_draft", 30)
    ]
    assert recent["used_percent"] == 100
    [none] = [row for row in response["items"] if (row["tool_name"], row["days"]) == ("draft_storyboard", 30)]
    assert none["used_percent"] is None
    assert "send_client_message" not in {row["tool_name"] for row in response["items"]}


async def test_usage_is_for_readers_of_the_evaluations(
    harness: Harness, operator: Member, seed_user: SeedUser
) -> None:
    assert _error(await operator.client.get("/api/v1/agent-draft-usage")) == (403, "PERMISSION_DENIED")
    for role in ("administrator", "viewer_auditor"):
        _, client = await signed_in(harness, seed_user, role, (role, None))
        assert (await client.get("/api/v1/agent-draft-usage")).status_code == 200


async def test_the_latest_ratings_of_one_automation(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    drafts = await _ideas(harness, operator, 4)
    by_hand = await _ideas(harness, operator, 1)
    since: datetime = harness.clock.now() - timedelta(hours=1)
    run = uuid.UUID(drafts[0].run_id)
    now = harness.clock.now()
    await live_automation(admin_db, WEEKLY_IDEAS, by=operator.user.id, at=now)
    firing = await seed_firing(admin_db, operator.unit, key=WEEKLY_IDEAS, at=now)
    await admin_db.execute("ALTER TABLE app.agent_runs DISABLE TRIGGER USER")
    try:
        await admin_db.execute(
            "UPDATE app.agent_runs SET automation_firing_id = $2 WHERE id = $1", run, firing
        )
    finally:
        await admin_db.execute("ALTER TABLE app.agent_runs ENABLE TRIGGER USER")
    for draft, body in zip([*drafts[:3], *by_hand], [NOT_USED, USED, USED, NOT_USED], strict=True):
        assert (await operator.client.put(draft.path, json=body)).status_code == 200
    context = RlsContext(user_id=None, business_unit_ids=frozenset({operator.unit}))
    async with harness.services.database.session(context) as session:
        used, not_used = Verdict.USED, Verdict.NOT_USED
        assert await rated_since(session, WEEKLY_IDEAS, since, 10) == [used, used, not_used]
        assert await rated_since(session, WEEKLY_IDEAS, since, 2) == [used, used]
        assert await rated_since(session, WEEKLY_IDEAS, since + timedelta(days=1), 10) == []
        assert await rated_since(session, "kopi_daily_summary", since, 10) == []


# ---------------------------------------------------------------------- the drafts of a task
async def _drafts(client: httpx.AsyncClient, task_id: str) -> httpx.Response:
    return await client.get("/api/v1/agent-draft-ratings", params={"task_id": task_id})


async def test_the_drafts_of_a_task_come_with_their_ratings(
    harness: Harness, operator: Member, seed_user: SeedUser
) -> None:
    task = await create_task(operator.client, operator.unit, "Ide klip musim hujan")
    assert (await _drafts(operator.client, task["id"])).json() == {"items": []}
    first, denied = await _run(
        harness, operator, task["id"], ("create_stock_idea_draft", AGENT_IDEA), ("drop_table", {})
    )
    [second] = await _run(harness, operator, task["id"], ("create_stock_idea_draft", AGENT_IDEA))
    await _ideas(harness, operator)  # of another task
    assert denied.step["status"] == "DENIED"
    assert first.step["status"] == "SKIPPED"
    [third] = await _run(
        harness, operator, task["id"], ("create_stock_idea_draft", AGENT_IDEA | {"title": "Payung"})
    )
    rating = (await operator.client.put(second.path, json=NOT_USED)).json()

    listed = (await _drafts(operator.client, task["id"])).json()["items"]
    assert [(item["run_id"], item["step_id"]) for item in listed] == [
        (third.run_id, third.step["id"]),
        (second.run_id, second.step["id"]),
    ]
    assert listed[0]["title"] == "Payung"
    assert (listed[0]["tool_name"], listed[0]["draft_id"]) == ("create_stock_idea_draft", None)
    assert [item["feedback"] for item in listed] == [None, rating]
    assert [item["can_rate"] for item in listed] == [True, True]

    _, auditor = await signed_in(harness, seed_user, "auditor", ("viewer_auditor", None))
    seen = (await _drafts(auditor, task["id"])).json()["items"]
    assert [item["can_rate"] for item in seen] == [False, False]


async def test_the_drafts_of_a_task_elsewhere_are_not_found(
    harness: Harness, operator: Member, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    task = await create_task(operator.client, operator.unit, "Ide klip")
    outsider = await member(
        harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES"
    )
    assert _error(await _drafts(outsider.client, task["id"])) == (404, "NOT_FOUND")
    assert _error(await _drafts(outsider.client, str(uuid.uuid4()))) == (404, "NOT_FOUND")


async def test_a_draft_for_a_client_is_named_by_its_id(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    sales = await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")
    client = await create_client(sales.client, sales.unit)
    task = await create_task(sales.client, sales.unit, "Balas pertanyaan klien")
    linked = await sales.client.put(
        f"/api/v1/client-task-links/{task['id']}", json={"client_id": client["id"], "client_project_id": None}
    )
    assert linked.status_code == 200, linked.text
    await _run(harness, sales, task["id"], ("draft_client_message", QUESTION))
    [draft] = (await sales.client.get("/api/v1/client-drafts", params={"task_id": task["id"]})).json()[
        "items"
    ]
    [listed] = (await _drafts(sales.client, task["id"])).json()["items"]
    assert (listed["tool_name"], listed["draft_id"]) == ("draft_client_message", draft["id"])
    assert listed["title"] is None
