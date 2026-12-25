"""The orchestrator's stock drafting tools against the real database (docs/phase-3/DESIGN.md section 10;
docs/phase-3/IMPLEMENTATION_PLAN.md Task 13): what a run on a stock task is shown and offered, the PROPOSED
ideas and metadata drafts it writes, and the cases it is refused. The model is a ``FakeProvider``; the worker
runs as its own database role, so its grants and row-level security are part of every test. Attacks on these
tools are in ``test_agent_adversarial.py``."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import asyncpg
import pytest
from app.domains.stock.metadata import numbering_lock_key

from tests.conftest import Harness, SeedUser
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
from tests.support.stock import (
    AGENT_IDEA,
    AGENT_METADATA,
    CONTENT_NOTE,
    IDEAS,
    ITEMS,
    RELEASE_NAME,
    insert_agent_metadata,
    linked_item,
    metadata_body,
    metadata_versions,
    stock_events,
)
from tests.support.stock_submissions import enable

STOCK_TOOLS = {"create_stock_idea_draft", "draft_stock_metadata"}


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


async def run_task(
    harness: Harness, requester: Member, task_id: str, provider: FakeProvider
) -> tuple[str, dict[str, Any]]:
    """Start a run as ``requester``, let the worker plan and execute it, and return its detail."""
    response = await start_run(requester.client, task_id)
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    await drain(make_worker(harness, provider))
    return run_id, await run_detail(requester.client, run_id)


async def snapshot_of(admin_db: asyncpg.Connection, run_id: str) -> dict[str, Any]:
    value = await admin_db.fetchval(
        "SELECT input_snapshot FROM app.agent_runs WHERE id = $1", uuid.UUID(run_id)
    )
    return dict(json.loads(value) if isinstance(value, str) else value)


def offered(provider: FakeProvider) -> set[str]:
    [request] = provider.requests
    return {tool["name"] for tool in request.tools}


async def audit_row(admin_db: asyncpg.Connection, action: str, resource_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT actor_type, actor_user_id, run_id, safe_metadata FROM app.audit_logs "
        "WHERE action = $1 AND resource_id = $2",
        action,
        resource_id,
    )
    assert row is not None, action
    return row


async def idea_count(admin_db: asyncpg.Connection, unit: uuid.UUID) -> int:
    return int(
        await admin_db.fetchval(
            "SELECT count(*) FROM app.stock_ideas WHERE source = 'AGENT' AND business_unit_id = $1", unit
        )
    )


# ---------------------------------------------------------------------- what a run is shown and offered
async def test_a_stock_task_without_an_item_is_offered_only_the_idea_tool(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Ide klip musim hujan")
    provider = FakeProvider(plan(SUBTASK))
    run_id, detail = await run_task(harness, operator, task["id"], provider)

    assert detail["run"]["status"] == "COMPLETED"
    assert offered(provider) & STOCK_TOOLS == {"create_stock_idea_draft"}
    [request] = provider.requests
    assert "Stock ideas:" in request.system_prompt
    assert "<stock_item" not in request.user_message
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["stock_unit"], snapshot["stock_item"]) == (True, None)


async def test_a_task_with_its_item_is_shown_the_item_without_release_names(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)  # Adobe Stock on; Shutterstock off
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    item = await linked_item(operator, admin_db, task["id"])
    [person_version] = await metadata_versions(operator.client, item["id"])
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, operator, task["id"], provider)

    assert offered(provider) >= STOCK_TOOLS
    snapshot = await snapshot_of(admin_db, run_id)
    assert cases_unlike(snapshot, "stock_metadata") == []
    assert snapshot["stock_unit"] is True
    shown = snapshot["stock_item"]
    assert shown["id"] == item["id"]
    assert shown["technical"] == {
        "duration_s": "12.50",
        "width": 1920,
        "height": 1080,
        "fps": "29.970",
        "video_codec": "h264",
        "has_audio": False,
        "hdr": False,
    }
    assert shown["content"] == {
        "has_identifiable_people": True,
        "has_identifiable_property": False,
        "release_count": 1,
        "ai_generated": False,
    }
    assert shown["content_note"] == CONTENT_NOTE
    assert shown["idea"] == {
        "title": "Uap kopi pagi",
        "concept": "Close-up uap naik dari cangkir kopi hitam di meja kayu, cahaya pagi dari samping.",
        "shot_notes": "Lensa makro, 50 fps, latar gelap.",
    }
    body = metadata_body()
    assert shown["latest_human_metadata"] == {
        "version_number": person_version["version_number"],
        "title": body["title"],
        "description": body["description"],
        "keywords": body["keywords"],
        "categories": body["categories"],
    }
    assert shown["platforms"] == [
        {
            "key": "adobe_stock",
            "rule_set": "adobe_stock.video.2026-12-19",
            "limits": {"title_max": 70, "keywords_min": 5, "keywords_max": 49},
            "categories": None,
        }
    ]
    # Release names identify people: they stay out of the snapshot and of what the model is sent.
    [request] = provider.requests
    assert RELEASE_NAME not in json.dumps(snapshot)
    assert RELEASE_NAME not in request.user_message
    assert '<stock_item source="user" trust="untrusted">' in request.user_message
    assert CONTENT_NOTE in request.user_message


async def test_a_task_with_two_items_is_shown_neither(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata dua klip")
    await linked_item(operator, admin_db, task["id"], with_idea=False)
    await linked_item(operator, admin_db, task["id"], with_idea=False)
    provider = FakeProvider(plan(("draft_stock_metadata", AGENT_METADATA)))
    run_id, detail = await run_task(harness, operator, task["id"], provider)

    # The model never names the item: with two it cannot be told which one, so it drafts for none.
    assert offered(provider) & STOCK_TOOLS == {"create_stock_idea_draft"}
    assert (await snapshot_of(admin_db, run_id))["stock_item"] is None
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert detail["steps"][0]["policy_reason"] == "business_rule:no_stock_item"


async def test_a_requester_without_stock_edit_is_offered_no_stock_tool(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    operator: Member,
    admin_db: asyncpg.Connection,
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    await linked_item(operator, admin_db, task["id"])
    creative = await member(harness, seed_user, business_units, "kreatif", "creative_operator", "STOCK_VIDEO")
    provider = FakeProvider(plan(("create_stock_idea_draft", AGENT_IDEA)))
    run_id, detail = await run_task(harness, creative, task["id"], provider)

    assert not offered(provider) & STOCK_TOOLS
    [request] = provider.requests
    assert "Stock video:" not in request.system_prompt
    assert "Stock ideas:" not in request.system_prompt
    assert "<stock_item" not in request.user_message  # no stock.read: not shown the item either
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["stock_unit"], snapshot["stock_item"]) == (False, None)
    # A model that proposes the tool anyway is refused.
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert (detail["steps"][0]["policy_decision"], detail["steps"][0]["policy_reason"]) == (
        "DENY",
        "requester_lacks_permission",
    )
    assert await idea_count(admin_db, operator.unit) == 0


async def test_a_task_outside_the_stock_unit_is_offered_no_stock_tool(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    # A Stock Operator of another unit holds stock.edit there, but stock work lives in STOCK_VIDEO only.
    outsider = await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")
    task = await create_task(outsider.client, outsider.unit, "Ide klip untuk klien")
    provider = FakeProvider(
        plan(("create_stock_idea_draft", AGENT_IDEA), ("draft_stock_metadata", AGENT_METADATA))
    )
    run_id, detail = await run_task(harness, outsider, task["id"], provider)

    assert not offered(provider) & STOCK_TOOLS
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["stock_unit"], snapshot["stock_item"]) == (False, None)
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert [(s["policy_decision"], s["policy_reason"]) for s in detail["steps"]] == [
        ("DENY", "business_rule:not_a_stock_task"),
        ("DENY", "business_rule:no_stock_item"),
    ]
    assert await idea_count(admin_db, outsider.unit) == 0


# ---------------------------------------------------------------------- drafts written
async def test_a_run_proposes_an_idea_a_person_still_decides_on(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Ide klip musim hujan")
    provider = FakeProvider(plan(("create_stock_idea_draft", AGENT_IDEA)))
    run_id, detail = await run_task(harness, operator, task["id"], provider)

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    [step] = detail["steps"]
    assert (step["tool_name"], step["policy_decision"], step["status"]) == (
        "create_stock_idea_draft",
        "ALLOW",
        "SUCCEEDED",
    )
    idea_id = step["output"]["idea_id"]
    assert step["output"] == {"idea_id": idea_id, "status": "PROPOSED"}
    response = await operator.client.get(f"{IDEAS}/{idea_id}")
    assert response.status_code == 200, response.text
    idea = response.json()
    assert (idea["status"], idea["source"], idea["created_by_run_id"], idea["created_by"]) == (
        "PROPOSED",
        "AGENT",
        run_id,
        None,
    )
    assert (idea["task_id"], idea["business_unit_id"]) == (task["id"], str(operator.unit))
    assert idea["keywords_seed"] == ["hujan", "jendela", "kafe"]
    assert {key: idea[key] for key in ("title", "concept", "shot_notes", "priority", "rationale")} == {
        key: AGENT_IDEA[key] for key in ("title", "concept", "shot_notes", "priority", "rationale")
    }

    [(action, actor, metadata)] = await stock_events(admin_db, "stock_idea", idea_id, "stock.idea.created")
    assert (action, actor) == ("stock.idea.created", operator.user.id)
    assert metadata == {"status": "PROPOSED", "source": "AGENT", "task_id": task["id"]}
    audit = await audit_row(admin_db, "stock.idea.created", idea_id)
    assert (audit["actor_type"], str(audit["run_id"])) == ("AGENT", run_id)
    executed = await audit_row(admin_db, "agent.tool.executed", step["id"])
    assert executed["safe_metadata"]["tool"] == "create_stock_idea_draft"

    # A person accepts it like any proposal.
    accepted = await operator.client.post(f"{IDEAS}/{idea_id}/accept", json={"expected_version": 1})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"


async def test_a_metadata_draft_never_becomes_current(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    item = await linked_item(operator, admin_db, task["id"])
    current = item["current_metadata_version_id"]
    provider = FakeProvider(plan(("draft_stock_metadata", AGENT_METADATA)))
    run_id, detail = await run_task(harness, operator, task["id"], provider)

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    [step] = detail["steps"]
    assert (step["policy_decision"], step["status"]) == ("ALLOW", "SUCCEEDED")
    draft, person = await metadata_versions(operator.client, item["id"])
    assert step["output"] == {"item_id": item["id"], "metadata_version_id": draft["id"], "version_number": 2}
    assert (draft["version_number"], draft["author"], draft["created_by_run_id"], draft["current"]) == (
        2,
        "AGENT",
        run_id,
        False,
    )
    assert draft["created_by"] is None
    assert {key: draft[key] for key in ("title", "description", "keywords")} == {
        key: AGENT_METADATA[key] for key in ("title", "description", "keywords")
    }
    assert draft["categories"] == {"adobe_stock": ["Food"]}  # an empty list says "no category"
    assert (person["id"], person["current"]) == (current, True)
    now = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert (now["current_metadata_version_id"], now["version"]) == (current, item["version"])

    *_, (_, actor, metadata) = await stock_events(
        admin_db, "stock_item", item["id"], "stock.metadata.version_created"
    )
    assert actor == operator.user.id
    assert metadata == {"metadata_version_id": draft["id"], "version_number": 2, "author": "AGENT"}
    rows = await admin_db.fetch(
        "SELECT actor_type, run_id FROM app.audit_logs WHERE action = 'stock.metadata.version_created' "
        "AND resource_id = $1 ORDER BY seq",
        item["id"],
    )
    assert [(row["actor_type"], row["run_id"]) for row in rows] == [
        ("USER", None),
        ("AGENT", uuid.UUID(run_id)),
    ]

    # A person adopts the draft as their own version, which becomes current.
    adopted = await operator.client.post(f"{ITEMS}/{item['id']}/metadata-versions/{draft['id']}/adopt")
    assert adopted.status_code == 201, adopted.text
    assert (adopted.json()["version_number"], adopted.json()["current"]) == (3, True)


# ---------------------------------------------------------------------- refused when it runs
@pytest.mark.parametrize(("change", "reason"), [("archive", "item_archived"), ("unlink", "no_stock_item")])
async def test_an_item_changed_after_planning_refuses_the_draft(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection, change: str, reason: str
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    item = await linked_item(operator, admin_db, task["id"])
    response = await start_run(operator.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    worker = make_worker(harness, FakeProvider(plan(("draft_stock_metadata", AGENT_METADATA))))
    assert await worker.run_once()  # the plan: allowed, the item still linked and active
    body = {"expected_version": item["version"]}
    if change == "archive":
        changed = await operator.client.post(f"{ITEMS}/{item['id']}/archive", json=body)
    else:
        changed = await operator.client.put(f"{ITEMS}/{item['id']}/task", json=body | {"task_id": None})
    assert changed.status_code == 200, changed.text
    await drain(worker)

    detail = await run_detail(operator.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "TOOL_FAILED")
    assert (detail["steps"][0]["status"], detail["steps"][0]["error_code"]) == (
        "FAILED",
        f"business_rule:{reason}",
    )
    assert [v["author"] for v in await metadata_versions(operator.client, item["id"])] == ["PERSON"]


# ---------------------------------------------------------------------- numbering under concurrency
async def test_a_draft_waits_for_a_persons_version_being_saved(
    harness: Harness, operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    item = await linked_item(operator, admin_db, task["id"], with_metadata=False)
    response = await start_run(operator.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    worker = make_worker(harness, FakeProvider(plan(("draft_stock_metadata", AGENT_METADATA))))
    assert await worker.run_once()  # planned

    async with admin_db.transaction():  # a person's save in progress: it holds the numbering lock
        await admin_db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", numbering_lock_key(uuid.UUID(item["id"]))
        )
        await admin_db.execute(
            "INSERT INTO app.stock_metadata_versions (id, business_unit_id, item_id, version_number, title, "
            "description, keywords, categories, content_hash, created_by, created_at) VALUES ($1, $2, $3, 1, "
            "'Versi orang', 'Deskripsi.', ARRAY['kopi'], '{}'::jsonb, $4, $5, now())",
            uuid.uuid4(),
            operator.unit,
            uuid.UUID(item["id"]),
            "c" * 64,
            operator.user.id,
        )
        executing = asyncio.create_task(drain(worker))
        await asyncio.sleep(0.5)
        assert not executing.done()  # the draft waits for the save
    await asyncio.wait_for(executing, 30)

    detail = await run_detail(operator.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    assert [
        (v["version_number"], v["author"]) for v in await metadata_versions(operator.client, item["id"])
    ] == [
        (2, "AGENT"),
        (1, "PERSON"),
    ]


async def test_a_persons_save_waits_for_a_draft_being_written(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(operator.client, operator.unit, "Metadata klip barista")
    item = await linked_item(operator, admin_db, task["id"], with_metadata=False)

    async with admin_db.transaction():  # an agent's draft in progress: it holds the numbering lock
        await admin_db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", numbering_lock_key(uuid.UUID(item["id"]))
        )
        await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 1)
        saving = asyncio.create_task(
            operator.client.post(f"{ITEMS}/{item['id']}/metadata-versions", json=metadata_body())
        )
        await asyncio.sleep(0.5)
        assert not saving.done()  # the save waits for the draft
    response = await asyncio.wait_for(saving, 30)

    assert response.status_code == 201, response.text
    assert (response.json()["version_number"], response.json()["current"]) == (2, True)
