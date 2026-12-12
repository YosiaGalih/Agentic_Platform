"""``/api/v1/creative-projects``: projects, asset selection and versioned briefs (docs/phase-2/DESIGN.md
sections 5.2 and 5.5; docs/phase-2/IMPLEMENTATION_PLAN.md Task 8). Assets are written straight to the
database in the state under test (``tests/support/creative.py``); selection reads nothing else."""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.creative.profiles import RenderProfile
from app.domains.creative.status import ProjectStatus

from tests.conftest import Harness, SeededUser, SeedUser, TestDatabase
from tests.support.agents import create_task, signed_in
from tests.support.assets import error_of, field_errors, insert_render_output, last_denial
from tests.support.creative import (
    PROJECTS,
    StoredAsset,
    brief_body,
    create_brief,
    create_project,
    insert_asset,
    project_events,
    released_together,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


@dataclass(frozen=True)
class Member:
    user: SeededUser
    client: httpx.AsyncClient
    unit: uuid.UUID


async def _member(
    harness: Harness, seed_user: SeedUser, units: dict[str, uuid.UUID], name: str, role: str, unit: str
) -> Member:
    user, client = await signed_in(harness, seed_user, name, (role, None if role == "owner" else unit))
    return Member(user, client, units[unit])


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(
        harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES"
    )


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(
        harness, seed_user, business_units, "pemasaran", "marketing_operator", "CLIENT_SERVICES"
    )


@pytest.fixture
async def stock(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A creative producer of another unit."""
    return await _member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


async def _get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _asset(admin_db: asyncpg.Connection, member: Member, **kwargs: Any) -> StoredAsset:
    return await insert_asset(admin_db, member.unit, member.user.id, **kwargs)


async def _select(client: httpx.AsyncClient, project_id: str, asset_id: uuid.UUID) -> httpx.Response:
    return await client.post(f"{PROJECTS}/{project_id}/assets", json={"asset_id": str(asset_id)})


async def _selected(client: httpx.AsyncClient, project_id: str) -> list[str]:
    return [item["asset"]["id"] for item in (await _get(client, f"{PROJECTS}/{project_id}/assets"))["items"]]


async def _approve(client: httpx.AsyncClient, project_id: str, brief_id: str) -> httpx.Response:
    return await client.post(f"{PROJECTS}/{project_id}/briefs/{brief_id}/approve")


async def _finalize(admin_db: asyncpg.Connection, project_id: str, version_id: uuid.UUID) -> None:
    """Stand in for an approved review (Task 14): the project's content is frozen until it is reopened."""
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = 'APPROVED', approved_version_id = $2 WHERE id = $1",
        uuid.UUID(project_id),
        version_id,
    )


# ---------------------------------------------------------------------- projects
async def test_a_creative_operator_creates_a_draft_project_and_reads_it_back(
    creative: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(
        creative.client, creative.unit, " Video profil kedai ", description="Untuk IG"
    )

    assert {key: project[key] for key in ("title", "description", "status", "version", "revision_round")} == {
        "title": "Video profil kedai",
        "description": "Untuk IG",
        "status": "DRAFT",
        "version": 1,
        "revision_round": 0,
    }
    assert [
        project[key] for key in ("task_id", "approved_brief_id", "approved_version_id", "output_asset_id")
    ] == [None] * 4
    assert project["business_unit_id"] == str(creative.unit)
    assert project["created_by"] == {"id": str(creative.user.id), "display_name": creative.user.display_name}
    assert await _get(creative.client, f"{PROJECTS}/{project['id']}") == project
    # Identifiers and the status only: the title is user text.
    assert await project_events(admin_db, project["id"], "creative.project.created") == [
        ("creative.project.created", creative.user.id, {"status": "DRAFT", "task_id": None})
    ]


async def test_projects_are_listed_newest_change_first_within_the_units_the_user_reads(
    creative: Member, stock: Member, harness: Harness
) -> None:
    first = await create_project(creative.client, creative.unit, "Pagi")
    second = await create_project(creative.client, creative.unit, "Siang")
    third = await create_project(creative.client, creative.unit, "Sore")
    await create_project(stock.client, stock.unit, "Unit lain")
    harness.clock.advance(timedelta(seconds=5))
    renamed = await creative.client.patch(
        f"{PROJECTS}/{first['id']}", json={"expected_version": 1, "title": "Pagi hari"}
    )
    assert renamed.status_code == 200, renamed.text

    page = await _get(creative.client, f"{PROJECTS}?limit=2")
    rest = await _get(creative.client, f"{PROJECTS}?limit=2&cursor={page['next_cursor']}")

    assert [item["id"] for item in page["items"]] == [first["id"], third["id"]]
    assert [item["id"] for item in rest["items"]] == [second["id"]]
    assert rest["next_cursor"] is None
    assert (await _get(creative.client, f"{PROJECTS}?status=BRIEF_APPROVED"))["items"] == []
    assert len((await _get(creative.client, f"{PROJECTS}?status=DRAFT"))["items"]) == 3


async def test_another_units_project_is_not_found_and_naming_that_unit_is_refused(
    creative: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    theirs = await create_project(stock.client, stock.unit, "Rahasia unit lain")
    path = f"{PROJECTS}/{theirs['id']}"

    assert error_of(await creative.client.get(path)) == (404, "NOT_FOUND")
    assert error_of(await creative.client.get(f"{PROJECTS}/{uuid.uuid4()}")) == (404, "NOT_FOUND")
    assert error_of(await creative.client.patch(path, json={"expected_version": 1, "title": "x"})) == (
        404,
        "NOT_FOUND",
    )
    assert error_of(await creative.client.get(f"{path}/assets")) == (404, "NOT_FOUND")
    assert error_of(await creative.client.get(f"{path}/briefs")) == (404, "NOT_FOUND")
    assert error_of(await creative.client.post(f"{path}/briefs", json=brief_body())) == (404, "NOT_FOUND")
    listed = await creative.client.get(PROJECTS, params={"business_unit_id": str(stock.unit)})
    assert error_of(listed) == (403, "SCOPE_DENIED")
    assert (await last_denial(admin_db, creative.user.id))[:2] == ("scope_denied", "creative.project.list")
    created = await creative.client.post(PROJECTS, json={"business_unit_id": str(stock.unit), "title": "x"})
    assert error_of(created) == (403, "SCOPE_DENIED")
    assert (await last_denial(admin_db, creative.user.id))[:2] == ("scope_denied", "creative.project.create")


async def test_a_marketing_operator_reads_projects_but_does_not_change_them(
    creative: Member, marketing: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    asset = await _asset(admin_db, creative)
    path = f"{PROJECTS}/{project['id']}"

    assert (await _get(marketing.client, path))["id"] == project["id"]
    assert (await _get(marketing.client, f"{path}/assets"))["items"] == []
    assert (await _get(marketing.client, f"{path}/briefs"))["items"] == []
    client = marketing.client
    attempts: list[tuple[str, Callable[[], Awaitable[httpx.Response]]]] = [
        (
            "creative.project.create",
            lambda: client.post(PROJECTS, json={"business_unit_id": str(creative.unit), "title": "x"}),
        ),
        ("creative.project.update", lambda: client.patch(path, json={"expected_version": 1, "title": "x"})),
        ("creative.project.asset.select", lambda: _select(client, project["id"], asset.id)),
        ("creative.project.asset.remove", lambda: client.delete(f"{path}/assets/{asset.id}")),
        ("creative.brief.create", lambda: client.post(f"{path}/briefs", json=brief_body())),
    ]
    for action, attempt in attempts:
        assert error_of(await attempt()) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, marketing.user.id) == (
            "permission_denied",
            action,
            "creative.edit",
        )
    assert await _get(creative.client, path) == project


async def test_a_user_without_creative_access_sees_no_project(
    creative: Member, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    sales, client = await signed_in(harness, seed_user, "penjualan", ("sales_cs", "CLIENT_SERVICES"))

    assert error_of(await client.get(PROJECTS)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.id) == (
        "permission_denied",
        "creative.project.list",
        "creative.read",
    )
    assert error_of(await client.get(f"{PROJECTS}/{project['id']}")) == (403, "PERMISSION_DENIED")
    assert error_of(await client.get(f"{PROJECTS}/{project['id']}/assets")) == (403, "PERMISSION_DENIED")


async def test_renaming_uses_optimistic_locking_and_records_field_names_only(
    creative: Member, harness: Harness, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit, "Draf", description="Lama")
    path = f"{PROJECTS}/{project['id']}"
    harness.clock.advance(timedelta(seconds=5))

    renamed = await creative.client.patch(
        path, json={"expected_version": 1, "title": "Final", "description": None}
    )
    stale = await creative.client.patch(path, json={"expected_version": 1, "title": "Lain"})
    unchanged = await creative.client.patch(path, json={"expected_version": 2, "title": "Final"})

    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert (body["title"], body["description"], body["version"]) == ("Final", None, 2)
    assert body["updated_at"] > project["updated_at"]
    assert error_of(stale) == (409, "VERSION_CONFLICT")
    assert unchanged.json()["version"] == 2  # nothing changed, nothing recorded
    assert await project_events(admin_db, project["id"], "creative.project.updated") == [
        ("creative.project.updated", creative.user.id, {"changed": ["description", "title"], "version": 2})
    ]
    assert field_errors(await creative.client.patch(path, json={"expected_version": 2, "title": None})) == [
        ("title", "null_not_allowed")
    ]
    assert field_errors(await creative.client.patch(path, json={"expected_version": 2})) == [
        ("body", "no_changes")
    ]
    assert (
        field_errors(await creative.client.patch(path, json={"expected_version": 2, "status": "APPROVED"}))[
            0
        ][0]
        == "status"
    )


@pytest.mark.parametrize(
    ("title", "code"),
    [("   ", "too_short"), ("x" * 201, "too_long"), ("Video" + BIDI + "lacol", "bidi_control_characters")],
)
async def test_project_titles_are_single_lines_of_text(creative: Member, title: str, code: str) -> None:
    response = await creative.client.post(
        PROJECTS, json={"business_unit_id": str(creative.unit), "title": title}
    )

    assert field_errors(response) == [("title", code)]


async def test_a_project_links_to_a_task_of_its_unit_and_a_task_has_one_project(
    creative: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(creative.client, creative.unit, "Video profil")
    their_task = await create_task(stock.client, stock.unit, "Tugas unit lain")

    project = await create_project(creative.client, creative.unit, task_id=task["id"])
    again = await creative.client.post(
        PROJECTS, json={"business_unit_id": str(creative.unit), "title": "Kedua", "task_id": task["id"]}
    )
    foreign = await creative.client.post(
        PROJECTS, json={"business_unit_id": str(creative.unit), "title": "Asing", "task_id": their_task["id"]}
    )
    missing = await creative.client.post(
        PROJECTS,
        json={"business_unit_id": str(creative.unit), "title": "Hilang", "task_id": str(uuid.uuid4())},
    )

    assert project["task_id"] == task["id"]
    assert error_of(again) == (409, "TASK_ALREADY_HAS_PROJECT")
    assert error_of(foreign) == (404, "NOT_FOUND")  # another unit's task and a missing one look the same
    assert error_of(missing) == (404, "NOT_FOUND")
    assert await admin_db.fetchval("SELECT count(*) FROM app.creative_projects") == 1
    assert (await project_events(admin_db, project["id"], "creative.project.created"))[0][2] == {
        "status": "DRAFT",
        "task_id": task["id"],
    }


# ---------------------------------------------------------------------- asset selection
async def test_a_ready_asset_is_selected_once_and_listed_with_who_selected_it(
    creative: Member, harness: Harness, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    asset = await _asset(admin_db, creative, title="Seduh pagi")
    harness.clock.advance(timedelta(seconds=5))

    added = await _select(creative.client, project["id"], asset.id)
    harness.clock.advance(timedelta(seconds=5))
    again = await _select(creative.client, project["id"], asset.id)

    assert added.status_code == 201, added.text
    assert again.status_code == 200, again.text
    assert again.json() == added.json()  # selecting again changes nothing
    entry = added.json()
    assert (entry["asset"]["id"], entry["asset"]["title"], entry["asset"]["status"]) == (
        str(asset.id),
        "Seduh pagi",
        "READY",
    )
    assert entry["added_by"] == {"id": str(creative.user.id), "display_name": creative.user.display_name}
    assert await _selected(creative.client, project["id"]) == [str(asset.id)]
    after = await _get(creative.client, f"{PROJECTS}/{project['id']}")
    # The project moved up the list; its version (the optimistic lock of title edits) did not change.
    assert (after["version"], after["updated_at"] > project["updated_at"]) == (1, True)
    assert await project_events(admin_db, project["id"], "creative.project.updated") == []


@pytest.mark.parametrize("status", ["PROCESSING", "QUARANTINED", "REJECTED"])
async def test_an_asset_the_worker_has_not_accepted_is_not_selectable(
    creative: Member, admin_db: asyncpg.Connection, status: str
) -> None:
    project = await create_project(creative.client, creative.unit)
    asset = await _asset(admin_db, creative, status=status)

    assert error_of(await _select(creative.client, project["id"], asset.id)) == (409, "ASSET_NOT_READY")
    assert await _selected(creative.client, project["id"]) == []


async def test_archived_assets_and_render_outputs_are_not_selectable(
    creative: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    archived = await _asset(admin_db, creative, archived=True)
    rendered = await insert_render_output(admin_db, creative.unit)

    assert error_of(await _select(creative.client, project["id"], archived.id)) == (409, "ASSET_ARCHIVED")
    assert error_of(await _select(creative.client, project["id"], rendered)) == (
        409,
        "RENDER_OUTPUT_NOT_SELECTABLE",
    )


async def test_client_material_is_selectable_only_in_its_own_project(
    creative: Member, admin_db: asyncpg.Connection
) -> None:
    ours = await create_project(creative.client, creative.unit, "Proyek klien A")
    other = await create_project(creative.client, creative.unit, "Proyek klien B")
    material = await _asset(admin_db, creative, source="CLIENT_PROVIDED", project_id=uuid.UUID(ours["id"]))

    assert (await _select(creative.client, ours["id"], material.id)).status_code == 201
    assert error_of(await _select(creative.client, other["id"], material.id)) == (
        409,
        "ASSET_BOUND_TO_OTHER_PROJECT",
    )


async def test_usage_rights_do_not_block_selection(creative: Member, admin_db: asyncpg.Connection) -> None:
    project = await create_project(creative.client, creative.unit)
    revoked = await _asset(admin_db, creative, rights="REVOKED")
    unconfirmed = await _asset(admin_db, creative, source="LICENSED")

    for asset in (revoked, unconfirmed):
        assert (await _select(creative.client, project["id"], asset.id)).status_code == 201
    listed = (await _get(creative.client, f"{PROJECTS}/{project['id']}/assets"))["items"]
    assert sorted(item["asset"]["rights_status"] for item in listed) == ["REVOKED", "UNCONFIRMED"]


async def test_another_units_asset_is_not_found(
    creative: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    theirs = await _asset(admin_db, stock)

    assert error_of(await _select(creative.client, project["id"], theirs.id)) == (404, "NOT_FOUND")
    assert error_of(await _select(creative.client, project["id"], uuid.uuid4())) == (404, "NOT_FOUND")
    assert await admin_db.fetchval("SELECT count(*) FROM app.project_assets") == 0


async def test_a_project_selects_at_most_fifty_assets(creative: Member, admin_db: asyncpg.Connection) -> None:
    project = await create_project(creative.client, creative.unit)
    selected = [await _asset(admin_db, creative, title=f"Klip {n}") for n in range(50)]
    await admin_db.executemany(
        "INSERT INTO app.project_assets (project_id, asset_id, business_unit_id, added_by, added_at) "
        "VALUES ($1, $2, $3, $4, now())",
        [(uuid.UUID(project["id"]), asset.id, creative.unit, creative.user.id) for asset in selected],
    )
    one_more = await _asset(admin_db, creative)

    assert error_of(await _select(creative.client, project["id"], one_more.id)) == (
        409,
        "PROJECT_ASSET_LIMIT",
    )
    assert (
        await _select(creative.client, project["id"], selected[0].id)
    ).status_code == 200  # still selected
    removed = await creative.client.delete(f"{PROJECTS}/{project['id']}/assets/{selected[0].id}")
    assert removed.status_code == 204
    assert (await _select(creative.client, project["id"], one_more.id)).status_code == 201


async def test_removing_an_asset_from_the_selection_is_idempotent(
    creative: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    kept, dropped = await _asset(admin_db, creative), await _asset(admin_db, creative)
    for asset in (kept, dropped):
        assert (await _select(creative.client, project["id"], asset.id)).status_code == 201

    first = await creative.client.delete(f"{PROJECTS}/{project['id']}/assets/{dropped.id}")
    second = await creative.client.delete(f"{PROJECTS}/{project['id']}/assets/{dropped.id}")

    assert (first.status_code, second.status_code) == (204, 204)
    assert await _selected(creative.client, project["id"]) == [str(kept.id)]
    assert await admin_db.fetchval("SELECT count(*) FROM app.assets WHERE id = $1", dropped.id) == 1


async def test_the_content_of_an_approved_project_is_frozen(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    asset, newer = await _asset(admin_db, creative), await _asset(admin_db, creative)
    assert (await _select(creative.client, project["id"], asset.id)).status_code == 201
    brief = await create_brief(creative.client, project["id"])
    await _finalize(admin_db, project["id"], asset.version_id)
    path = f"{PROJECTS}/{project['id']}"

    for response in (
        await _select(creative.client, project["id"], newer.id),
        await creative.client.delete(f"{path}/assets/{asset.id}"),
        await creative.client.post(f"{path}/briefs", json=brief_body()),
        await _approve(owner.client, project["id"], brief["id"]),
    ):
        assert error_of(response) == (409, "PROJECT_FINALIZED")
    assert await _selected(creative.client, project["id"]) == [str(asset.id)]
    renamed = await creative.client.patch(path, json={"expected_version": 1, "title": "Nama baru"})
    assert renamed.status_code == 200, renamed.text  # the title is not content


# ---------------------------------------------------------------------- briefs
async def test_briefs_are_numbered_versions_listed_newest_first(creative: Member) -> None:
    project = await create_project(creative.client, creative.unit)

    first = await create_brief(
        creative.client, project["id"], key_messages=["  Kopi lokal  "], style_notes="  "
    )
    second = await create_brief(
        creative.client, project["id"], target_duration_seconds=180, profile="square_1080"
    )
    page = await _get(creative.client, f"{PROJECTS}/{project['id']}/briefs?limit=1")
    rest = await _get(
        creative.client, f"{PROJECTS}/{project['id']}/briefs?limit=1&cursor={page['next_cursor']}"
    )

    assert (first["version_number"], second["version_number"]) == (1, 2)
    assert (first["key_messages"], first["style_notes"], first["status"]) == (["Kopi lokal"], None, "DRAFT")
    assert (second["target_duration_seconds"], second["profile"]) == (180, "square_1080")
    assert first["created_by"] == {"id": str(creative.user.id), "display_name": creative.user.display_name}
    assert (first["created_by_run_id"], first["approved_by"], first["approved_at"]) == (None, None, None)
    assert [item["id"] for item in page["items"]] == [second["id"]]
    assert [item["id"] for item in rest["items"]] == [first["id"]]
    assert rest["next_cursor"] is None
    assert (await _get(creative.client, f"{PROJECTS}/{project['id']}"))["status"] == "DRAFT"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"key_messages": []}, ("key_messages", "too_short")),
        ({"key_messages": ["satu", "dua", "tiga", "empat", "lima", "enam"]}, ("key_messages", "too_long")),
        ({"key_messages": ["x" * 201]}, ("key_messages.0", "too_long")),
        ({"key_messages": ["baris\nkedua"]}, ("key_messages.0", "control_characters")),
        ({"key_messages": ["Kopi " + BIDI + "lokal"]}, ("key_messages.0", "bidi_control_characters")),
        ({"key_messages": ["  "]}, ("key_messages.0", "too_short")),
        ({"objective": "  "}, ("objective", "too_short")),
        ({"objective": "x" * 1001}, ("objective", "too_long")),
        ({"audience": "dua\nbaris"}, ("audience", "control_characters")),
        ({"audience": "x" * 201}, ("audience", "too_long")),
        ({"target_duration_seconds": 4}, ("target_duration_seconds", "greater_than_equal")),
        ({"target_duration_seconds": 181}, ("target_duration_seconds", "less_than_equal")),
        ({"target_duration_seconds": "30"}, ("target_duration_seconds", "int_type")),
        ({"profile": "landscape_4k"}, ("profile", "literal_error")),
        ({"style_notes": "x" * 1001}, ("style_notes", "too_long")),
        ({"status": "APPROVED"}, ("status", "extra_forbidden")),
    ],
)
async def test_brief_fields_are_validated(
    creative: Member, admin_db: asyncpg.Connection, change: dict[str, Any], error: tuple[str, str]
) -> None:
    project = await create_project(creative.client, creative.unit)

    response = await creative.client.post(f"{PROJECTS}/{project['id']}/briefs", json=brief_body(**change))

    assert field_errors(response) == [error]
    assert await admin_db.fetchval("SELECT count(*) FROM app.creative_briefs") == 0


async def test_only_an_approver_approves_a_brief(
    creative: Member, owner: Member, harness: Harness, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    brief = await create_brief(creative.client, project["id"])
    harness.clock.advance(timedelta(seconds=5))

    refused = await _approve(creative.client, project["id"], brief["id"])
    approved = await _approve(owner.client, project["id"], brief["id"])

    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "creative.brief.approve",
        "creative.approve",
    )
    assert approved.status_code == 200, approved.text
    result = approved.json()
    assert (result["brief"]["status"], result["brief"]["approved_by"]["id"]) == (
        "APPROVED",
        str(owner.user.id),
    )
    assert result["brief"]["approved_at"] is not None
    assert {key: result["project"][key] for key in ("status", "approved_brief_id", "version")} == {
        "status": "BRIEF_APPROVED",
        "approved_brief_id": brief["id"],
        "version": 2,
    }
    assert result["project"]["updated_at"] > project["updated_at"]
    assert await _get(creative.client, f"{PROJECTS}/{project['id']}") == result["project"]
    assert await project_events(admin_db, project["id"], "creative.brief.approved") == [
        (
            "creative.brief.approved",
            owner.user.id,
            {
                "brief_id": brief["id"],
                "brief_version": 1,
                "previous_brief_id": None,
                "status_from": "DRAFT",
                "status_to": "BRIEF_APPROVED",
                "version": 2,
            },
        )
    ]


async def test_approving_the_approved_brief_again_changes_nothing(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    brief = await create_brief(creative.client, project["id"])

    first = await _approve(owner.client, project["id"], brief["id"])
    second = await _approve(owner.client, project["id"], brief["id"])

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json() == first.json()
    assert len(await project_events(admin_db, project["id"], "creative.brief.approved")) == 1


async def test_only_the_newest_brief_can_be_approved_and_a_newer_one_replaces_the_approval(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit)
    first = await create_brief(creative.client, project["id"])
    assert (await _approve(owner.client, project["id"], first["id"])).status_code == 200
    second = await create_brief(creative.client, project["id"], objective="Tujuan yang diperbarui.")
    third = await create_brief(creative.client, project["id"], objective="Tujuan terbaru.")

    stale = await _approve(owner.client, project["id"], second["id"])
    newest = await _approve(owner.client, project["id"], third["id"])

    assert error_of(stale) == (409, "BRIEF_NOT_LATEST")
    assert newest.status_code == 200, newest.text
    # Approving a later version keeps the project where it is; the earlier approval stays in the history.
    assert (newest.json()["project"]["status"], newest.json()["project"]["approved_brief_id"]) == (
        "BRIEF_APPROVED",
        third["id"],
    )
    statuses = {
        item["id"]: item["status"]
        for item in (await _get(creative.client, f"{PROJECTS}/{project['id']}/briefs"))["items"]
    }
    assert statuses == {first["id"]: "APPROVED", second["id"]: "DRAFT", third["id"]: "APPROVED"}
    events = await project_events(admin_db, project["id"], "creative.brief.approved")
    assert [(m["brief_version"], m["previous_brief_id"], m["status_to"]) for _, _, m in events] == [
        (1, None, "BRIEF_APPROVED"),
        (3, first["id"], "BRIEF_APPROVED"),
    ]


async def test_a_brief_is_approved_only_through_its_own_project(
    creative: Member, owner: Member, stock: Member
) -> None:
    project = await create_project(creative.client, creative.unit)
    other = await create_project(creative.client, creative.unit, "Proyek lain")
    brief = await create_brief(creative.client, other["id"])
    theirs = await create_project(stock.client, stock.unit)
    their_brief = await create_brief(stock.client, theirs["id"])

    assert error_of(await _approve(owner.client, project["id"], brief["id"])) == (404, "NOT_FOUND")
    assert error_of(await _approve(owner.client, project["id"], str(uuid.uuid4()))) == (404, "NOT_FOUND")
    assert error_of(await _approve(creative.client, theirs["id"], their_brief["id"])) == (404, "NOT_FOUND")
    assert (await _get(creative.client, f"{PROJECTS}/{other['id']}"))["status"] == "DRAFT"


# ---------------------------------------------------------------------- concurrency and the schema
async def test_two_projects_created_at_once_for_one_task_are_one_project_and_one_conflict(
    creative: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    task = await create_task(creative.client, creative.unit, "Video profil")
    body = {"business_unit_id": str(creative.unit), "title": "Proyek", "task_id": task["id"]}

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.tasks WHERE id = $1 FOR UPDATE",
        [uuid.UUID(task["id"])],
        [creative.client.post(PROJECTS, json=body) for _ in range(2)],
    )

    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    assert {r.json()["code"] for r in responses if r.status_code == 409} == {"TASK_ALREADY_HAS_PROJECT"}
    assert await admin_db.fetchval("SELECT count(*) FROM app.creative_projects") == 1


async def test_selections_made_at_once_never_pass_the_limit(
    creative: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    project = await create_project(creative.client, creative.unit)
    selected = [await _asset(admin_db, creative) for _ in range(49)]
    await admin_db.executemany(
        "INSERT INTO app.project_assets (project_id, asset_id, business_unit_id, added_by, added_at) "
        "VALUES ($1, $2, $3, $4, now())",
        [(uuid.UUID(project["id"]), asset.id, creative.unit, creative.user.id) for asset in selected],
    )
    last = [await _asset(admin_db, creative) for _ in range(5)]

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.assets WHERE id = ANY($1::uuid[]) FOR UPDATE",
        [[asset.id for asset in last]],
        [_select(creative.client, project["id"], asset.id) for asset in last],
    )

    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409, 409], [r.text for r in responses]
    assert {r.json()["code"] for r in responses if r.status_code == 409} == {"PROJECT_ASSET_LIMIT"}
    assert await admin_db.fetchval("SELECT count(*) FROM app.project_assets") == 50


async def test_brief_versions_written_at_once_get_consecutive_numbers(
    creative: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    project = await create_project(creative.client, creative.unit)
    path = f"{PROJECTS}/{project['id']}/briefs"

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE",
        [uuid.UUID(project["id"])],
        [creative.client.post(path, json=brief_body()) for _ in range(4)],
    )

    assert [r.status_code for r in responses] == [201] * 4, [r.text for r in responses]
    assert sorted(r.json()["version_number"] for r in responses) == [1, 2, 3, 4]


async def test_an_asset_archived_while_it_is_being_selected_is_not_selected(
    creative: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    project = await create_project(creative.client, creative.unit)
    asset = await _asset(admin_db, creative)

    archived, selected = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.assets WHERE id = $1 FOR UPDATE",
        [asset.id],
        [
            creative.client.post(f"/api/v1/assets/{asset.id}/archive", json={"reason": "Lisensi habis"}),
            _select(creative.client, project["id"], asset.id),
        ],
    )

    assert archived.status_code == 200, archived.text
    assert error_of(selected) == (409, "ASSET_ARCHIVED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.project_assets") == 0


async def _accepted_values(admin_db: asyncpg.Connection, table: str, column: str) -> list[str]:
    """The values a CHECK constraint of the table allows in the column (``column IN (...)``)."""
    definitions = await admin_db.fetch(
        "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
        "WHERE conrelid = $1::regclass AND contype = 'c'",
        f"app.{table}",
    )
    for row in definitions:
        if f"({column})::text = ANY" in row["definition"]:
            return re.findall(r"'([^']+)'::character varying", row["definition"])
    raise AssertionError(f"no CHECK constraint lists the values of {table}.{column}")


async def test_the_code_knows_exactly_the_statuses_and_profiles_the_database_accepts(
    admin_db: asyncpg.Connection,
) -> None:
    assert [s.value for s in ProjectStatus] == await _accepted_values(admin_db, "creative_projects", "status")
    profiles = [p.value for p in RenderProfile]
    for table in ("creative_briefs", "storyboards", "render_jobs"):
        assert profiles == await _accepted_values(admin_db, table, "profile"), table
