"""``/api/v1/client-quotes`` (docs/phase-4/DESIGN.md sections 5.3-5.5, 6 and 11; IMPLEMENTATION_PLAN.md
Task 5): versioned quotes priced by the backend, approved by the Owner with a step-up and a payload hash,
sent and answered by people, and the client project an accepted base quote makes."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import jakarta_today

from tests.conftest import Harness, SeedUser, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENTS,
    PROFILES,
    QUOTES,
    RATE_CARDS,
    acceptance,
    activate_setting,
    approve_quote,
    client_events,
    create_client,
    create_profile,
    create_quote,
    create_rate_card,
    post_quote,
    quote_action,
    quote_content,
    ready_unit,
    send_quote,
    stale,
    submit_quote,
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


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    """A client of the unit, with an active rate card and document profile to quote from."""
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


def today(harness: Harness) -> Any:
    return jakarta_today(harness.clock)


async def sent_quote(sales: Member, owner: Member, client: dict[str, Any], **content: Any) -> dict[str, Any]:
    quote = await submit_quote(
        sales.client, await create_quote(sales.client, client_id=client["id"], **content)
    )
    return await send_quote(sales.client, await approve_quote(owner.client, quote))


async def accepted_project(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A base quote accepted: (the quote, its client project with three videos)."""
    quote = await sent_quote(sales, owner, client)
    response = await quote_action(sales.client, quote, "accept", **acceptance(quote, str(today(harness))))
    assert response.status_code == 200, response.text
    accepted = response.json()
    return accepted, accepted["project"]


async def project_videos(admin_db: asyncpg.Connection, project_id: str) -> list[tuple[str, str, int]]:
    rows = await admin_db.fetch(
        "SELECT code, title, base_revision_allowance FROM app.client_project_videos "
        "WHERE client_project_id = $1 ORDER BY sequence",
        uuid.UUID(project_id),
    )
    return [(row["code"], row["title"], row["base_revision_allowance"]) for row in rows]


async def insert_proof(
    admin_db: asyncpg.Connection, unit: uuid.UUID, user_id: uuid.UUID, *, purpose: str = "ACCEPTANCE_PROOF"
) -> uuid.UUID:
    """An uploaded proof as the upload route leaves it: still being scanned."""
    file_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.client_document_files (id, business_unit_id, purpose, storage_key, mime_type, "
        "sha256, size_bytes, scan_status, uploaded_by, created_at, updated_at) "
        "VALUES ($1, $2, $3, $4, 'image/png', $5, 1000, 'SCANNING', $6, now(), now())",
        file_id,
        unit,
        purpose,
        f"client-documents/{file_id}.png",
        "a" * 64,
        user_id,
    )
    return file_id


# ---------------------------------------------------------------------- drafts
async def test_sales_drafts_a_quote_the_backend_prices(
    harness: Harness, sales: Member, client: dict[str, Any]
) -> None:
    quote = await create_quote(sales.client, client_id=client["id"], key="quote-key-0001")

    assert {
        key: quote[key] for key in ("number", "kind", "status", "display_status", "version", "project")
    } == {
        "number": None,
        "kind": "BASE",
        "status": "DRAFT",
        "display_status": "DRAFT",
        "version": 1,
        "project": None,
    }
    assert quote["client"] == {"id": client["id"], "display_name": client["display_name"]}
    version = quote["current_version"]
    assert {
        key: version[key]
        for key in (
            "version_no",
            "state",
            "subtotal",
            "discount_percent",
            "discount_amount",
            "total",
            "dp_percent",
            "dp_amount",
            "final_amount",
            "tax_mode",
            "tax_amount",
            "currency_code",
            "video_count",
            "payload_hash",
            "submitted_at",
            "has_pdf",
        )
    } == {
        "version_no": 1,
        "state": "CURRENT",
        "subtotal": "3250000",
        "discount_percent": 10,
        "discount_amount": "325000",
        "total": "2925000",
        "dp_percent": 50,  # the rate card's default
        "dp_amount": "1462500",
        "final_amount": "1462500",
        "tax_mode": "NONE",
        "tax_amount": "0",
        "currency_code": "IDR",
        "video_count": 3,
        "payload_hash": None,
        "submitted_at": None,
        "has_pdf": False,
    }
    assert version["valid_until"] == str(today(harness) + timedelta(days=14))
    assert [
        (line["position"], line["item_code"], line["unit_price"], line["quantity"], line["line_total"])
        for line in version["lines"]
    ] == [(1, "VIDEO_30S", "1500000", 2, "3000000"), (2, "FORMAT_9X16", "250000", 1, "250000")]
    assert [line["revision_allowance"] for line in version["lines"]] == [2, 1]
    assert (await sales.client.get(f"{QUOTES}/{quote['id']}")).json() == quote

    replay = await post_quote(sales.client, client_id=client["id"], key="quote-key-0001")
    assert (replay.status_code, replay.json()["id"]) == (201, quote["id"])
    reused = await post_quote(sales.client, client_id=client["id"], key="quote-key-0001", discount_percent=5)
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")


async def test_a_draft_is_replaced_in_place(sales: Member, client: dict[str, Any]) -> None:
    quote = await create_quote(sales.client, client_id=client["id"])
    path = f"{QUOTES}/{quote['id']}/versions"

    response = await sales.client.post(
        path,
        json={
            **quote_content(lines=[{"item_code": "VIDEO_30S", "quantity": 1, "revision_allowance": 4}]),
            "discount_percent": 0,
            "dp_percent": 30,
            "expected_version": 1,
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert (saved["version"], saved["current_version"]["version_no"]) == (2, 1)
    assert (saved["current_version"]["total"], saved["current_version"]["dp_amount"]) == ("1500000", "450000")
    assert [
        (line["item_code"], line["revision_allowance"]) for line in saved["current_version"]["lines"]
    ] == [("VIDEO_30S", 4)]
    stale_save = await sales.client.post(path, json={**quote_content(), "expected_version": 1})
    assert error_of(stale_save) == (409, "VERSION_CONFLICT")


async def test_quote_content_is_checked(
    sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    async def refused(**content: Any) -> Any:
        return await post_quote(sales.client, client_id=client["id"], **content)

    assert field_errors(await refused(lines=[{"item_code": "NO_SUCH_ITEM", "quantity": 1}])) == [
        ("lines[0].item_code", "unknown")
    ]
    assert field_errors(await refused(lines=[{"item_code": "VIDEO_30S", "quantity": 101}])) == [
        ("lines[0].quantity", "out_of_range")
    ]
    assert field_errors(
        await refused(lines=[{"item_code": "VIDEO_30S", "quantity": 1, "revision_allowance": 11}])
    ) == [("lines[0].revision_allowance", "out_of_range")]
    assert field_errors(await refused(title=f"Video {BIDI}promo")) == [("title", "bidi_control_characters")]
    assert field_errors(await refused(scope="baris\n" * 81)) == [("scope", "too_many_lines")]
    assert field_errors(await refused(dp_percent=33)) == [("dp_percent", "bad_percent")]
    assert field_errors(await refused(lines=[{"item_code": "VIDEO_30S", "quantity": 21}])) == [
        ("lines", "too_many_videos")
    ]
    assert field_errors(
        await refused(
            lines=[{"item_code": "VIDEO_30S", "quantity": 1}, {"item_code": "EXTRA_REVISION", "quantity": 1}]
        )
    ) == [("lines[1].item_code", "needs_project")]
    assert field_errors(await refused(valid_until="2000-01-01")) == [("valid_until", "in_the_past")]
    assert error_of(await refused(discount_percent=21)) == (409, "DISCOUNT_ABOVE_POLICY")

    archived = await create_client(sales.client, sales.unit, display_name="PT Lama")
    archive = await sales.client.post(f"{CLIENTS}/{archived['id']}/archive", json={"expected_version": 1})
    assert archive.status_code == 200, archive.text
    assert error_of(await post_quote(sales.client, client_id=archived["id"])) == (409, "CLIENT_ARCHIVED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_quotes") == 0


# ---------------------------------------------------------------------- submission and approval
async def test_submitting_numbers_the_quote_and_binds_its_content(
    harness: Harness, sales: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))

    assert (quote["status"], quote["number"]) == ("PENDING_APPROVAL", f"PNW/{today(harness).year}/0001")
    version = quote["current_version"]
    assert len(version["payload_hash"]) == 64
    assert version["submitted_by"]["id"] == str(sales.user.id)
    assert version["bank"] == {
        "bank_name": "Bank Contoh",
        "bank_account_number": "1234567890",
        "bank_account_holder": "KOPI BUKA TUTUP",
    }
    assert await client_events(admin_db, "client_quote", quote["id"], "client.quote.submitted") == [
        (
            "client.quote.submitted",
            sales.user.id,
            {
                "number": quote["number"],
                "version_no": 1,
                "payload_hash": version["payload_hash"],
                "total": "2925000",
            },
        )
    ]
    again = await quote_action(sales.client, quote, "submit", expected_version=quote["version"])
    assert error_of(again) == (409, "INVALID_QUOTE_TRANSITION")


async def test_a_quote_needs_an_active_document_profile(owner: Member, sales: Member) -> None:
    await ready_unit(owner, profile=False)
    client = await create_client(sales.client, sales.unit)
    quote = await create_quote(sales.client, client_id=client["id"])

    refused = await quote_action(sales.client, quote, "submit", expected_version=quote["version"])
    assert error_of(refused) == (409, "DOCUMENT_PROFILE_MISSING")


async def test_the_owner_approves_with_a_step_up_and_the_pdf_is_kept(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    payload = quote["current_version"]["payload_hash"]

    no_step_up = await quote_action(await stale(harness, owner), quote, "approve", payload_hash=payload)
    assert error_of(no_step_up) == (401, "STEP_UP_REQUIRED")
    assert (await sales.client.get(f"{QUOTES}/{quote['id']}")).json()["status"] == "PENDING_APPROVAL"

    approved = await approve_quote(owner.client, quote)
    assert approved["status"] == "APPROVED"
    version = approved["current_version"]
    assert (version["approved_by"]["id"], version["has_pdf"]) == (str(owner.user.id), True)
    row = await admin_db.fetchrow(
        "SELECT f.purpose, f.sha256, f.size_bytes, f.scan_status, f.storage_key, c.content "
        "FROM app.client_quote_versions v JOIN app.client_document_files f ON f.id = v.pdf_file_id "
        "JOIN app.client_document_contents c ON c.file_id = f.id WHERE v.id = $1",
        uuid.UUID(version["id"]),
    )
    assert row is not None
    assert (row["purpose"], row["scan_status"], row["storage_key"]) == ("QUOTE_PDF", "CLEAN", None)
    assert (row["sha256"], row["size_bytes"]) == (
        hashlib.sha256(row["content"]).hexdigest(),
        len(row["content"]),
    )

    pdf = await sales.client.get(f"{QUOTES}/{quote['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.content == row["content"]
    assert pdf.content.startswith(b"%PDF-")
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == (
        f'attachment; filename="{quote["number"].replace("/", "-")}-v1.pdf"'
    )
    assert (pdf.headers["x-content-type-options"], pdf.headers["cache-control"]) == ("nosniff", "no-store")

    assert await client_events(admin_db, "client_quote", quote["id"], "client.quote.approved") == [
        (
            "client.quote.approved",
            owner.user.id,
            {
                "number": quote["number"],
                "version_no": 1,
                "payload_hash": payload,
                "pdf_sha256": row["sha256"],
                "step_up": True,
                "own_request": False,
            },
        )
    ]


async def test_a_draft_quote_has_no_pdf(sales: Member, client: dict[str, Any]) -> None:
    quote = await create_quote(sales.client, client_id=client["id"])
    assert error_of(await sales.client.get(f"{QUOTES}/{quote['id']}/pdf")) == (404, "NOT_FOUND")


async def test_a_new_bank_account_sends_the_quote_back_before_the_step_up(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    await activate_setting(
        owner.client,
        PROFILES,
        await create_profile(owner.client, owner.unit, bank_account_number="9876543210"),
    )
    payload = quote["current_version"]["payload_hash"]

    # Its own code, before any MFA prompt: reloading cannot help, only a new version or a rejection.
    for approver in (await stale(harness, owner), owner.client):
        refused = await quote_action(approver, quote, "approve", payload_hash=payload)
        assert error_of(refused) == (409, "DOCUMENT_PROFILE_CHANGED")
    assert (await owner.client.get(f"{QUOTES}/{quote['id']}")).json()["status"] == "PENDING_APPROVAL"

    # The salesperson makes a new version while the approval waits; it is submitted with the new account.
    response = await sales.client.post(
        f"{QUOTES}/{quote['id']}/versions", json={**quote_content(), "expected_version": quote["version"]}
    )
    assert response.status_code == 200, response.text
    redone = await submit_quote(sales.client, response.json())
    assert (redone["number"], redone["current_version"]["version_no"]) == (quote["number"], 2)
    assert redone["current_version"]["bank"]["bank_account_number"] == "9876543210"
    assert (await approve_quote(owner.client, redone))["status"] == "APPROVED"


async def test_a_wrong_hash_is_refused(sales: Member, owner: Member, client: dict[str, Any]) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    refused = await quote_action(owner.client, quote, "approve", payload_hash="0" * 64)
    assert error_of(refused) == (409, "QUOTE_CHANGED")


async def test_the_owner_may_approve_their_own_quote(
    owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await submit_quote(owner.client, await create_quote(owner.client, client_id=client["id"]))
    await approve_quote(owner.client, quote)
    events = await client_events(admin_db, "client_quote", quote["id"], "client.quote.approved")
    assert [event[2]["own_request"] for event in events] == [True]


async def test_only_the_owner_approves(
    sales: Member,
    finance: Member,
    admin: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    payload = quote["current_version"]["payload_hash"]

    for who in (sales, finance):
        assert error_of(await quote_action(who.client, quote, "approve", payload_hash=payload)) == (
            403,
            "PERMISSION_DENIED",
        )
        assert await last_denial(admin_db, who.user.id) == (
            "permission_denied",
            "client.quote.approve",
            "clients.quotes.approve",
        )
    # The Administrator reads client names only: a quote is not even visible.
    assert error_of(await quote_action(admin.client, quote, "approve", payload_hash=payload)) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await quote_action(sales.client, quote, "reject", reason="Harga")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert (await owner.client.get(f"{QUOTES}/{quote['id']}")).json()["status"] == "PENDING_APPROVAL"


async def test_a_rejected_quote_takes_a_new_version_with_the_same_number(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    no_step_up = await quote_action(
        await stale(harness, owner), quote, "reject", reason="Diskon terlalu besar"
    )
    assert error_of(no_step_up) == (401, "STEP_UP_REQUIRED")
    rejected = await quote_action(owner.client, quote, "reject", reason="Diskon terlalu besar")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "REJECTED"
    note = await admin_db.fetchval(
        "SELECT note FROM app.client_quote_transitions WHERE quote_id = $1 AND to_status = 'REJECTED'",
        uuid.UUID(quote["id"]),
    )
    assert note == "Diskon terlalu besar"

    response = await sales.client.post(
        f"{QUOTES}/{quote['id']}/versions",
        json={**quote_content(discount_percent=5), "expected_version": rejected.json()["version"]},
    )
    assert response.status_code == 200, response.text
    redone = response.json()
    assert (redone["status"], redone["number"], redone["current_version"]["version_no"]) == (
        "DRAFT",
        quote["number"],
        2,
    )
    assert [(v["version_no"], v["state"]) for v in redone["versions"]] == [(2, "CURRENT"), (1, "SUPERSEDED")]
    assert (await submit_quote(sales.client, redone))["number"] == quote["number"]


async def test_a_withdrawn_quote_is_final(sales: Member, client: dict[str, Any]) -> None:
    quote = await create_quote(sales.client, client_id=client["id"])
    withdrawn = await quote_action(sales.client, quote, "withdraw", expected_version=quote["version"])
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "WITHDRAWN"

    version = withdrawn.json()["version"]
    assert error_of(
        await sales.client.post(
            f"{QUOTES}/{quote['id']}/versions", json={**quote_content(), "expected_version": version}
        )
    ) == (409, "INVALID_QUOTE_TRANSITION")
    assert error_of(await quote_action(sales.client, quote, "submit", expected_version=version)) == (
        409,
        "INVALID_QUOTE_TRANSITION",
    )


# ---------------------------------------------------------------------- rate card changes (Review Focus 3)
async def test_a_draft_on_a_retired_rate_card_is_not_submitted(
    sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await create_quote(sales.client, client_id=client["id"])
    await activate_setting(
        owner.client,
        RATE_CARDS,
        await create_rate_card(owner.client, owner.unit, max_discount_percent=10, default_dp_percent=30),
    )

    refused = await quote_action(sales.client, quote, "submit", expected_version=quote["version"])
    assert error_of(refused) == (409, "RATE_CARD_INACTIVE")

    # Saving the draft again prices it from the active card.
    response = await sales.client.post(
        f"{QUOTES}/{quote['id']}/versions", json={**quote_content(), "expected_version": quote["version"]}
    )
    assert response.status_code == 200, response.text
    assert (await submit_quote(sales.client, response.json()))["status"] == "PENDING_APPROVAL"


async def test_a_sent_quote_on_an_old_rate_card_is_still_accepted(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await sent_quote(sales, owner, client)
    await activate_setting(owner.client, RATE_CARDS, await create_rate_card(owner.client, owner.unit))

    response = await quote_action(sales.client, quote, "accept", **acceptance(quote, str(today(harness))))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ACCEPTED"


async def test_only_the_current_sent_version_is_accepted(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await sent_quote(sales, owner, client)
    response = await sales.client.post(
        f"{QUOTES}/{quote['id']}/versions", json={**quote_content(), "expected_version": quote["version"]}
    )
    assert response.status_code == 200, response.text

    old = await quote_action(
        sales.client, quote, "accept", **acceptance(quote, str(today(harness)), version_no=1)
    )
    assert error_of(old) == (409, "INVALID_QUOTE_TRANSITION")


async def test_a_submitted_version_does_not_change_in_sql(
    sales: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    version_id = uuid.UUID(quote["current_version"]["id"])

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await admin_db.execute(
            "UPDATE app.client_quote_versions SET discount_percent = 0 WHERE id = $1", version_id
        )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await admin_db.execute("DELETE FROM app.client_quote_lines WHERE version_id = $1", version_id)


# ---------------------------------------------------------------------- sending and the client's answer
async def test_accepting_a_base_quote_makes_the_project_and_its_videos(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await sent_quote(sales, owner, client)
    assert quote["status"] == "SENT"
    body = acceptance(quote, str(today(harness)))

    response = await quote_action(sales.client, quote, "accept", key="accept-key-0001", **body)
    assert response.status_code == 200, response.text
    accepted = response.json()
    code = quote["number"].replace("/", "-")
    assert accepted["status"] == "ACCEPTED"
    assert accepted["project"]["code"] == code
    project = await admin_db.fetchrow(
        "SELECT code, title, delivery_due::text AS due, contract_total, lifecycle, client_id "
        "FROM app.client_projects WHERE base_quote_id = $1",
        uuid.UUID(quote["id"]),
    )
    assert project is not None
    assert dict(project) == {
        "code": code,
        "title": "Video promosi kedai",
        "due": "2099-01-31",
        "contract_total": 2925000,
        "lifecycle": "OPEN",
        "client_id": uuid.UUID(client["id"]),
    }
    assert await project_videos(admin_db, accepted["project"]["id"]) == [
        (f"{code}-V01", "Video promosi 30 detik #1", 2),
        (f"{code}-V02", "Video promosi 30 detik #2", 2),
        (f"{code}-V03", "Versi format 9:16 #1", 1),
    ]

    replay = await quote_action(sales.client, quote, "accept", key="accept-key-0001", **body)
    assert (replay.status_code, replay.json()["project"]) == (200, accepted["project"])
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_projects") == 1
    reused = await quote_action(
        sales.client, quote, "accept", key="accept-key-0001", **{**body, "note": "Lain"}
    )
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")

    assert [
        event[0]
        for event in await client_events(
            admin_db, "client_quote", quote["id"], "client.quote.sent", "client.quote.accepted"
        )
    ] == ["client.quote.sent", "client.quote.accepted"]
    assert await client_events(
        admin_db, "client_project", accepted["project"]["id"], "client.project.created"
    ) == [
        (
            "client.project.created",
            sales.user.id,
            {"code": code, "base_quote_id": quote["id"], "videos": 3, "contract_total": "2925000"},
        )
    ]


async def test_an_expired_quote_is_neither_sent_nor_accepted(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    valid_until = str(today(harness))
    approved = await approve_quote(
        owner.client,
        await submit_quote(
            sales.client, await create_quote(sales.client, client_id=client["id"], valid_until=valid_until)
        ),
    )
    sent = await send_quote(
        sales.client,
        await approve_quote(
            owner.client,
            await submit_quote(
                sales.client,
                await create_quote(sales.client, client_id=client["id"], valid_until=valid_until),
            ),
        ),
    )

    harness.clock.advance(timedelta(days=1))
    await login(harness, sales.client, sales.user)

    assert error_of(
        await quote_action(
            sales.client, approved, "mark-sent", expected_version=approved["version"], channel="EMAIL"
        )
    ) == (409, "QUOTE_EXPIRED")
    assert error_of(
        await quote_action(sales.client, sent, "accept", **acceptance(sent, str(today(harness))))
    ) == (409, "QUOTE_EXPIRED")
    shown = (await sales.client.get(f"{QUOTES}/{sent['id']}")).json()
    assert (shown["status"], shown["display_status"]) == ("SENT", "EXPIRED")
    # An expired quote takes a new version with a new validity.
    response = await sales.client.post(
        f"{QUOTES}/{sent['id']}/versions", json={**quote_content(), "expected_version": sent["version"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["display_status"] == "DRAFT"


async def test_an_expired_quote_is_not_approved_but_may_be_rejected(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await submit_quote(
        sales.client,
        await create_quote(sales.client, client_id=client["id"], valid_until=str(today(harness))),
    )
    harness.clock.advance(timedelta(days=1))
    await login(harness, owner.client, owner.user)
    payload = quote["current_version"]["payload_hash"]

    # Refused before any MFA prompt: an approved PDF would print a validity date already past.
    for approver in (await stale(harness, owner), owner.client):
        refused = await quote_action(approver, quote, "approve", payload_hash=payload)
        assert error_of(refused) == (409, "QUOTE_EXPIRED")
    shown = (await owner.client.get(f"{QUOTES}/{quote['id']}")).json()
    assert (shown["status"], shown["display_status"], shown["current_version"]["has_pdf"]) == (
        "PENDING_APPROVAL",
        "EXPIRED",
        False,
    )
    rejected = await quote_action(owner.client, quote, "reject", reason="Lewat masa berlaku")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "REJECTED"


async def test_an_acceptance_proof_may_still_be_scanned(
    harness: Harness,
    sales: Member,
    owner: Member,
    outsider: Member,
    client: dict[str, Any],
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    quote = await sent_quote(sales, owner, client)
    on = str(today(harness))

    elsewhere = await insert_proof(admin_db, business_units["STOCK_VIDEO"], outsider.user.id)
    payment = await insert_proof(admin_db, sales.unit, sales.user.id, purpose="PAYMENT_PROOF")
    for proof in (elsewhere, payment, uuid.uuid4()):
        refused = await quote_action(
            sales.client, quote, "accept", **acceptance(quote, on, proof_file_id=str(proof))
        )
        assert error_of(refused) == (404, "NOT_FOUND")

    scanning = await insert_proof(admin_db, sales.unit, sales.user.id)
    response = await quote_action(
        sales.client, quote, "accept", **acceptance(quote, on, proof_file_id=str(scanning))
    )
    assert response.status_code == 200, response.text
    linked = await admin_db.fetchval(
        "SELECT proof_file_id FROM app.client_quote_transitions "
        "WHERE quote_id = $1 AND to_status = 'ACCEPTED'",
        uuid.UUID(quote["id"]),
    )
    assert linked == scanning


async def test_a_declined_quote_takes_a_new_version(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await sent_quote(sales, owner, client)
    response = await quote_action(
        sales.client,
        quote,
        "decline",
        version_no=1,
        declined_on=str(today(harness)),
        channel="EMAIL",
        note="Anggaran belum ada.",
    )
    assert response.status_code == 200, response.text
    declined = response.json()
    assert declined["status"] == "DECLINED"
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_projects") == 0

    redone = await sales.client.post(
        f"{QUOTES}/{quote['id']}/versions", json={**quote_content(), "expected_version": declined["version"]}
    )
    assert redone.status_code == 200, redone.text
    assert redone.json()["current_version"]["version_no"] == 2


async def test_the_answer_date_is_not_in_the_future(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote = await sent_quote(sales, owner, client)
    tomorrow = str(today(harness) + timedelta(days=1))
    assert field_errors(await quote_action(sales.client, quote, "accept", **acceptance(quote, tomorrow))) == [
        ("accepted_on", "in_the_future")
    ]


# ---------------------------------------------------------------------- additional quotes
async def test_an_additional_quote_adds_videos_and_revisions(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    first_video = await admin_db.fetchval(
        "SELECT id FROM app.client_project_videos WHERE client_project_id = $1 AND sequence = 1",
        uuid.UUID(project["id"]),
    )
    lines = [
        {"item_code": "EXTRA_REVISION", "quantity": 2, "target_video_id": str(first_video)},
        {"item_code": "VIDEO_30S", "quantity": 1},
    ]

    assert field_errors(
        await post_quote(
            sales.client, project_id=project["id"], lines=[{"item_code": "EXTRA_REVISION", "quantity": 1}]
        )
    ) == [("lines[0].target_video_id", "required")]
    assert field_errors(
        await post_quote(sales.client, project_id=project["id"], lines=lines, dp_percent=50)
    ) == [("dp_percent", "not_allowed")]

    extra = await create_quote(sales.client, project_id=project["id"], lines=lines)
    assert (extra["kind"], extra["project"]) == ("ADDITIONAL", project)
    version = extra["current_version"]
    assert (version["dp_percent"], version["dp_amount"], version["final_amount"]) == (
        0,
        "0",
        version["total"],
    )
    assert version["video_count"] == 1
    assert version["lines"][0]["target_video"] == {"id": str(first_video), "code": f"{project['code']}-V01"}

    quote = await send_quote(
        sales.client, await approve_quote(owner.client, await submit_quote(sales.client, extra))
    )
    assert quote["number"] != project["code"].replace("-", "/")  # its own number
    response = await quote_action(sales.client, quote, "accept", **acceptance(quote, str(today(harness))))
    assert response.status_code == 200, response.text
    assert response.json()["project"] == project
    videos = await project_videos(admin_db, project["id"])
    assert videos[-1] == (f"{project['code']}-V04", "Video promosi 30 detik #3", 2)
    assert len(videos) == 4
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_projects") == 1


async def test_a_revision_targets_a_video_of_the_same_project(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, first = await accepted_project(harness, sales, owner, client)
    other_client = await create_client(sales.client, sales.unit, display_name="PT Lain")
    _, second = await accepted_project(harness, sales, owner, other_client)
    foreign_video = await admin_db.fetchval(
        "SELECT id FROM app.client_project_videos WHERE client_project_id = $1 AND sequence = 1",
        uuid.UUID(second["id"]),
    )

    refused = await post_quote(
        sales.client,
        project_id=first["id"],
        lines=[{"item_code": "EXTRA_REVISION", "quantity": 1, "target_video_id": str(foreign_video)}],
    )
    assert error_of(refused) == (404, "NOT_FOUND")


async def test_an_additional_quote_needs_an_open_project(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Klien mundur', cancel_step_up_at = now() WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )
    refused = await post_quote(
        sales.client, project_id=project["id"], lines=[{"item_code": "VIDEO_30S", "quantity": 1}]
    )
    assert error_of(refused) == (409, "PROJECT_NOT_OPEN")


# ---------------------------------------------------------------------- reading
async def test_who_reads_quotes(
    sales: Member,
    finance: Member,
    admin: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    first = await create_quote(sales.client, client_id=client["id"], title="Pertama")
    second = await create_quote(sales.client, client_id=client["id"], title="Kedua")
    other = await create_client(sales.client, sales.unit, display_name="PT Lain")
    await create_quote(sales.client, client_id=other["id"])

    listed = await finance.client.get(QUOTES, params={"client_id": client["id"]})
    assert listed.status_code == 200, listed.text
    assert [(item["id"], item["title"], item["total"]) for item in listed.json()["items"]] == [
        (second["id"], "Kedua", "2925000"),
        (first["id"], "Pertama", "2925000"),
    ]
    assert (await finance.client.get(f"{QUOTES}/{first['id']}")).status_code == 200
    refused = await post_quote(finance.client, client_id=client["id"])
    assert error_of(refused) == (403, "PERMISSION_DENIED")

    assert error_of(await admin.client.get(QUOTES)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, admin.user.id) == (
        "permission_denied",
        "client.quote.list",
        "clients.read",
    )
    assert error_of(await outsider.client.get(f"{QUOTES}/{first['id']}")) == (404, "NOT_FOUND")
    assert error_of(await post_quote(outsider.client, client_id=client["id"])) == (404, "NOT_FOUND")


def _command_body(action: str, quote: dict[str, Any], on: str) -> dict[str, Any]:
    """A valid body for each quote command, so that only authorization can refuse it."""
    if action == "versions":
        return {**quote_content(), "expected_version": quote["version"]}
    if action == "mark-sent":
        return {"expected_version": quote["version"], "channel": "EMAIL"}
    if action == "accept":
        return acceptance(quote, on)
    if action == "decline":
        return {"version_no": 1, "declined_on": on, "channel": "EMAIL", "note": "Tidak jadi."}
    return {"expected_version": quote["version"]}


@pytest.mark.parametrize(
    ("action", "attempted"),
    [
        ("versions", "client.quote.save"),
        ("submit", "client.quote.submit"),
        ("withdraw", "client.quote.withdraw"),
        ("mark-sent", "client.quote.mark_sent"),
        ("accept", "client.quote.accept"),
        ("decline", "client.quote.decline"),
    ],
)
async def test_only_quote_editors_of_the_unit_run_quote_commands(
    harness: Harness,
    action: str,
    attempted: str,
    sales: Member,
    finance: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote = await create_quote(sales.client, client_id=client["id"])
    body = _command_body(action, quote, str(today(harness)))

    # Finance reads quotes but does not change them: 403, audited.
    assert error_of(await quote_action(finance.client, quote, action, **dict(body))) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        attempted,
        "clients.quotes.edit",
    )
    # Another unit's member does not learn that the quote exists.
    assert error_of(await quote_action(outsider.client, quote, action, **dict(body))) == (404, "NOT_FOUND")

    shown = (await sales.client.get(f"{QUOTES}/{quote['id']}")).json()
    assert (shown["status"], shown["version"]) == ("DRAFT", quote["version"])


async def test_who_downloads_a_quote_pdf(
    sales: Member,
    owner: Member,
    finance: Member,
    admin: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    drafted = await create_quote(sales.client, client_id=client["id"])
    quote = await approve_quote(owner.client, await submit_quote(sales.client, drafted))
    path = f"{QUOTES}/{quote['id']}/pdf"
    assert (await finance.client.get(path)).status_code == 200
    assert error_of(await admin.client.get(path)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, admin.user.id) == (
        "permission_denied",
        "client.quote.pdf",
        "clients.read",
    )
    assert error_of(await outsider.client.get(path)) == (404, "NOT_FOUND")


async def test_the_quote_number_follows_the_jakarta_year(
    harness: Harness, sales: Member, client: dict[str, Any]
) -> None:
    """Review Focus 2: 23.30 WIB on 31 December is still 2026; 00.30 WIB on 1 January (17.30 UTC on the 31st)
    starts the 2027 series."""

    async def submit_at(moment: datetime) -> str:
        harness.clock.reset()
        harness.clock.advance(moment - harness.clock.now())
        await login(harness, sales.client, sales.user)
        quote = await create_quote(sales.client, client_id=client["id"])
        return str((await submit_quote(sales.client, quote))["number"])

    late_evening = await submit_at(datetime(2026, 12, 31, 16, 30, tzinfo=UTC))
    after_midnight = await submit_at(datetime(2026, 12, 31, 17, 30, tzinfo=UTC))
    assert late_evening.startswith("PNW/2026/")
    assert after_midnight == "PNW/2027/0001"
