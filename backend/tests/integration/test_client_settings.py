"""``/api/v1/client-rate-cards`` and ``/api/v1/client-document-profiles`` (docs/phase-4/DESIGN.md sections
5.2, 7, 9 and 13; IMPLEMENTATION_PLAN.md Task 3): versioned settings the Owner drafts and activates with a
step-up."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    PROFILES,
    RATE_CARDS,
    addon_item,
    audit_text,
    card_content,
    client_events,
    create_profile,
    create_rate_card,
    package_item,
    profile_body,
    rate_card_body,
    stale,
)
from tests.support.creative import Member, member

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "STOCK_VIDEO")


async def activate(http: Any, path: str, record: dict[str, Any]) -> Any:
    return await http.post(f"{path}/{record['id']}/activate", json={"expected_version": record["version"]})


# ---------------------------------------------------------------------- rate cards
async def test_the_owner_drafts_a_rate_card(owner: Member, admin_db: asyncpg.Connection) -> None:
    card = await create_rate_card(owner.client, owner.unit)

    assert {
        key: card[key] for key in ("status", "version_number", "max_discount_percent", "default_dp_percent")
    } == {
        "status": "DRAFT",
        "version_number": 1,
        "max_discount_percent": 20,
        "default_dp_percent": 50,
    }
    assert (card["activated_by"], card["activated_at"], card["retired_at"], card["version"]) == (
        None,
        None,
        None,
        1,
    )
    items = [{key: value for key, value in item.items() if key != "id"} for item in card["items"]]
    assert items == [
        {
            "position": 1,
            "code": "VIDEO_30S",
            "kind": "PACKAGE",
            "name": "Video promosi 30 detik",
            "description": "Satu video 16:9, musik berlisensi.",
            "unit_price": "1500000",
            "currency_code": "IDR",
            "unit": "PER_PACKAGE",
            "base_duration_s": 30,
            "revision_allowance": 2,
            "creates_video": True,
        },
        {
            "position": 2,
            "code": "EXTRA_REVISION",
            "kind": "ADDON",
            "name": "Revisi tambahan",
            "description": None,
            "unit_price": "250000",
            "currency_code": "IDR",
            "unit": "PER_REVISION",
            "base_duration_s": None,
            "revision_allowance": None,
            "creates_video": False,
        },
        {
            "position": 3,
            "code": "FORMAT_9X16",
            "kind": "ADDON",
            "name": "Versi format 9:16",
            "description": None,
            "unit_price": "250000",
            "currency_code": "IDR",
            "unit": "PER_ITEM",
            "base_duration_s": None,
            "revision_allowance": 1,  # an add-on that makes a video gets one free revision by default
            "creates_video": True,
        },
    ]
    assert (await owner.client.get(f"{RATE_CARDS}/{card['id']}")).json() == card
    assert await client_events(admin_db, "client_rate_card", card["id"], "client.rate_card.published") == [
        ("client.rate_card.published", owner.user.id, {"version_number": 1, "items": 3})
    ]
    second = await create_rate_card(owner.client, owner.unit, max_discount_percent=10, default_dp_percent=30)
    assert (second["version_number"], second["max_discount_percent"], second["default_dp_percent"]) == (
        2,
        10,
        30,
    )


async def test_activation_needs_a_step_up_and_retires_the_old_version(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    first = await create_rate_card(owner.client, owner.unit)

    refused = await activate(await stale(harness, owner), RATE_CARDS, first)
    assert error_of(refused) == (401, "STEP_UP_REQUIRED")
    assert (await owner.client.get(f"{RATE_CARDS}/{first['id']}")).json()["status"] == "DRAFT"

    response = await activate(owner.client, RATE_CARDS, first)
    assert response.status_code == 200, response.text
    active = response.json()
    assert (active["status"], active["version"], active["activated_by"]["id"]) == (
        "ACTIVE",
        2,
        str(owner.user.id),
    )
    assert active["activated_at"] is not None

    second = await create_rate_card(owner.client, owner.unit)
    assert (await activate(owner.client, RATE_CARDS, second)).json()["status"] == "ACTIVE"
    retired = (await owner.client.get(f"{RATE_CARDS}/{first['id']}")).json()
    assert (retired["status"], retired["version"]) == ("RETIRED", 3)
    assert retired["retired_at"] is not None
    listed = await owner.client.get(
        RATE_CARDS, params={"business_unit_id": str(owner.unit), "status": "ACTIVE"}
    )
    assert [card["id"] for card in listed.json()["items"]] == [second["id"]]
    assert await client_events(admin_db, "client_rate_card", second["id"], "client.rate_card.activated") == [
        (
            "client.rate_card.activated",
            owner.user.id,
            {"version_number": 2, "retired_id": first["id"], "step_up": True},
        )
    ]
    stepped = await admin_db.fetchval(
        "SELECT step_up_at IS NOT NULL FROM app.client_rate_cards WHERE id = $1", uuid.UUID(second["id"])
    )
    assert stepped is True


async def test_an_activated_rate_card_is_locked(owner: Member) -> None:
    first = await create_rate_card(owner.client, owner.unit)
    active = (await activate(owner.client, RATE_CARDS, first)).json()

    edit = await owner.client.put(
        f"{RATE_CARDS}/{first['id']}", json={**card_content(), "expected_version": active["version"]}
    )
    assert error_of(edit) == (409, "RATE_CARD_LOCKED")
    assert error_of(await activate(owner.client, RATE_CARDS, active)) == (409, "RATE_CARD_LOCKED")

    second = await create_rate_card(owner.client, owner.unit)
    await activate(owner.client, RATE_CARDS, second)
    retired = (await owner.client.get(f"{RATE_CARDS}/{first['id']}")).json()
    edit_retired = await owner.client.put(
        f"{RATE_CARDS}/{first['id']}", json={**card_content(), "expected_version": retired["version"]}
    )
    assert error_of(edit_retired) == (409, "RATE_CARD_LOCKED")


async def test_a_draft_is_replaced_whole(owner: Member) -> None:
    card = await create_rate_card(owner.client, owner.unit)
    body = {
        "expected_version": 1,
        "max_discount_percent": 0,
        "default_dp_percent": 100,
        "items": [package_item("VIDEO_60S", unit_price="2500000", base_duration_s=60)],
    }
    response = await owner.client.put(f"{RATE_CARDS}/{card['id']}", json=body)
    assert response.status_code == 200, response.text
    edited = response.json()
    assert (edited["version"], edited["max_discount_percent"], edited["default_dp_percent"]) == (2, 0, 100)
    assert [(item["code"], item["unit_price"], item["position"]) for item in edited["items"]] == [
        ("VIDEO_60S", "2500000", 1)
    ]
    stale_edit = await owner.client.put(f"{RATE_CARDS}/{card['id']}", json=body)
    assert error_of(stale_edit) == (409, "VERSION_CONFLICT")
    stale_activation = await owner.client.post(
        f"{RATE_CARDS}/{card['id']}/activate", json={"expected_version": 1}
    )
    assert error_of(stale_activation) == (409, "VERSION_CONFLICT")


async def test_who_reads_and_manages_rate_cards(
    owner: Member,
    sales: Member,
    finance: Member,
    admin: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    card = await create_rate_card(owner.client, owner.unit)

    for reader in (sales, finance):
        assert (await reader.client.get(f"{RATE_CARDS}/{card['id']}")).status_code == 200
        listed = await reader.client.get(RATE_CARDS, params={"business_unit_id": str(owner.unit)})
        assert [item["id"] for item in listed.json()["items"]] == [card["id"]]
    assert error_of(await admin.client.get(f"{RATE_CARDS}/{card['id']}")) == (403, "PERMISSION_DENIED")
    assert error_of(await outsider.client.get(f"{RATE_CARDS}/{card['id']}")) == (404, "NOT_FOUND")

    created = await sales.client.post(RATE_CARDS, json=rate_card_body(sales.unit))
    assert error_of(created) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.rate_card.create",
        "clients.rate_card.manage",
    )
    edited = await finance.client.put(
        f"{RATE_CARDS}/{card['id']}", json={**card_content(), "expected_version": 1}
    )
    assert error_of(edited) == (403, "PERMISSION_DENIED")
    activated = await activate(sales.client, RATE_CARDS, card)
    assert error_of(activated) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.rate_card.activate",
        "clients.rate_card.manage",
    )


async def test_rate_card_items_follow_the_rules_of_their_kind(owner: Member) -> None:
    response = await owner.client.post(
        RATE_CARDS,
        json=rate_card_body(
            owner.unit,
            items=[
                package_item(unit_price="0"),
                package_item("VIDEO_30S", base_duration_s=None),
                package_item("VIDEO_15S", unit="PER_ITEM", creates_video=False),
                addon_item(base_duration_s=10),
                addon_item("RUSH", unit="PER_REVISION", creates_video=True),
                addon_item("EXTRA_10S", unit="PER_10_SECONDS", revision_allowance=1),
                addon_item("BAD_NAME", name=f"Revisi{BIDI}"),
            ],
        ),
    )
    assert field_errors(response) == [
        ("items.0.unit_price", "price_out_of_range"),
        ("items.1.code", "duplicate"),
        ("items.1.base_duration_s", "required"),
        ("items.2.unit", "invalid_for_kind"),
        ("items.2.creates_video", "invalid_for_kind"),
        ("items.3.base_duration_s", "not_allowed"),
        ("items.4.unit", "invalid_for_kind"),
        ("items.5.revision_allowance", "not_allowed"),
        ("items.6.name", "bidi_control_characters"),
    ]


async def test_a_rate_card_needs_a_package_and_bounded_values(owner: Member) -> None:
    no_package = await owner.client.post(RATE_CARDS, json=rate_card_body(owner.unit, items=[addon_item()]))
    assert field_errors(no_package) == [("items", "no_package")]
    for overrides, field in (
        ({"max_discount_percent": 51}, "max_discount_percent"),
        ({"default_dp_percent": 52}, "default_dp_percent"),
        ({"items": [package_item(unit_price="1.5")]}, "items.0.unit_price"),
        ({"items": [package_item(code="video_30s")]}, "items.0.code"),
        ({"items": [package_item(revision_allowance=11)]}, "items.0.revision_allowance"),
        ({"items": [package_item(f"P{n:02d}") for n in range(51)]}, "items"),
    ):
        response = await owner.client.post(RATE_CARDS, json=rate_card_body(owner.unit, **overrides))
        assert error_of(response) == (400, "VALIDATION_FAILED"), overrides
        assert [error["field"] for error in response.json()["field_errors"]] == [field], overrides


async def test_settings_live_only_in_the_client_services_unit(
    owner: Member, business_units: dict[str, uuid.UUID]
) -> None:
    stock = business_units["STOCK_VIDEO"]
    assert error_of(await owner.client.post(RATE_CARDS, json=rate_card_body(stock))) == (
        409,
        "NOT_A_CLIENT_UNIT",
    )
    assert error_of(await owner.client.post(PROFILES, json=profile_body(stock))) == (409, "NOT_A_CLIENT_UNIT")


# ---------------------------------------------------------------------- document profiles
async def test_the_owner_activates_a_document_profile_with_a_step_up(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    first = await create_profile(owner.client, owner.unit, npwp="01.234.567.8-901.000")
    assert {
        key: first[key] for key in ("status", "version_number", "npwp", "bank_account_number", "version")
    } == {
        "status": "DRAFT",
        "version_number": 1,
        "npwp": "012345678901000",
        "bank_account_number": "1234567890",
        "version": 1,
    }
    assert error_of(await activate(await stale(harness, owner), PROFILES, first)) == (401, "STEP_UP_REQUIRED")
    active = (await activate(owner.client, PROFILES, first)).json()
    assert (active["status"], active["activated_by"]["id"]) == ("ACTIVE", str(owner.user.id))

    second = await create_profile(owner.client, owner.unit, bank_account_number="9876543210")
    assert second["version_number"] == 2
    assert (await activate(owner.client, PROFILES, second)).json()["status"] == "ACTIVE"
    listed = (await owner.client.get(PROFILES, params={"business_unit_id": str(owner.unit)})).json()["items"]
    assert [(item["id"], item["status"]) for item in listed] == [
        (second["id"], "ACTIVE"),
        (first["id"], "RETIRED"),
    ]
    assert error_of(await activate(owner.client, PROFILES, listed[0])) == (409, "RATE_CARD_LOCKED")
    assert await client_events(
        admin_db, "client_document_profile", second["id"], "client.document_profile.activated"
    ) == [
        (
            "client.document_profile.activated",
            owner.user.id,
            {"version_number": 2, "retired_id": first["id"], "step_up": True},
        )
    ]
    audited = await audit_text(admin_db)
    assert "1234567890" not in audited
    assert "9876543210" not in audited


async def test_profile_text_and_bank_account_are_checked(owner: Member) -> None:
    response = await owner.client.post(
        PROFILES,
        json=profile_body(
            owner.unit, bank_account_number="12-34", business_name=f"KBT{BIDI}", npwp="123", phone="022;1"
        ),
    )
    assert field_errors(response) == [
        ("business_name", "bidi_control_characters"),
        ("phone", "invalid_phone"),
        ("npwp", "invalid_npwp"),
        ("bank_account_number", "invalid_bank_account"),
    ]


async def test_who_reads_and_manages_document_profiles(
    owner: Member, sales: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    profile = await create_profile(owner.client, owner.unit)

    listed = await sales.client.get(PROFILES, params={"business_unit_id": str(owner.unit)})
    assert [item["id"] for item in listed.json()["items"]] == [profile["id"]]
    assert error_of(await admin.client.get(PROFILES)) == (403, "PERMISSION_DENIED")
    assert error_of(await sales.client.post(PROFILES, json=profile_body(sales.unit))) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await activate(sales.client, PROFILES, profile)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.document_profile.activate",
        "clients.rate_card.manage",
    )
