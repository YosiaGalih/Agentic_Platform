"""``/api/v1/stock/items`` (docs/phase-3/DESIGN.md sections 5.2 and 5.5; IMPLEMENTATION_PLAN.md Task 4): an
item pins one clean video version of a STOCK_VIDEO unit, from an upload or an approved render; people attest
its content facts; the rights gate is read live from the asset library."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task
from tests.support.assets import error_of, field_errors, insert_upload_version, last_denial
from tests.support.creative import Member, create_project, insert_asset, member, planned_project
from tests.support.delivery import approve, render_version
from tests.support.media import Factory
from tests.support.stock import (
    IDEAS,
    ITEMS,
    create_idea,
    create_item,
    facts_body,
    insert_clip,
    stock_events,
)


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A stock operator of another (non-stock) unit."""
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


async def _item_row(admin_db: asyncpg.Connection, item_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.stock_items WHERE id = $1", uuid.UUID(item_id))
    assert row is not None
    return row


# ---------------------------------------------------------------------- items from uploads
async def test_an_operator_makes_an_item_from_a_clean_upload(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id, title="Uap kopi")

    item = await create_item(operator.client, clip.version_id)

    assert {
        key: item[key] for key in ("origin", "status", "version", "project_id", "idea_id", "task_id")
    } == {
        "origin": "UPLOAD",
        "status": "ACTIVE",
        "version": 1,
        "project_id": None,
        "idea_id": None,
        "task_id": None,
    }
    assert item["asset_id"] == str(clip.id)
    assert item["asset_version_id"] == str(clip.version_id)
    assert item["asset_title"] == "Uap kopi"
    assert item["asset_version_number"] == 1
    assert item["technical"] == {
        "duration_seconds": 12.5,
        "width": 1920,
        "height": 1080,
        "fps": 29.97,
        "video_codec": "h264",
        "has_audio": False,
        "hdr": False,
        "size_bytes": 1000,
        "extension": "mp4",
    }
    assert item["content"] == {
        "has_identifiable_people": None,
        "has_identifiable_property": None,
        "release_names": [],
        "content_note": None,
        "ai_generated": False,
        "ai_generated_derived": False,
        "ai_tool": None,
        "updated_by": None,
        "updated_at": None,
    }
    assert item["current_metadata_version_id"] is None
    assert item["rights_blocks"] == []
    assert item["created_by"] == {"id": str(operator.user.id), "display_name": operator.user.display_name}
    assert [entry["event"] for entry in item["timeline"]] == ["ITEM_CREATED"]
    assert (await operator.client.get(f"{ITEMS}/{item['id']}")).json() == item
    assert await stock_events(admin_db, "stock_item", item["id"], "stock.item.created") == [
        (
            "stock.item.created",
            operator.user.id,
            {
                "origin": "UPLOAD",
                "asset_version_id": str(clip.version_id),
                "idea_id": None,
                "task_id": None,
                "ai_generated": False,
            },
        )
    ]


async def test_an_ai_generated_upload_is_flagged_by_the_system(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id, source="AI_GENERATED")

    item = await create_item(operator.client, clip.version_id)

    assert (item["content"]["ai_generated"], item["content"]["ai_generated_derived"]) == (True, True)


async def test_only_videos_become_items(operator: Member, admin_db: asyncpg.Connection) -> None:
    image = await insert_asset(admin_db, operator.unit, operator.user.id, kind="IMAGE", rights="CONFIRMED")

    response = await operator.client.post(ITEMS, json={"asset_version_id": str(image.version_id)})

    assert error_of(response) == (409, "NOT_A_VIDEO")


@pytest.mark.parametrize("status", ["PROCESSING", "QUARANTINED", "REJECTED"])
async def test_a_version_that_is_not_clean_is_refused(
    operator: Member, admin_db: asyncpg.Connection, status: str
) -> None:
    clip = await insert_asset(admin_db, operator.unit, operator.user.id, status=status)

    response = await operator.client.post(ITEMS, json={"asset_version_id": str(clip.version_id)})

    assert error_of(response) == (409, "ASSET_NOT_READY")


async def test_an_archived_asset_is_refused(operator: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id, archived=True)

    response = await operator.client.post(ITEMS, json={"asset_version_id": str(clip.version_id)})

    assert error_of(response) == (409, "ASSET_ARCHIVED")


async def _second_version(admin_db: asyncpg.Connection, member: Member, asset_id: uuid.UUID) -> uuid.UUID:
    """A newer clean version of the upload, now the asset's current one."""
    version = await insert_upload_version(admin_db, asset_id, member.unit, member.user.id, 2)
    await admin_db.execute(
        "UPDATE app.asset_versions SET scan_status = 'CLEAN', probe = '{}'::jsonb, processed_at = now(), "
        "storage_key = 'test/v2.mp4' WHERE id = $1",
        version,
    )
    await admin_db.execute("UPDATE app.assets SET current_version_id = $2 WHERE id = $1", asset_id, version)
    return version


async def test_each_version_of_a_file_makes_at_most_one_item(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    first = await create_item(operator.client, clip.version_id)

    again = await operator.client.post(ITEMS, json={"asset_version_id": str(clip.version_id)})
    assert error_of(again) == (409, "ITEM_EXISTS")

    newer = await _second_version(admin_db, operator, clip.id)
    second = await create_item(operator.client, newer)
    assert second["id"] != first["id"]
    assert second["asset_version_number"] == 2
    # The first item keeps the version it pinned.
    assert (await operator.client.get(f"{ITEMS}/{first['id']}")).json()["asset_version_id"] == str(
        clip.version_id
    )


async def test_an_upload_item_takes_the_current_version(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    await _second_version(admin_db, operator, clip.id)

    response = await operator.client.post(ITEMS, json={"asset_version_id": str(clip.version_id)})

    assert error_of(response) == (409, "VERSION_NOT_CURRENT")


async def test_another_units_asset_is_not_found_and_a_non_stock_unit_is_refused(
    operator: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    elsewhere = await insert_clip(admin_db, outsider.unit, outsider.user.id)

    hidden = await operator.client.post(ITEMS, json={"asset_version_id": str(elsewhere.version_id)})
    missing = await operator.client.post(ITEMS, json={"asset_version_id": str(uuid.uuid4())})
    wrong_unit = await outsider.client.post(ITEMS, json={"asset_version_id": str(elsewhere.version_id)})

    assert error_of(hidden) == error_of(missing) == (404, "NOT_FOUND")
    assert error_of(wrong_unit) == (409, "NOT_A_STOCK_UNIT")


# ---------------------------------------------------------------------- items from renders
async def test_an_approved_render_becomes_an_item_and_inherits_ai_from_its_inputs(
    operator: Member, owner: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    own = await insert_clip(admin_db, operator.unit, operator.user.id)
    generated = await insert_clip(admin_db, operator.unit, operator.user.id, source="AI_GENERATED")
    project, storyboard = await planned_project(operator, owner, own, generated)
    version = await render_version(make_context, operator, project["id"], storyboard["id"])

    waiting = await operator.client.post(ITEMS, json={"asset_version_id": str(version)})
    assert error_of(waiting) == (409, "RENDER_NOT_APPROVED")

    await approve(owner, project["id"], version)
    item = await create_item(operator.client, version)

    assert (item["origin"], item["project_id"]) == ("RENDER", project["id"])
    assert (item["content"]["ai_generated"], item["content"]["ai_generated_derived"]) == (True, True)
    assert item["rights_blocks"] == []
    assert item["technical"]["video_codec"] == "h264"
    assert (item["technical"]["width"], item["technical"]["height"]) == (1080, 1920)


async def test_the_rights_gate_of_a_render_follows_its_inputs_now(
    operator: Member, owner: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    project, storyboard = await planned_project(operator, owner, clip)
    version = await render_version(make_context, operator, project["id"], storyboard["id"])
    await approve(owner, project["id"], version)
    item = await create_item(operator.client, version)

    await admin_db.execute("UPDATE app.assets SET rights_status = 'REVOKED' WHERE id = $1", clip.id)

    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert detail["rights_blocks"] == ["INPUT_RIGHTS_NOT_CONFIRMED"]


# ---------------------------------------------------------------------- the rights gate of uploads
@pytest.mark.parametrize(
    ("source", "rights", "blocks"),
    [
        ("OWN", "CONFIRMED", []),
        ("AI_GENERATED", "CONFIRMED", []),
        ("LICENSED", "CONFIRMED", ["SOURCE_NOT_ALLOWED"]),
        ("OWN", "UNCONFIRMED", ["RIGHTS_NOT_CONFIRMED"]),
    ],
)
async def test_an_item_shows_what_its_rights_gate_refuses(
    operator: Member, admin_db: asyncpg.Connection, source: str, rights: str, blocks: list[str]
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id, source=source, rights=rights)

    item = await create_item(operator.client, clip.version_id)

    assert item["rights_blocks"] == blocks


async def test_client_material_is_never_sold_as_stock(operator: Member, admin_db: asyncpg.Connection) -> None:
    project = await create_project(operator.client, operator.unit)
    clip = await insert_clip(
        admin_db,
        operator.unit,
        operator.user.id,
        source="CLIENT_PROVIDED",
        project_id=uuid.UUID(project["id"]),
    )

    item = await create_item(operator.client, clip.version_id)

    assert item["rights_blocks"] == ["SOURCE_NOT_ALLOWED"]


async def test_the_rights_gate_is_read_live(operator: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED', archived_at = now(), archived_by = created_by, "
        "archive_reason = 'Dicabut' WHERE id = $1",
        clip.id,
    )

    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert detail["rights_blocks"] == ["RIGHTS_NOT_CONFIRMED", "ASSET_ARCHIVED"]


# ---------------------------------------------------------------------- ideas and tasks
async def test_the_first_item_of_an_accepted_idea_puts_it_in_production(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    first = await insert_clip(admin_db, operator.unit, operator.user.id)
    second = await insert_clip(admin_db, operator.unit, operator.user.id)

    item = await create_item(operator.client, first.version_id, idea_id=idea["id"])
    await create_item(operator.client, second.version_id, idea_id=idea["id"])

    assert item["idea_id"] == idea["id"]
    moved = (await operator.client.get(f"{IDEAS}/{idea['id']}")).json()
    assert (moved["status"], moved["version"]) == ("IN_PRODUCTION", 2)
    assert await stock_events(admin_db, "stock_idea", idea["id"], "stock.idea.status_changed") == [
        (
            "stock.idea.status_changed",
            operator.user.id,
            {"from": "ACCEPTED", "to": "IN_PRODUCTION", "version": 2, "item_id": item["id"]},
        )
    ]
    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert [entry["event"] for entry in detail["timeline"]] == ["IDEA_CREATED", "ITEM_CREATED"]


@pytest.mark.parametrize("status", ["PROPOSED", "DONE", "DISCARDED"])
async def test_only_an_open_accepted_idea_takes_items(
    operator: Member, admin_db: asyncpg.Connection, status: str
) -> None:
    idea = await create_idea(operator.client, operator.unit)
    await admin_db.execute(
        "UPDATE app.stock_ideas SET status = $1 WHERE id = $2", status, uuid.UUID(idea["id"])
    )
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)

    response = await operator.client.post(
        ITEMS, json={"asset_version_id": str(clip.version_id), "idea_id": idea["id"]}
    )

    assert error_of(response) == (409, "IDEA_NOT_OPEN")


async def test_ideas_and_tasks_of_another_unit_are_not_found(
    operator: Member, owner: Member, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    other_task = await create_task(
        owner.client, business_units["CLIENT_SERVICES"], "Tugas lain", "Bukan stok."
    )
    own_task = await create_task(operator.client, operator.unit, "Klip kopi", "Lima klip uap kopi.")

    for body in ({"idea_id": str(uuid.uuid4())}, {"task_id": other_task["id"]}):
        response = await operator.client.post(ITEMS, json={"asset_version_id": str(clip.version_id), **body})
        assert error_of(response) == (404, "NOT_FOUND")

    item = await create_item(operator.client, clip.version_id, task_id=own_task["id"])
    assert item["task_id"] == own_task["id"]


# ---------------------------------------------------------------------- task link
async def test_an_operator_links_an_item_to_a_task_of_its_unit_later(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    # An agent drafts metadata only for the item of its task (DESIGN 11), so an item made without a task
    # must be linkable afterwards.
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    task = await create_task(operator.client, operator.unit, "Metadata klip", "Judul dan kata kunci.")

    linked = await operator.client.put(
        f"{ITEMS}/{item['id']}/task", json={"expected_version": 1, "task_id": task["id"]}
    )

    assert linked.status_code == 200, linked.text
    assert (linked.json()["task_id"], linked.json()["version"]) == (task["id"], 2)
    assert (await _item_row(admin_db, item["id"]))["task_id"] == uuid.UUID(task["id"])
    assert await stock_events(admin_db, "stock_item", item["id"], "stock.item.task_linked") == [
        ("stock.item.task_linked", operator.user.id, {"task_id": task["id"], "version": 2})
    ]

    same = await operator.client.put(
        f"{ITEMS}/{item['id']}/task", json={"expected_version": 2, "task_id": task["id"]}
    )
    assert (same.status_code, same.json()["version"]) == (200, 2)  # nothing changed, nothing recorded
    unlinked = await operator.client.put(
        f"{ITEMS}/{item['id']}/task", json={"expected_version": 2, "task_id": None}
    )
    assert (unlinked.json()["task_id"], unlinked.json()["version"]) == (None, 3)
    assert len(await stock_events(admin_db, "stock_item", item["id"], "stock.item.task_linked")) == 2


async def test_a_task_link_is_refused_for_another_units_task_a_stale_form_or_an_archived_item(
    operator: Member, owner: Member, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    other_task = await create_task(
        owner.client, business_units["CLIENT_SERVICES"], "Tugas lain", "Bukan stok."
    )
    own_task = await create_task(operator.client, operator.unit, "Klip kopi", "Lima klip uap kopi.")
    path = f"{ITEMS}/{item['id']}/task"

    foreign = await operator.client.put(path, json={"expected_version": 1, "task_id": other_task["id"]})
    missing = await operator.client.put(path, json={"expected_version": 1, "task_id": str(uuid.uuid4())})
    stale = await operator.client.put(path, json={"expected_version": 7, "task_id": own_task["id"]})
    assert error_of(foreign) == error_of(missing) == (404, "NOT_FOUND")
    assert error_of(stale) == (409, "VERSION_CONFLICT")
    assert (await _item_row(admin_db, item["id"]))["task_id"] is None

    await operator.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 1})
    archived = await operator.client.put(path, json={"expected_version": 2, "task_id": own_task["id"]})
    assert error_of(archived) == (409, "ITEM_ARCHIVED")


async def test_only_stock_editors_of_the_unit_link_tasks(
    operator: Member, viewer: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    task = await create_task(operator.client, operator.unit, "Klip kopi", "Lima klip uap kopi.")
    body = {"expected_version": 1, "task_id": task["id"]}

    denied = await viewer.client.put(f"{ITEMS}/{item['id']}/task", json=body)
    hidden = await outsider.client.put(f"{ITEMS}/{item['id']}/task", json=body)

    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.item.task_link",
        "stock.edit",
    )
    assert error_of(hidden) == (404, "NOT_FOUND")
    assert (await _item_row(admin_db, item["id"]))["task_id"] is None


# ---------------------------------------------------------------------- content facts
async def test_an_operator_attests_the_content_facts(operator: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    note = "Barista menuang susu ke gelas kaca."

    response = await operator.client.patch(
        f"{ITEMS}/{item['id']}/facts",
        json=facts_body(
            1,
            has_identifiable_people=True,
            release_names=["  Rilis Barista A "],
            content_note=note,
        ),
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["version"] == 2
    content = updated["content"]
    assert {
        key: content[key] for key in ("has_identifiable_people", "has_identifiable_property", "ai_tool")
    } == {
        "has_identifiable_people": True,
        "has_identifiable_property": False,
        "ai_tool": None,
    }
    assert content["release_names"] == ["Rilis Barista A"]
    assert content["content_note"] == note
    assert content["updated_by"] == {"id": str(operator.user.id), "display_name": operator.user.display_name}
    assert content["updated_at"] is not None
    assert [entry["event"] for entry in updated["timeline"]] == ["ITEM_CREATED", "FACTS_UPDATED"]
    events = await stock_events(admin_db, "stock_item", item["id"], "stock.item.facts_updated")
    assert events == [
        (
            "stock.item.facts_updated",
            operator.user.id,
            {
                "changed": [
                    "content_note",
                    "has_identifiable_people",
                    "has_identifiable_property",
                    "release_names",
                ],
                "version": 2,
            },
        )
    ]
    assert note not in str(events)
    assert "Rilis Barista" not in str(events)


async def test_an_ai_clip_names_its_generator(operator: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    missing = await operator.client.patch(
        f"{ITEMS}/{item['id']}/facts", json=facts_body(1, ai_generated=True, ai_tool=None)
    )
    assert error_of(missing) == (400, "VALIDATION_FAILED")
    assert field_errors(missing) == [("ai_tool", "required")]

    not_ai = await operator.client.patch(
        f"{ITEMS}/{item['id']}/facts", json=facts_body(1, ai_generated=False, ai_tool="Generator X")
    )
    assert field_errors(not_ai) == [("ai_tool", "NOT_APPLICABLE")]

    named = await operator.client.patch(
        f"{ITEMS}/{item['id']}/facts", json=facts_body(1, ai_generated=True, ai_tool=" Generator X ")
    )
    assert named.status_code == 200, named.text
    assert (named.json()["content"]["ai_generated"], named.json()["content"]["ai_tool"]) == (
        True,
        "Generator X",
    )
    assert named.json()["content"]["ai_generated_derived"] is False


async def test_a_derived_ai_flag_cannot_be_switched_off(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id, source="AI_GENERATED")
    item = await create_item(operator.client, clip.version_id)

    response = await operator.client.patch(
        f"{ITEMS}/{item['id']}/facts", json=facts_body(1, ai_generated=False)
    )

    assert error_of(response) == (409, "AI_FLAG_DERIVED")
    assert (await _item_row(admin_db, item["id"]))["ai_generated"] is True


@pytest.mark.parametrize(
    ("override", "field", "code"),
    [
        ({"release_names": ["Rilis A, Rilis B"]}, "release_names", "COMMA_NOT_ALLOWED"),
        ({"release_names": [f"Rilis {n}" for n in range(11)]}, "release_names", "TOO_MANY"),
        ({"content_note": "x" * 1001}, "content_note", "TOO_LONG"),
        ({"content_note": "Uap\u202ekopi"}, "content_note", "INVISIBLE_CHARACTER"),
        ({"ai_generated": True, "ai_tool": "x" * 61}, "ai_tool", "TOO_LONG"),
    ],
)
async def test_fact_text_is_refused_not_rewritten(
    operator: Member, admin_db: asyncpg.Connection, override: dict[str, Any], field: str, code: str
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    response = await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1, **override))

    assert error_of(response) == (400, "VALIDATION_FAILED")
    assert field_errors(response) == [(field, code)]


async def test_a_stale_facts_form_is_refused(operator: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    assert (await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1))).status_code == 200

    response = await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1))

    assert error_of(response) == (409, "VERSION_CONFLICT")


# ---------------------------------------------------------------------- archive
async def test_an_archived_item_stays_readable_and_no_longer_changes(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    archived = await operator.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 1})

    assert archived.status_code == 200, archived.text
    body = archived.json()
    assert (body["status"], body["version"]) == ("ARCHIVED", 2)
    assert body["archived_by"] == {"id": str(operator.user.id), "display_name": operator.user.display_name}
    assert body["timeline"][-1]["event"] == "ARCHIVED"
    assert await stock_events(admin_db, "stock_item", item["id"], "stock.item.archived") == [
        ("stock.item.archived", operator.user.id, {"version": 2})
    ]
    again = await operator.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 2})
    facts = await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(2))
    assert error_of(again) == error_of(facts) == (409, "ITEM_ARCHIVED")
    stale = await operator.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 1})
    assert error_of(stale) == (409, "VERSION_CONFLICT")


# ---------------------------------------------------------------------- listing
async def test_items_are_listed_newest_change_first_with_a_cursor_and_a_status_filter(
    operator: Member, harness: Harness, admin_db: asyncpg.Connection
) -> None:
    items = []
    for _ in range(3):
        clip = await insert_clip(admin_db, operator.unit, operator.user.id)
        items.append(await create_item(operator.client, clip.version_id))
        harness.clock.advance(timedelta(seconds=1))
    archived = await operator.client.post(f"{ITEMS}/{items[0]['id']}/archive", json={"expected_version": 1})
    assert archived.status_code == 200

    first = (await operator.client.get(ITEMS, params={"limit": 2})).json()
    rest = (await operator.client.get(ITEMS, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    active = (await operator.client.get(ITEMS, params={"status": "ACTIVE"})).json()

    assert [item["id"] for item in first["items"] + rest["items"]] == [
        items[0]["id"],
        items[2]["id"],
        items[1]["id"],
    ]
    assert rest["next_cursor"] is None
    assert {item["id"] for item in active["items"]} == {items[1]["id"], items[2]["id"]}
    bad = await operator.client.get(ITEMS, params={"cursor": "not-a-cursor"})
    assert field_errors(bad) == [("cursor", "invalid_cursor")]


# ---------------------------------------------------------------------- permissions
async def test_a_viewer_reads_items_and_changes_nothing(
    operator: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    other = await insert_clip(admin_db, operator.unit, operator.user.id)

    assert (await viewer.client.get(f"{ITEMS}/{item['id']}")).status_code == 200
    assert [entry["id"] for entry in (await viewer.client.get(ITEMS)).json()["items"]] == [item["id"]]

    created = await viewer.client.post(ITEMS, json={"asset_version_id": str(other.version_id)})
    assert error_of(created) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.item.create",
        "stock.edit",
    )
    facts = await viewer.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1))
    assert error_of(facts) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.item.facts_update",
        "stock.edit",
    )
    archive = await viewer.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 1})
    assert error_of(archive) == (403, "PERMISSION_DENIED")


async def test_roles_without_stock_permissions_are_refused(
    operator: Member, creative: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    read = await creative.client.get(f"{ITEMS}/{item['id']}")
    listed = await creative.client.get(ITEMS)

    assert error_of(read) == error_of(listed) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "stock.item.list",
        "stock.read",
    )


async def test_another_units_operator_sees_no_item(
    operator: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)

    assert error_of(await outsider.client.get(f"{ITEMS}/{item['id']}")) == (404, "NOT_FOUND")
    assert (await outsider.client.get(ITEMS)).json()["items"] == []
    facts = await outsider.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1))
    assert error_of(facts) == (404, "NOT_FOUND")
    scoped = await outsider.client.get(ITEMS, params={"business_unit_id": str(operator.unit)})
    assert error_of(scoped) == (403, "SCOPE_DENIED")
