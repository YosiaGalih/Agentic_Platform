"""``/api/v1/clients`` (docs/phase-4/DESIGN.md sections 5.1, 9 and 13; IMPLEMENTATION_PLAN.md Task 3): who
reads and edits a client, what the audit and the logs keep of its contacts, and how its text is checked."""

from __future__ import annotations

import logging
import uuid

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import CLIENTS, audit_text, client_body, client_events, create_client
from tests.support.creative import Member, member

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
ZERO_WIDTH_SPACE = "\u200b"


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
async def auditor(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A Sales/CS person of another unit."""
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "STOCK_VIDEO")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


DETAILS = {
    "contact_name": "Rina",
    "phone": "+62 812-3456-7890",
    "email": "rina@kopinusantara.test",
    "billing_address": "Jl. Melati 1\nBandung",
    "npwp": "012345678901000",
    "note": "Suka warna hangat.",
}


# ---------------------------------------------------------------------- create and read
async def test_sales_creates_a_client_and_reads_it_back(sales: Member, admin_db: asyncpg.Connection) -> None:
    client = await create_client(sales.client, sales.unit, display_name="  PT Kopi Nusantara ")

    assert {key: client[key] for key in ("display_name", "status", "version", "archived_at")} == {
        "display_name": "PT Kopi Nusantara",
        "status": "ACTIVE",
        "version": 1,
        "archived_at": None,
    }
    assert client["details"] == DETAILS  # the NPWP keeps its digits only
    assert client["business_unit_id"] == str(sales.unit)
    assert client["created_by"] == {"id": str(sales.user.id), "display_name": sales.user.display_name}
    assert (await sales.client.get(f"{CLIENTS}/{client['id']}")).json() == client
    # The resource id only: never the name or a contact.
    assert await client_events(admin_db, "client", client["id"], "client.created") == [
        ("client.created", sales.user.id, {})
    ]


async def test_empty_optional_fields_are_stored_as_null(sales: Member) -> None:
    client = await create_client(
        sales.client,
        sales.unit,
        contact_name=" ",
        phone=None,
        email="",
        billing_address=None,
        npwp=None,
        note="",
    )
    assert client["details"] == dict.fromkeys(DETAILS)


async def test_finance_reads_a_client_but_does_not_change_it(
    sales: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    client = await create_client(sales.client, sales.unit)

    read = await finance.client.get(f"{CLIENTS}/{client['id']}")
    assert read.status_code == 200
    assert read.json()["details"] == DETAILS

    edit = await finance.client.patch(f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "note": "x"})
    assert error_of(edit) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "client.update",
        "clients.edit",
    )
    archive = await finance.client.post(f"{CLIENTS}/{client['id']}/archive", json={"expected_version": 1})
    assert error_of(archive) == (403, "PERMISSION_DENIED")
    create = await finance.client.post(CLIENTS, json=client_body(finance.unit))
    assert error_of(create) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "client.create",
        "clients.edit",
    )


async def test_administrators_and_auditors_see_names_only(
    admin: Member, auditor: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    client = await create_client(sales.client, sales.unit)

    for person in (admin, auditor):
        listed = await person.client.get(CLIENTS, params={"business_unit_id": str(sales.unit)})
        assert listed.status_code == 200, listed.text
        [summary] = listed.json()["items"]
        assert (summary["id"], summary["display_name"], summary["details"]) == (
            client["id"],
            "PT Kopi Nusantara",
            None,
        )
        assert "Rina" not in listed.text
        assert "rina@" not in listed.text

        read = await person.client.get(f"{CLIENTS}/{client['id']}")
        assert error_of(read) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, person.user.id) == (
            "permission_denied",
            "client.get",
            "clients.read",
        )
        create = await person.client.post(CLIENTS, json=client_body(person.unit))
        assert error_of(create) == (403, "PERMISSION_DENIED")


async def test_another_units_client_is_not_found(sales: Member, outsider: Member) -> None:
    client = await create_client(sales.client, sales.unit)

    assert error_of(await outsider.client.get(f"{CLIENTS}/{client['id']}")) == (404, "NOT_FOUND")
    edit = await outsider.client.patch(f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "note": "x"})
    assert error_of(edit) == (404, "NOT_FOUND")
    archive = await outsider.client.post(f"{CLIENTS}/{client['id']}/archive", json={"expected_version": 1})
    assert error_of(archive) == (404, "NOT_FOUND")
    assert error_of(await sales.client.get(f"{CLIENTS}/{uuid.uuid4()}")) == (404, "NOT_FOUND")
    assert (await outsider.client.get(CLIENTS)).json()["items"] == []
    scoped = await outsider.client.get(CLIENTS, params={"business_unit_id": str(sales.unit)})
    assert error_of(scoped) == (403, "SCOPE_DENIED")


async def test_clients_live_only_in_the_client_services_unit(
    outsider: Member, owner: Member, business_units: dict[str, uuid.UUID]
) -> None:
    refused = await outsider.client.post(CLIENTS, json=client_body(outsider.unit))
    assert error_of(refused) == (409, "NOT_A_CLIENT_UNIT")
    retail = await owner.client.post(CLIENTS, json=client_body(business_units["KOPI_RETAIL"]))
    assert error_of(retail) == (409, "NOT_A_CLIENT_UNIT")
    assert (await owner.client.post(CLIENTS, json=client_body(owner.unit))).status_code == 201


# ---------------------------------------------------------------------- update, archive and the audit
async def test_an_update_audits_column_names_and_never_the_contacts(
    sales: Member, admin_db: asyncpg.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await create_client(sales.client, sales.unit)
    response = await sales.client.patch(
        f"{CLIENTS}/{client['id']}",
        json={"expected_version": 1, "phone": "+62 811-9999-0001", "email": "rina@kopinusantara.test"},
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert (updated["details"]["phone"], updated["version"]) == ("+62 811-9999-0001", 2)
    # The e-mail was sent unchanged: only the phone changed.
    assert await client_events(admin_db, "client", client["id"], "client.updated") == [
        ("client.updated", sales.user.id, {"changed": ["phone"], "version": 2})
    ]
    audited = await audit_text(admin_db)
    for secret in ("812-3456", "811-9999", "rina@", "Melati", "012345678901000", "Suka warna"):
        assert secret not in audited
        assert secret not in caplog.text

    unchanged = await sales.client.patch(
        f"{CLIENTS}/{client['id']}", json={"expected_version": 2, "phone": "+62 811-9999-0001"}
    )
    assert unchanged.json()["version"] == 2
    cleared = await sales.client.patch(
        f"{CLIENTS}/{client['id']}", json={"expected_version": 2, "email": None}
    )
    assert (cleared.json()["details"]["email"], cleared.json()["version"]) == (None, 3)


async def test_a_stale_version_is_a_conflict(sales: Member) -> None:
    client = await create_client(sales.client, sales.unit)
    await sales.client.patch(f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "note": "Baru"})
    stale_edit = await sales.client.patch(
        f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "note": "X"}
    )
    assert error_of(stale_edit) == (409, "VERSION_CONFLICT")
    stale_archive = await sales.client.post(f"{CLIENTS}/{client['id']}/archive", json={"expected_version": 1})
    assert error_of(stale_archive) == (409, "VERSION_CONFLICT")


async def test_an_update_refuses_nulls_for_the_name_and_unknown_fields(sales: Member) -> None:
    client = await create_client(sales.client, sales.unit)
    nulled = await sales.client.patch(
        f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "display_name": None}
    )
    assert field_errors(nulled) == [("display_name", "null_not_allowed")]
    unknown = await sales.client.patch(
        f"{CLIENTS}/{client['id']}", json={"expected_version": 1, "status": "X"}
    )
    assert error_of(unknown) == (400, "VALIDATION_FAILED")
    empty = await sales.client.patch(f"{CLIENTS}/{client['id']}", json={"expected_version": 1})
    assert field_errors(empty) == [("body", "no_changes")]


async def test_sales_archives_a_client_once(sales: Member, admin_db: asyncpg.Connection) -> None:
    client = await create_client(sales.client, sales.unit)
    other = await create_client(sales.client, sales.unit, display_name="CV Lain")

    response = await sales.client.post(f"{CLIENTS}/{client['id']}/archive", json={"expected_version": 1})
    assert response.status_code == 200, response.text
    archived = response.json()
    assert (archived["status"], archived["version"]) == ("ARCHIVED", 2)
    assert archived["archived_at"] is not None
    again = await sales.client.post(f"{CLIENTS}/{client['id']}/archive", json={"expected_version": 2})
    assert again.json() == archived
    assert await client_events(admin_db, "client", client["id"], "client.archived") == [
        ("client.archived", sales.user.id, {"version": 2})
    ]
    active = await sales.client.get(CLIENTS, params={"status": "ACTIVE"})
    assert [item["id"] for item in active.json()["items"]] == [other["id"]]


# ---------------------------------------------------------------------- text
async def test_client_text_is_checked_and_every_bad_field_named(sales: Member) -> None:
    response = await sales.client.post(
        CLIENTS,
        json=client_body(
            sales.unit,
            display_name=f"PT Kopi{BIDI}",
            contact_name=f"Ri{ZERO_WIDTH_SPACE}na",
            phone="0812;DROP",
            email="bukan-email",
            npwp="12.34",
        ),
    )
    assert field_errors(response) == [
        ("display_name", "bidi_control_characters"),
        ("contact_name", "invisible_characters"),
        ("phone", "invalid_phone"),
        ("email", "invalid_email"),
        ("npwp", "invalid_npwp"),
    ]
    too_long = await sales.client.post(CLIENTS, json=client_body(sales.unit, display_name="A" * 121))
    assert field_errors(too_long) == [("display_name", "too_long")]


# ---------------------------------------------------------------------- list
async def test_the_list_pages_newest_first(sales: Member) -> None:
    created = [await create_client(sales.client, sales.unit, display_name=f"Klien {n}") for n in range(3)]
    first = (await sales.client.get(CLIENTS, params={"limit": 2})).json()
    assert [item["id"] for item in first["items"]] == [created[2]["id"], created[1]["id"]]
    assert first["items"][0]["details"] is not None
    second = (await sales.client.get(CLIENTS, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert ([item["id"] for item in second["items"]], second["next_cursor"]) == ([created[0]["id"]], None)
