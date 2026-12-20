"""``/api/v1/stock/ideas`` (docs/phase-3/DESIGN.md section 5.1; IMPLEMENTATION_PLAN.md Task 3): the idea
backlog of a STOCK_VIDEO unit, its permissions per role, its status machine and optimistic locking."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import Member, member
from tests.support.stock import IDEAS, create_idea, idea_body, stock_events

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
ZERO_WIDTH_SPACE = "\u200b"


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "STOCK_VIDEO")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A stock operator of another (non-stock) unit."""
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


async def _set_status(admin_db: asyncpg.Connection, idea_id: str, status: str) -> None:
    await admin_db.execute("UPDATE app.stock_ideas SET status = $1 WHERE id = $2", status, uuid.UUID(idea_id))


# ---------------------------------------------------------------------- create, read, update
async def test_an_operator_creates_an_accepted_idea_and_reads_it_back(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    idea = await create_idea(
        operator.client,
        operator.unit,
        title="  Uap kopi pagi ",
        keywords_seed=["Kopi", "kopi ", "Uap"],
        target_platforms=["shutterstock", "adobe_stock", "adobe_stock"],
    )

    assert {key: idea[key] for key in ("title", "status", "source", "priority", "version")} == {
        "title": "Uap kopi pagi",
        "status": "ACCEPTED",
        "source": "HUMAN",
        "priority": "HIGH",
        "version": 1,
    }
    assert idea["keywords_seed"] == ["kopi", "uap"]
    assert idea["target_platforms"] == ["adobe_stock", "shutterstock"]
    assert idea["created_by"] == {"id": str(operator.user.id), "display_name": operator.user.display_name}
    assert idea["created_by_run_id"] is None
    assert idea["rationale"] is None
    assert (await operator.client.get(f"{IDEAS}/{idea['id']}")).json() == idea
    # Identifiers and statuses only: the title and concept are user text.
    assert await stock_events(admin_db, "stock_idea", idea["id"], "stock.idea.created") == [
        ("stock.idea.created", operator.user.id, {"status": "ACCEPTED", "source": "HUMAN", "task_id": None})
    ]


async def test_an_operator_edits_an_idea_with_its_version(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    response = await operator.client.patch(
        f"{IDEAS}/{idea['id']}",
        json={"expected_version": 1, "title": "Uap kopi sore", "shot_notes": None, "priority": "LOW"},
    )
    assert response.status_code == 200, response.text
    edited = response.json()
    assert (edited["title"], edited["shot_notes"], edited["priority"], edited["version"]) == (
        "Uap kopi sore",
        None,
        "LOW",
        2,
    )
    assert await stock_events(admin_db, "stock_idea", idea["id"], "stock.idea.updated") == [
        (
            "stock.idea.updated",
            operator.user.id,
            {"changed": ["priority", "shot_notes", "title"], "version": 2},
        )
    ]
    unchanged = await operator.client.patch(
        f"{IDEAS}/{idea['id']}", json={"expected_version": 2, "priority": "LOW"}
    )
    assert unchanged.json()["version"] == 2


async def test_a_stale_version_is_a_conflict(operator: Member) -> None:
    idea = await create_idea(operator.client, operator.unit)
    await operator.client.patch(f"{IDEAS}/{idea['id']}", json={"expected_version": 1, "title": "Baru"})
    stale_edit = await operator.client.patch(
        f"{IDEAS}/{idea['id']}", json={"expected_version": 1, "title": "X"}
    )
    stale_move = await operator.client.post(f"{IDEAS}/{idea['id']}/discard", json={"expected_version": 1})
    assert error_of(stale_edit) == (409, "VERSION_CONFLICT")
    assert error_of(stale_move) == (409, "VERSION_CONFLICT")


@pytest.mark.parametrize("status", ["IN_PRODUCTION", "DONE", "DISCARDED"])
async def test_only_proposed_or_accepted_ideas_are_edited(
    operator: Member, admin_db: asyncpg.Connection, status: str
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    await _set_status(admin_db, idea["id"], status)
    response = await operator.client.patch(
        f"{IDEAS}/{idea['id']}", json={"expected_version": 1, "title": "X"}
    )
    assert error_of(response) == (409, "IDEA_NOT_EDITABLE")


async def test_an_idea_links_a_task_of_its_unit_only(
    operator: Member, outsider: Member, business_units: dict[str, uuid.UUID]
) -> None:
    task = await create_task(operator.client, operator.unit, "Riset klip kopi")
    idea = await create_idea(operator.client, operator.unit, task_id=task["id"])
    assert idea["task_id"] == task["id"]
    other_task = await create_task(outsider.client, business_units["CLIENT_SERVICES"], "Tugas unit lain")
    refused = await operator.client.post(IDEAS, json=idea_body(operator.unit, task_id=other_task["id"]))
    assert error_of(refused) == (404, "NOT_FOUND")
    relinked = await operator.client.patch(
        f"{IDEAS}/{idea['id']}", json={"expected_version": 1, "task_id": other_task["id"]}
    )
    assert error_of(relinked) == (404, "NOT_FOUND")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"concept": f"Kopi{BIDI}tumpah"}, [("concept", "INVISIBLE_CHARACTER")]),
        ({"title": f"Uap{ZERO_WIDTH_SPACE}kopi"}, [("title", "INVISIBLE_CHARACTER")]),
        ({"title": "   "}, [("title", "EMPTY")]),
        ({"title": "a" * 121}, [("title", "TOO_LONG")]),
        ({"concept": "c" * 2001}, [("concept", "TOO_LONG")]),
        ({"keywords_seed": ["kopi, susu"]}, [("keywords_seed", "COMMA_NOT_ALLOWED")]),
        ({"keywords_seed": [f"k{i}" for i in range(21)]}, [("keywords_seed", "TOO_MANY")]),
    ],
)
async def test_idea_text_is_validated(
    operator: Member, overrides: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    response = await operator.client.post(IDEAS, json=idea_body(operator.unit, **overrides))
    assert field_errors(response) == expected


async def test_unknown_platforms_and_priorities_are_refused(operator: Member) -> None:
    for overrides in ({"target_platforms": ["pond5"]}, {"priority": "URGENT"}):
        response = await operator.client.post(IDEAS, json=idea_body(operator.unit, **overrides))
        assert error_of(response) == (400, "VALIDATION_FAILED")


# ---------------------------------------------------------------------- permissions per role
async def test_a_viewer_reads_but_does_not_write(
    operator: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    assert (await viewer.client.get(f"{IDEAS}/{idea['id']}")).status_code == 200
    assert [i["id"] for i in (await viewer.client.get(IDEAS)).json()["items"]] == [idea["id"]]
    created = await viewer.client.post(IDEAS, json=idea_body(viewer.unit))
    assert error_of(created) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.idea.create",
        "stock.edit",
    )
    edited = await viewer.client.patch(f"{IDEAS}/{idea['id']}", json={"expected_version": 1, "title": "X"})
    assert error_of(edited) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.idea.update",
        "stock.edit",
    )
    moved = await viewer.client.post(f"{IDEAS}/{idea['id']}/discard", json={"expected_version": 1})
    assert error_of(moved) == (403, "PERMISSION_DENIED")


async def test_roles_without_stock_read_are_denied(
    operator: Member, creative: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    for denied in (creative, finance):
        for response in (
            await denied.client.get(IDEAS),
            await denied.client.get(f"{IDEAS}/{idea['id']}"),
            await denied.client.post(IDEAS, json=idea_body(operator.unit)),
        ):
            assert error_of(response) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, denied.user.id) == (
            "permission_denied",
            "stock.idea.create",
            "stock.edit",
        )


async def test_another_units_idea_is_not_found_and_a_non_stock_unit_has_no_ideas(
    operator: Member, outsider: Member, business_units: dict[str, uuid.UUID]
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    assert error_of(await outsider.client.get(f"{IDEAS}/{idea['id']}")) == (404, "NOT_FOUND")
    moved = await outsider.client.post(f"{IDEAS}/{idea['id']}/discard", json={"expected_version": 1})
    assert error_of(moved) == (404, "NOT_FOUND")
    assert (await outsider.client.get(IDEAS)).json()["items"] == []
    created = await outsider.client.post(IDEAS, json=idea_body(business_units["CLIENT_SERVICES"]))
    assert error_of(created) == (409, "NOT_A_STOCK_UNIT")
    scoped = await outsider.client.post(IDEAS, json=idea_body(operator.unit))
    assert error_of(scoped) == (403, "SCOPE_DENIED")


# ---------------------------------------------------------------------- status machine
STATUSES = ["PROPOSED", "ACCEPTED", "IN_PRODUCTION", "DONE", "DISCARDED"]
ALLOWED = {
    ("PROPOSED", "accept"): "ACCEPTED",
    ("PROPOSED", "discard"): "DISCARDED",
    ("ACCEPTED", "discard"): "DISCARDED",
    ("IN_PRODUCTION", "discard"): "DISCARDED",
    ("IN_PRODUCTION", "done"): "DONE",
}


@pytest.mark.parametrize("action", ["accept", "discard", "done"])
@pytest.mark.parametrize("status", STATUSES)
async def test_status_moves_follow_section_5_1(
    operator: Member, admin_db: asyncpg.Connection, status: str, action: str
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    await _set_status(admin_db, idea["id"], status)
    response = await operator.client.post(f"{IDEAS}/{idea['id']}/{action}", json={"expected_version": 1})
    target = ALLOWED.get((status, action))
    if target is None:
        assert error_of(response) == (409, "INVALID_IDEA_TRANSITION")
        assert await stock_events(admin_db, "stock_idea", idea["id"], "stock.idea.status_changed") == []
        return
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["version"]) == (target, 2)
    assert await stock_events(admin_db, "stock_idea", idea["id"], "stock.idea.status_changed") == [
        ("stock.idea.status_changed", operator.user.id, {"from": status, "to": target, "version": 2})
    ]


# ---------------------------------------------------------------------- list
async def test_ideas_are_listed_newest_change_first_and_filtered(operator: Member, harness: Harness) -> None:
    first = await create_idea(operator.client, operator.unit, title="Satu")
    second = await create_idea(operator.client, operator.unit, title="Dua")
    third = await create_idea(operator.client, operator.unit, title="Tiga")
    harness.clock.advance(timedelta(seconds=5))
    await operator.client.post(f"{IDEAS}/{second['id']}/discard", json={"expected_version": 1})

    page = (await operator.client.get(IDEAS, params={"limit": 2})).json()
    assert [i["id"] for i in page["items"]] == [second["id"], third["id"]]
    rest = (await operator.client.get(IDEAS, params={"limit": 2, "cursor": page["next_cursor"]})).json()
    assert [i["id"] for i in rest["items"]] == [first["id"]]
    assert rest["next_cursor"] is None
    discarded = (await operator.client.get(IDEAS, params={"status": "DISCARDED"})).json()
    assert [i["id"] for i in discarded["items"]] == [second["id"]]
    bad = await operator.client.get(IDEAS, params={"cursor": "nope"})
    assert field_errors(bad) == [("cursor", "invalid_cursor")]
