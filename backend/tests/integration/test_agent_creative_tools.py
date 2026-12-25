"""The orchestrator's creative tools against the real database (docs/phase-2/DESIGN.md section 11;
docs/phase-2/IMPLEMENTATION_PLAN.md Task 10): what a run on a video project's task is shown, the brief and
storyboard drafts it writes, and the cases it is refused. The model is a ``FakeProvider``; the worker runs as
its own database role, so its grants and row-level security are part of every test. Attacks on these tools
are in ``test_agent_adversarial.py``."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.agents.prompts import prompt_fingerprint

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
from tests.support.creative import (
    AGENT_BRIEF,
    PROJECTS,
    Member,
    agent_scene,
    approve_brief,
    create_brief,
    finalize,
    insert_asset,
    member,
    project_events,
    video_task,
)
from tests.support.eval_shapes import cases_unlike

CREATIVE_TOOLS = {"draft_creative_brief", "draft_storyboard"}
BRIEF_ARGS = AGENT_BRIEF


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


async def run_task(
    harness: Harness, requester: Member, task_id: str, provider: FakeProvider
) -> tuple[str, dict[str, Any]]:
    """Start a run as ``requester``, let the worker plan and execute it, and return its detail."""
    response = await start_run(requester.client, task_id)
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    await drain(make_worker(harness, provider))
    return run_id, await run_detail(requester.client, run_id)


async def items(client: Any, path: str) -> list[dict[str, Any]]:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def snapshot_of(admin_db: asyncpg.Connection, run_id: str) -> dict[str, Any]:
    value = await admin_db.fetchval(
        "SELECT input_snapshot FROM app.agent_runs WHERE id = $1", uuid.UUID(run_id)
    )
    return dict(json.loads(value) if isinstance(value, str) else value)


async def model_calls(admin_db: asyncpg.Connection, run_id: str) -> list[dict[str, Any]]:
    """The metadata of the run's ``agent.model.call`` audit events, oldest first."""
    rows = await admin_db.fetch(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'agent.model.call' AND run_id = $1 "
        "ORDER BY seq",
        uuid.UUID(run_id),
    )
    values = [row["safe_metadata"] for row in rows]
    return [dict(json.loads(value) if isinstance(value, str) else value) for value in values]


# ---------------------------------------------------------------------- drafts written
async def test_a_run_drafts_the_brief_of_its_task_project(
    harness: Harness, creative: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id, title="Klip <pagi>")
    task, project = await video_task(creative, clip)
    provider = FakeProvider(plan(("draft_creative_brief", BRIEF_ARGS)))
    run_id, detail = await run_task(harness, creative, task["id"], provider)

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    [step] = detail["steps"]
    assert (step["tool_name"], step["policy_decision"], step["status"]) == (
        "draft_creative_brief",
        "ALLOW",
        "SUCCEEDED",
    )
    [brief] = await items(creative.client, f"{PROJECTS}/{project['id']}/briefs")
    assert (brief["version_number"], brief["status"], brief["created_by_run_id"]) == (1, "DRAFT", run_id)
    assert brief["created_by"]["id"] == str(creative.user.id)  # written on behalf of the requester
    assert {key: brief[key] for key in BRIEF_ARGS} == BRIEF_ARGS
    assert step["output"] == {
        "project_id": project["id"],
        "brief_id": brief["id"],
        "brief_version": 1,
        "status": "DRAFT",
    }
    # A draft changes nothing a person decides: the project still waits for an approved brief.
    project_now = (await creative.client.get(f"{PROJECTS}/{project['id']}")).json()
    assert project_now["status"] == "DRAFT"

    [request] = provider.requests
    assert {tool["name"] for tool in request.tools} >= CREATIVE_TOOLS
    assert "Video projects:" in request.system_prompt
    assert '<creative_project source="user" trust="untrusted">' in request.user_message
    assert "<brief>none</brief>" in request.user_message
    assert f'<asset version_id="{clip.version_id}" kind="VIDEO" duration_s="12.50">' in request.user_message
    assert "Klip &lt;pagi&gt;</asset>" in request.user_message
    # The audit records what the model was sent: here the prompt the run was created with.
    [call] = await model_calls(admin_db, run_id)
    assert call["offered_tools"] == [tool["name"] for tool in request.tools]
    created = await admin_db.fetchval(
        "SELECT prompt_sha256 FROM app.agent_runs WHERE id = $1", uuid.UUID(run_id)
    )
    assert call["prompt_sha256"] == prompt_fingerprint(request.system_prompt, request.tools) == created


async def test_a_run_drafts_a_storyboard_from_the_catalog_and_plans_the_project(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)  # 12.5 seconds
    photo = await insert_asset(admin_db, creative.unit, creative.user.id, kind="IMAGE", duration=None)
    song = await insert_asset(
        admin_db, creative.unit, creative.user.id, kind="AUDIO", duration=Decimal("95.2")
    )
    gone = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, project = await video_task(creative, clip, photo, song, gone)
    approved = await approve_brief(creative, owner, project["id"])
    await admin_db.execute(  # archived after it was selected: no longer usable in a storyboard
        "UPDATE app.assets SET archived_at = now(), archived_by = created_by, archive_reason = 'Lama' "
        "WHERE id = $1",
        gone.id,
    )
    storyboard = {
        "profile": "square_1080",
        "scenes": [
            agent_scene(clip),
            agent_scene(
                photo, kind="IMAGE", in_s=None, out_s=None, duration_s=3, fit="FIT", transition="CROSSFADE"
            ),
        ],
        "music": {"asset_version_id": str(song.version_id), "volume": 0.3, "fade_in_s": 0, "fade_out_s": 1},
    }
    provider = FakeProvider(plan(SUBTASK, ("draft_storyboard", storyboard)))
    run_id, detail = await run_task(harness, creative, task["id"], provider)

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    assert [s["status"] for s in detail["steps"]] == ["SUCCEEDED", "SUCCEEDED"]
    [written] = await items(creative.client, f"{PROJECTS}/{project['id']}/storyboards")
    assert (written["version_number"], written["created_by_run_id"]) == (1, run_id)
    output = detail["steps"][1]["output"]
    assert (output["storyboard_id"], output["project_status"]) == (written["id"], "PLANNED")
    assert Decimal(output["total_duration_s"]) == Decimal("6.5")  # 4 + 3 - a 0.5 s crossfade
    project_now = (await creative.client.get(f"{PROJECTS}/{project['id']}")).json()
    assert (project_now["status"], project_now["version"]) == ("PLANNED", approved["version"] + 1)

    [(action, actor, metadata)] = await project_events(admin_db, project["id"], "creative.storyboard.created")
    assert (action, actor) == ("creative.storyboard.created", creative.user.id)
    assert (metadata["status_from"], metadata["status_to"], metadata["scenes"]) == (
        "BRIEF_APPROVED",
        "PLANNED",
        2,
    )
    audit = await admin_db.fetchrow(
        "SELECT actor_type, run_id FROM app.audit_logs WHERE action = 'creative.storyboard.created' "
        "AND resource_id = $1",
        project["id"],
    )
    assert (audit["actor_type"], str(audit["run_id"])) == ("AGENT", run_id)

    # What the run was shown, frozen at request time: the approved brief and the usable assets only, with
    # no storage location.
    snapshot = await snapshot_of(admin_db, run_id)
    assert [*cases_unlike(snapshot, "creative_brief"), *cases_unlike(snapshot, "storyboard")] == []
    assert snapshot["creative_project"]["brief"]["status"] == "APPROVED"
    assert {e["version_id"] for e in snapshot["asset_catalog"]} == {
        str(clip.version_id),
        str(photo.version_id),
        str(song.version_id),
    }
    document = json.dumps(snapshot)
    assert "storage_key" not in document
    assert "original." not in document


# ---------------------------------------------------------------------- what a run is shown and offered
async def test_the_project_and_the_creative_tools_follow_the_requesters_permissions(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    creative: Member,
    admin_db: asyncpg.Connection,
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, project = await video_task(creative, clip)
    marketing = await member(
        harness, seed_user, business_units, "pemasaran", "marketing_operator", "CLIENT_SERVICES"
    )
    sales = await member(harness, seed_user, business_units, "penjualan", "sales_cs", "CLIENT_SERVICES")

    # Marketing reads projects and assets but does not edit them: shown the project, not offered the tools.
    shown = FakeProvider(plan(("draft_creative_brief", BRIEF_ARGS)))
    run_id, detail = await run_task(harness, marketing, task["id"], shown)
    [request] = shown.requests
    assert "<creative_project" in request.user_message
    assert str(clip.version_id) in request.user_message
    assert not CREATIVE_TOOLS & {tool["name"] for tool in request.tools}
    assert "Video projects:" not in request.system_prompt
    # A model that proposes the tool anyway is refused, as before.
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert (detail["steps"][0]["policy_decision"], detail["steps"][0]["policy_reason"]) == (
        "DENY",
        "requester_lacks_permission",
    )

    # Sales may not read creative projects: the run is not shown it at all.
    hidden = FakeProvider(plan(SUBTASK))
    run_id, detail = await run_task(harness, sales, task["id"], hidden)
    assert detail["run"]["status"] == "COMPLETED"
    [request] = hidden.requests
    assert "<creative_project" not in request.user_message
    assert "<asset_catalog" not in request.user_message
    assert not CREATIVE_TOOLS & {tool["name"] for tool in request.tools}
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["creative_project"], snapshot["asset_catalog"]) == (None, [])
    assert cases_unlike(snapshot, "subtask") == []
    assert await items(creative.client, f"{PROJECTS}/{project['id']}/briefs") == []


async def test_a_task_without_a_project_offers_no_creative_tool(
    harness: Harness, creative: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(creative.client, creative.unit, "Rapikan arsip")
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    provider = FakeProvider(
        plan(
            ("draft_creative_brief", BRIEF_ARGS),
            ("draft_storyboard", {"profile": "square_1080", "scenes": [agent_scene(clip)], "music": None}),
        )
    )
    _, detail = await run_task(harness, creative, task["id"], provider)
    [request] = provider.requests
    assert not CREATIVE_TOOLS & {tool["name"] for tool in request.tools}
    assert "Video projects:" not in request.system_prompt
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert [(s["policy_decision"], s["policy_reason"]) for s in detail["steps"]] == [
        ("DENY", "business_rule:no_creative_project")
    ] * 2


async def test_a_run_is_offered_the_tools_its_requester_may_use_when_it_is_planned(
    harness: Harness, creative: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, _ = await video_task(creative, clip)
    response = await start_run(creative.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    created = await admin_db.fetchval(
        "SELECT prompt_sha256 FROM app.agent_runs WHERE id = $1", uuid.UUID(run_id)
    )
    # Before the run is planned, the requester becomes a Marketing Operator, who may not edit projects.
    await admin_db.execute(
        "UPDATE app.user_roles SET role_code = 'marketing_operator' WHERE user_id = $1", creative.user.id
    )
    provider = FakeProvider(plan(("draft_creative_brief", BRIEF_ARGS)))
    await drain(make_worker(harness, provider))

    [request] = provider.requests
    offered = [tool["name"] for tool in request.tools]
    assert not CREATIVE_TOOLS & set(offered)
    assert "Video projects:" not in request.system_prompt
    # The run keeps the fingerprint of its creation; the model call records what was offered instead.
    [call] = await model_calls(admin_db, run_id)
    assert call["offered_tools"] == offered
    assert call["prompt_sha256"] == prompt_fingerprint(request.system_prompt, request.tools) != created
    detail = await run_detail(creative.client, run_id)
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert detail["steps"][0]["policy_reason"] == "requester_lacks_permission"


# ---------------------------------------------------------------------- refused when it runs
async def test_a_project_finalized_after_planning_refuses_the_draft(
    harness: Harness, creative: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, project = await video_task(creative, clip)
    response = await start_run(creative.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    worker = make_worker(harness, FakeProvider(plan(("draft_creative_brief", BRIEF_ARGS))))
    assert await worker.run_once()  # the plan: allowed, the project still open
    await finalize(admin_db, project["id"], clip.version_id)  # approved by a person in the meantime
    await drain(worker)

    detail = await run_detail(creative.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "TOOL_FAILED")
    assert (detail["steps"][0]["status"], detail["steps"][0]["error_code"]) == (
        "FAILED",
        "business_rule:project_finalized",
    )
    assert await items(creative.client, f"{PROJECTS}/{project['id']}/briefs") == []


async def test_a_storyboard_needs_an_approved_brief(
    harness: Harness, creative: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    task, project = await video_task(creative, clip)
    await create_brief(creative.client, project["id"])  # a draft nobody approved
    storyboard = {"profile": "square_1080", "scenes": [agent_scene(clip)], "music": None}
    _, detail = await run_task(
        harness, creative, task["id"], FakeProvider(plan(("draft_storyboard", storyboard)))
    )

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "TOOL_FAILED")
    assert detail["steps"][0]["error_code"] == "business_rule:brief_not_approved"
    assert await items(creative.client, f"{PROJECTS}/{project['id']}/storyboards") == []
    assert (await creative.client.get(f"{PROJECTS}/{project['id']}")).json()["status"] == "DRAFT"
