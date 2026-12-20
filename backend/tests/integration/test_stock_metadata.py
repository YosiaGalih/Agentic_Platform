"""Versioned metadata of a stock item and its checklist per marketplace (docs/phase-3/DESIGN.md sections 5.3
and 5.4; IMPLEMENTATION_PLAN.md Task 4)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import Member, member
from tests.support.stock import (
    ITEMS,
    create_item,
    facts_body,
    insert_agent_metadata,
    insert_clip,
    metadata_body,
    stock_events,
)

TAB = "\t"


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


@pytest.fixture
async def item(operator: Member, admin_db: asyncpg.Connection) -> dict[str, Any]:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    return await create_item(operator.client, clip.version_id)


def versions_of(item_id: str) -> str:
    return f"{ITEMS}/{item_id}/metadata-versions"


async def write(member: Member, item_id: str, **overrides: Any) -> dict[str, Any]:
    response = await member.client.post(versions_of(item_id), json=metadata_body(**overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def _hash(version: dict[str, Any]) -> str:
    canonical = json.dumps(
        {key: version[key] for key in ("title", "description", "keywords", "categories")},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


# ---------------------------------------------------------------------- versions
async def test_each_save_is_a_new_immutable_version_and_becomes_current(
    operator: Member, item: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    first = await write(operator, item["id"], keywords=["Kopi", "kopi", "uap", "pagi", "kafe"])
    second = await write(operator, item["id"], title="Uap kopi pagi", categories={})

    assert (first["version_number"], second["version_number"]) == (1, 2)
    assert first["keywords"] == ["kopi", "uap", "pagi", "kafe"]
    assert (first["author"], first["created_by"]["id"]) == ("PERSON", str(operator.user.id))
    assert first["content_hash"] == _hash(first)
    assert second["categories"] == {}
    listed = (await operator.client.get(versions_of(item["id"]))).json()
    assert [v["id"] for v in listed["items"]] == [second["id"], first["id"]]
    assert [v["current"] for v in listed["items"]] == [True, False]
    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert detail["current_metadata_version_id"] == second["id"]
    assert [entry["event"] for entry in detail["timeline"]] == [
        "ITEM_CREATED",
        "METADATA_VERSION_CREATED",
        "METADATA_VERSION_CREATED",
    ]
    assert await stock_events(admin_db, "stock_item", item["id"], "stock.metadata.version_created") == [
        (
            "stock.metadata.version_created",
            operator.user.id,
            {"metadata_version_id": first["id"], "version_number": 1},
        ),
        (
            "stock.metadata.version_created",
            operator.user.id,
            {"metadata_version_id": second["id"], "version_number": 2},
        ),
    ]


@pytest.mark.parametrize(
    ("override", "field", "code"),
    [
        ({"title": "=HYPERLINK(1)"}, "title", "FORMULA_PREFIX"),
        ({"title": "  +kopi"}, "title", "FORMULA_PREFIX"),
        ({"description": "@kopi pagi"}, "description", "FORMULA_PREFIX"),
        ({"description": f"{TAB}kopi"}, "description", "FORMULA_PREFIX"),
        ({"title": "Kopi, uap"}, "title", "COMMA_NOT_ALLOWED"),
        ({"title": "x" * 201}, "title", "TOO_LONG"),
        ({"keywords": []}, "keywords", "EMPTY"),
        ({"keywords": ["kopi, uap"]}, "keywords", "COMMA_NOT_ALLOWED"),
        ({"keywords": [f"kata{n}" for n in range(51)]}, "keywords", "TOO_MANY"),
        ({"keywords": ["-kopi"]}, "keywords", "FORMULA_PREFIX"),
        ({"categories": {"pond5": "Food"}}, "categories", "UNKNOWN_PLATFORM"),
        ({"categories": {"adobe_stock": "=1+1"}}, "categories.adobe_stock", "FORMULA_PREFIX"),
        (
            {"categories": {"shutterstock": ["Food", "Drink", "A", "B", "C", "D"]}},
            "categories.shutterstock",
            "TOO_MANY",
        ),
        ({"categories": {"adobe_stock": "  "}}, "categories.adobe_stock", "EMPTY"),
    ],
)
async def test_metadata_text_is_refused_not_rewritten(
    operator: Member, item: dict[str, Any], override: dict[str, Any], field: str, code: str
) -> None:
    response = await operator.client.post(versions_of(item["id"]), json=metadata_body(**override))

    assert error_of(response) == (400, "VALIDATION_FAILED")
    assert field_errors(response) == [(field, code)]


async def test_an_archived_item_takes_no_new_metadata(operator: Member, item: dict[str, Any]) -> None:
    await operator.client.post(f"{ITEMS}/{item['id']}/archive", json={"expected_version": 1})

    response = await operator.client.post(versions_of(item["id"]), json=metadata_body())

    assert error_of(response) == (409, "ITEM_ARCHIVED")


# ---------------------------------------------------------------------- agent drafts
async def test_an_agent_draft_is_adopted_as_a_new_person_version(
    operator: Member, item: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    mine = await write(operator, item["id"])
    draft = await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 2)

    listed = (await operator.client.get(versions_of(item["id"]))).json()["items"]
    assert [(v["version_number"], v["author"], v["current"]) for v in listed] == [
        (2, "AGENT", False),
        (1, "PERSON", True),
    ]
    assert listed[0]["created_by"] is None
    assert listed[0]["created_by_run_id"] is not None

    response = await operator.client.post(f"{versions_of(item['id'])}/{draft}/adopt")

    assert response.status_code == 201, response.text
    adopted = response.json()
    assert (adopted["version_number"], adopted["author"], adopted["current"]) == (3, "PERSON", True)
    assert adopted["adopted_from_id"] == str(draft)
    assert (adopted["title"], adopted["keywords"]) == ("Draf agent uap kopi", ["kopi", "uap", "draf"])
    assert adopted["content_hash"] == _hash(adopted)
    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert detail["current_metadata_version_id"] == adopted["id"]
    assert await stock_events(admin_db, "stock_item", item["id"], "stock.metadata.adopted") == [
        (
            "stock.metadata.adopted",
            operator.user.id,
            {"metadata_version_id": adopted["id"], "adopted_from_id": str(draft), "version_number": 3},
        )
    ]
    again = await operator.client.post(f"{versions_of(item['id'])}/{mine['id']}/adopt")
    assert error_of(again) == (409, "ALREADY_HUMAN")


async def test_an_agent_draft_never_becomes_current_by_itself(
    operator: Member, item: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 1)

    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    written = await write(operator, item["id"])

    assert detail["current_metadata_version_id"] is None
    assert written["version_number"] == 2
    checklist = (
        await operator.client.get(f"{ITEMS}/{item['id']}/checklist", params={"platform": "adobe_stock"})
    ).json()
    assert checklist["metadata_version_id"] == written["id"]


async def test_another_items_version_is_not_found(
    operator: Member, item: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    other = await create_item(operator.client, clip.version_id)
    draft = await insert_agent_metadata(admin_db, other["id"], operator.unit, operator.user.id, 1)

    response = await operator.client.post(f"{versions_of(item['id'])}/{draft}/adopt")

    assert error_of(response) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- checklist
async def test_the_checklist_reads_the_clip_the_facts_and_the_current_metadata(
    operator: Member, viewer: Member, item: dict[str, Any]
) -> None:
    empty = await viewer.client.get(f"{ITEMS}/{item['id']}/checklist", params={"platform": "adobe_stock"})
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert (body["platform_key"], body["rule_set_version"], body["passed"]) == (
        "adobe_stock",
        "adobe_stock.video.2026-12-19",
        False,
    )
    assert body["metadata_version_id"] is None
    assert body["disclaimer"] == "Checklist lulus tidak menjamin diterima marketplace."
    results = {entry["code"]: entry for entry in body["items"]}
    assert results["CONTENT_FACTS"]["result"] == "FAIL"
    assert results["TITLE"]["message_id"] == "METADATA_MISSING"

    await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(1))
    await write(operator, item["id"])
    ready = (
        await viewer.client.get(f"{ITEMS}/{item['id']}/checklist", params={"platform": "adobe_stock"})
    ).json()

    assert ready["passed"] is True, ready
    results = {entry["code"]: entry for entry in ready["items"]}
    assert results["DURATION"]["result"] == "PASS"
    assert results["RESOLUTION"]["params"] == {"width": 1920, "height": 1080, "orientation": "landscape"}
    assert "CATEGORY" in ready["attestations_required"]
    assert all(isinstance(entry["message"], str) and entry["message"] for entry in ready["items"])


async def test_the_checklist_needs_a_known_platform(operator: Member, item: dict[str, Any]) -> None:
    response = await operator.client.get(f"{ITEMS}/{item['id']}/checklist", params={"platform": "pond5"})

    assert error_of(response) == (400, "VALIDATION_FAILED")


async def test_the_checklist_warns_when_its_rules_were_checked_long_ago(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    operator: Member,
    item: dict[str, Any],
) -> None:
    # DESIGN section 6: past 180 days the UI warns "periksa ulang aturan" where the checklist is read.
    path = f"{ITEMS}/{item['id']}/checklist"
    fresh = (await operator.client.get(path, params={"platform": "adobe_stock"})).json()
    harness.clock.advance(timedelta(days=200))
    later = await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")
    old = (await later.client.get(path, params={"platform": "adobe_stock"})).json()

    assert (fresh["verified_at"], fresh["rules_stale"]) == ("2026-12-19", False)
    assert (old["verified_at"], old["rules_stale"]) == ("2026-12-19", True)


# ---------------------------------------------------------------------- permissions
async def test_a_viewer_reads_versions_and_writes_none(
    operator: Member, viewer: Member, item: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    await write(operator, item["id"])
    draft = await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 2)

    assert (await viewer.client.get(versions_of(item["id"]))).status_code == 200
    written = await viewer.client.post(versions_of(item["id"]), json=metadata_body())
    assert error_of(written) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.metadata.create",
        "stock.edit",
    )
    adopted = await viewer.client.post(f"{versions_of(item['id'])}/{draft}/adopt")
    assert error_of(adopted) == (403, "PERMISSION_DENIED")


async def test_another_units_operator_sees_no_metadata(outsider: Member, item: dict[str, Any]) -> None:
    assert error_of(await outsider.client.get(versions_of(item["id"]))) == (404, "NOT_FOUND")
    assert error_of(await outsider.client.post(versions_of(item["id"]), json=metadata_body())) == (
        404,
        "NOT_FOUND",
    )
    checklist = await outsider.client.get(
        f"{ITEMS}/{item['id']}/checklist", params={"platform": "adobe_stock"}
    )
    assert error_of(checklist) == (404, "NOT_FOUND")


async def test_roles_without_stock_read_get_no_checklist_and_others_adopt_nothing(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    operator: Member,
    outsider: Member,
    item: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "STOCK_VIDEO")
    draft = await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 1)

    checklist = await finance.client.get(
        f"{ITEMS}/{item['id']}/checklist", params={"platform": "adobe_stock"}
    )
    adopted = await outsider.client.post(f"{versions_of(item['id'])}/{draft}/adopt")

    assert error_of(checklist) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "stock.item.checklist",
        "stock.read",
    )
    assert error_of(adopted) == (404, "NOT_FOUND")
    detail = (await operator.client.get(f"{ITEMS}/{item['id']}")).json()
    assert detail["current_metadata_version_id"] is None
