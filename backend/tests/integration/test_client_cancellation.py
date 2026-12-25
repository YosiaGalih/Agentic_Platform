"""``POST /api/v1/client-projects/{id}/cancel`` (docs/phase-4/DESIGN.md section 5.13; IMPLEMENTATION_PLAN.md
Task 13): the Owner cancels a client project with a step-up and a reason. In one transaction its unpaid
invoices are voided, the partly paid ones closed (out of the receivables), the paid ones kept, the active
delivery links of its videos revoked, and the project becomes ``CANCELLED`` for good."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_additional,
    accepted_project,
    client_events,
    create_client,
    quote_amounts,
    ready_unit,
    seed_invoice,
    seed_payment,
    stale,
    video_ids,
)
from tests.support.creative import PROJECTS, Member, insert_asset, member, released_together
from tests.support.delivery import approved_project, create_link, new_link, redeem
from tests.support.media import Factory

INVOICES = "/api/v1/client-invoices"
PAYMENTS = "/api/v1/client-payments"
REASON = "Klien membatalkan kampanye"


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
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


# ---------------------------------------------------------------------- helpers
async def cancel(
    who: Member | httpx.AsyncClient,
    project: dict[str, Any],
    *,
    key: str | None = None,
    reason: str = REASON,
) -> httpx.Response:
    http = who.client if isinstance(who, Member) else who
    return await http.post(
        f"{CLIENT_PROJECTS}/{project['id']}/cancel",
        json={"reason": reason},
        headers={"Idempotency-Key": key or f"cancel-{uuid.uuid4()}"},
    )


async def issue(http: httpx.AsyncClient, quote: dict[str, Any], kind: str) -> dict[str, Any]:
    response = await http.post(
        INVOICES,
        json={"quote_id": quote["id"], "kind": kind},
        headers={"Idempotency-Key": f"invoice-{uuid.uuid4()}"},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def record(who: Member, invoice_id: str | uuid.UUID, cash: str) -> httpx.Response:
    return await who.client.post(
        PAYMENTS,
        json={
            "invoice_id": str(invoice_id),
            "cash_amount": cash,
            "received_on": "2026-12-01",
            "method": "BANK_TRANSFER",
        },
        headers={"Idempotency-Key": f"payment-{uuid.uuid4()}"},
    )


async def invoice_of(http: httpx.AsyncClient, invoice_id: str | uuid.UUID) -> Any:
    return (await http.get(f"{INVOICES}/{invoice_id}")).json()


async def project_of(http: httpx.AsyncClient, project: dict[str, Any]) -> Any:
    return (await http.get(f"{CLIENT_PROJECTS}/{project['id']}")).json()


async def pay_dp(
    admin_db: asyncpg.Connection, quote: dict[str, Any], finance: Member, sales: Member
) -> uuid.UUID:
    """Issue the quote's DP invoice and pay it in full (verified): the invoice id."""
    amount = (await quote_amounts(admin_db, quote["id"]))["dp"]
    invoice = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amount, issued_by=finance.user.id)
    await seed_payment(admin_db, invoice, cash=amount, recorded_by=sales.user.id, verified_by=finance.user.id)
    return invoice


async def link_studio(
    creative: Member, project: dict[str, Any], video_id: uuid.UUID, studio_id: str | uuid.UUID
) -> None:
    response = await creative.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/videos/{video_id}/link-studio-project",
        json={"creative_project_id": str(studio_id)},
    )
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------- who cancels
async def test_only_the_owner_cancels_with_a_recent_step_up(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)

    assert error_of(await cancel(sales, project)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.project.cancel",
        "clients.projects.cancel",
    )
    assert error_of(await cancel(finance, project)) == (403, "PERMISSION_DENIED")
    assert error_of(await cancel(outsider, project)) == (404, "NOT_FOUND")
    assert error_of(await cancel(await stale(harness, owner), project)) == (401, "STEP_UP_REQUIRED")
    assert field_errors(await cancel(owner, project, reason="  ")) == [("reason", "too_short")]
    assert error_of(
        await owner.client.post(f"{CLIENT_PROJECTS}/{project['id']}/cancel", json={"reason": REASON})
    ) == (400, "VALIDATION_FAILED")  # no Idempotency-Key
    assert (await project_of(owner.client, project))["lifecycle"] == "OPEN"

    key = f"cancel-{uuid.uuid4()}"
    response = await cancel(owner, project, key=key)
    assert response.status_code == 200, response.text
    cancelled = response.json()
    assert cancelled["lifecycle"] == "CANCELLED"
    row = await admin_db.fetchrow(
        "SELECT cancelled_by, cancel_reason, cancel_step_up_at FROM app.client_projects WHERE id = $1",
        uuid.UUID(project["id"]),
    )
    assert row is not None
    assert (row["cancelled_by"], row["cancel_reason"]) == (owner.user.id, REASON)
    assert row["cancel_step_up_at"] is not None

    replay = await cancel(owner, project, key=key)  # a retry after a lost response
    assert (replay.status_code, replay.json()["version"]) == (200, cancelled["version"])
    assert error_of(await cancel(owner, project, key=key, reason="Alasan lain")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert error_of(await cancel(owner, project)) == (409, "PROJECT_NOT_OPEN")  # cancelled once
    events = await client_events(admin_db, "client_project", project["id"], "client.project.cancelled")
    assert [(actor, meta["step_up"]) for _, actor, meta in events] == [(owner.user.id, True)]
    assert REASON not in str(events)


async def test_a_payment_waiting_for_verification_holds_the_cancellation(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")
    pending = await record(sales, invoice["id"], "500000")
    assert pending.status_code == 201, pending.text

    assert error_of(await cancel(owner, project)) == (409, "PAYMENT_PENDING")
    assert (await project_of(owner.client, project))["lifecycle"] == "OPEN"

    rejected = await finance.client.post(
        f"{PAYMENTS}/{pending.json()['id']}/reject", json={"reason": "Mutasi tidak ditemukan"}
    )
    assert rejected.status_code == 200, rejected.text
    assert (await cancel(owner, project)).status_code == 200
    voided = await invoice_of(finance.client, invoice["id"])
    assert (voided["state"], voided["void_reason"]) == ("VOID", "proyek dibatalkan")  # nothing verified


async def test_cancelling_voids_unpaid_invoices_closes_partly_paid_ones_and_keeps_paid_ones(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    dp_invoice = await issue(finance.client, quote, "DP")  # numbered like the others, not seeded
    dp = uuid.UUID(dp_invoice["id"])
    await seed_payment(
        admin_db, dp, cash=dp_invoice["amount"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    final = await issue(finance.client, quote, "FINAL")
    video = (await video_ids(admin_db, project["id"]))[0]
    additional = await accepted_additional(
        harness,
        sales,
        owner,
        project,
        [{"item_code": "EXTRA_REVISION", "quantity": 1, "target_video_id": str(video)}],
    )
    extra = await issue(finance.client, additional, "ADDITIONAL")
    await seed_payment(
        admin_db,
        uuid.UUID(extra["id"]),
        cash="100000",
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    before = await project_of(owner.client, project)
    assert Decimal(before["money"]["outstanding"]) > 0

    assert (await cancel(owner, project)).status_code == 200

    kept = await invoice_of(finance.client, dp)
    assert (kept["state"], kept["payment_status"]) == ("ISSUED", "PAID")
    voided = await invoice_of(finance.client, final["id"])
    assert (voided["state"], voided["void_reason"], voided["voided_by"]["id"]) == (
        "VOID",
        "proyek dibatalkan",
        str(owner.user.id),
    )
    closed = await invoice_of(finance.client, extra["id"])
    assert (closed["state"], closed["payment_status"], closed["paid_amount"], closed["outstanding"]) == (
        "CLOSED",
        "PARTIALLY_PAID",
        "100000",
        "0",  # no longer owed: the rest is not billed
    )
    after = await project_of(owner.client, project)
    assert (after["lifecycle"], after["money"]["outstanding"]) == ("CANCELLED", "0")

    assert [
        meta
        for _, _, meta in await client_events(
            admin_db, "client_invoice", final["id"], "client.invoice.voided"
        )
    ] == [{"number": final["number"], "kind": "FINAL", "step_up": True, "cancellation": True}]
    assert [
        meta
        for _, _, meta in await client_events(
            admin_db, "client_invoice", extra["id"], "client.invoice.closed"
        )
    ] == [{"number": extra["number"], "kind": "ADDITIONAL", "paid_amount": "100000"}]
    events = await client_events(admin_db, "client_project", project["id"], "client.project.cancelled")
    assert [meta for _, _, meta in events] == [
        {
            "code": project["code"],
            "voided_invoices": [final["number"]],
            "closed_invoices": [extra["number"]],
            "revoked_links": 0,
            "step_up": True,
        }
    ]

    response = await owner.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/overrides",
        json={"kind": "DELIVER_BEFORE_PAYMENT", "video_id": str(video), "reason": "Klien lama"},
        headers={"Idempotency-Key": f"override-{uuid.uuid4()}"},
    )
    assert error_of(response) == (409, "PROJECT_NOT_OPEN")
    assert error_of(await record(sales, dp, "1000")) == (409, "OVERPAYMENT")  # paid in full already
    # Money that does arrive on a closed invoice is still recorded (e.g. a correction); it is not billed.
    assert (await record(sales, extra["id"], "1000")).status_code == 201


async def test_a_reversal_after_cancelling_closes_the_invoice_and_the_correct_entry_is_still_recorded(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    dp_invoice = await issue(finance.client, quote, "DP")
    dp = uuid.UUID(dp_invoice["id"])
    wrong = await seed_payment(
        admin_db, dp, cash=dp_invoice["amount"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    assert (await cancel(owner, project)).status_code == 200
    assert (await invoice_of(finance.client, dp))["state"] == "ISSUED"  # paid in full: kept

    # The verified entry was a mistake (the transfer bounced): reversing it must not leave a receivable
    # on a project that bills nothing more.
    reversed_ = await owner.client.post(f"{PAYMENTS}/{wrong}/reverse", json={"reason": "Dana ditarik bank"})
    assert reversed_.status_code == 200, reversed_.text
    closed = await invoice_of(finance.client, dp)
    assert (closed["state"], closed["payment_status"], closed["outstanding"]) == ("CLOSED", "UNPAID", "0")
    receivables = await finance.client.get(
        "/api/v1/client-reports/receivables", params={"business_unit_id": str(sales.unit)}
    )
    assert receivables.status_code == 200, receivables.text
    assert dp_invoice["number"] not in [row["number"] for row in receivables.json()["rows"]]
    assert [
        meta for _, _, meta in await client_events(admin_db, "client_invoice", dp, "client.invoice.closed")
    ] == [{"number": dp_invoice["number"], "kind": "DP", "paid_amount": "0", "reversal": True}]

    # The client's real transfer is then recorded and verified against the closed invoice.
    correct = await record(sales, dp, dp_invoice["amount"])
    assert correct.status_code == 201, correct.text
    verified = await finance.client.post(
        f"{PAYMENTS}/{correct.json()['id']}/verify", json={"bank_reference": "TRF-KOREKSI-1"}
    )
    assert verified.status_code == 200, verified.text
    after = await invoice_of(finance.client, dp)
    assert (after["state"], after["payment_status"], after["paid_amount"]) == (
        "CLOSED",
        "PAID",
        dp_invoice["amount"],
    )


async def test_cancelling_revokes_the_delivery_links_of_its_videos(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    studio, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    quote, project = await accepted_project(harness, sales, owner, client, dp_percent=100)
    await pay_dp(admin_db, quote, finance, sales)
    video = (await video_ids(admin_db, project["id"]))[0]
    await link_studio(creative, project, video, studio["id"])
    link, secret = await new_link(owner.client, studio["id"])
    used_up, _ = await new_link(owner.client, studio["id"], max_downloads=1)
    await admin_db.execute(
        "UPDATE app.delivery_links SET download_count = 1 WHERE id = $1", uuid.UUID(used_up["id"])
    )

    assert (await cancel(owner, project)).status_code == 200

    rows = await admin_db.fetch(
        "SELECT id, revoked_by, revoke_reason FROM app.delivery_links"
        " WHERE project_id = $1 ORDER BY created_at",
        uuid.UUID(studio["id"]),
    )
    assert [(str(row["id"]), row["revoked_by"], row["revoke_reason"]) for row in rows] == [
        (link["id"], owner.user.id, "PROJECT_CANCELLED"),
        (used_up["id"], None, None),  # no longer active: left as it was
    ]
    assert error_of(await redeem(harness.client(), link["id"], secret)) == (404, "DELIVERY_UNAVAILABLE")
    revoked = await admin_db.fetch(
        "SELECT safe_metadata FROM app.audit_logs"
        " WHERE action = 'delivery.link.revoked' AND resource_id = $1",
        link["id"],
    )
    assert [row["safe_metadata"] for row in revoked] == [
        {"reason": "PROJECT_CANCELLED", "project_id": studio["id"], "client_project_id": project["id"]}
    ]
    listed = (await owner.client.get(f"{PROJECTS}/{studio['id']}/deliveries")).json()["items"]
    assert {(item["id"], item["state"], item["revoke_reason"]) for item in listed} >= {
        (link["id"], "REVOKED", "PROJECT_CANCELLED")
    }
    assert error_of(await create_link(owner.client, studio["id"])) == (409, "PROJECT_NOT_OPEN")
    events = await client_events(admin_db, "client_project", project["id"], "client.project.cancelled")
    assert [meta["revoked_links"] for _, _, meta in events] == [1]


async def test_a_cancelled_project_takes_no_client_revision_round(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    await pay_dp(admin_db, quote, finance, sales)
    video = (await video_ids(admin_db, project["id"]))[0]
    started = await creative.client.post(f"{CLIENT_PROJECTS}/{project['id']}/videos/{video}/studio-project")
    assert started.status_code == 201, started.text
    studio = await admin_db.fetchval(
        "SELECT creative_project_id FROM app.client_project_videos WHERE id = $1", video
    )
    stored = await insert_asset(admin_db, owner.unit, owner.user.id)
    await admin_db.execute(
        "UPDATE app.creative_projects SET output_asset_id = $2, status = 'REVIEW' WHERE id = $1",
        studio,
        stored.id,
    )
    assert (await cancel(owner, project)).status_code == 200

    path = f"{PROJECTS}/{studio}/versions/{stored.version_id}/decisions"
    asked = await owner.client.post(path, json={"decision": "REQUEST_CHANGES", "client_requested": True})
    assert error_of(asked) == (409, "PROJECT_NOT_OPEN")  # the client cancelled: no round is theirs
    internal = await owner.client.post(path, json={"decision": "REQUEST_CHANGES", "client_requested": False})
    assert internal.status_code == 201, internal.text


async def test_a_cancellation_and_a_new_payment_never_leave_a_pending_payment_behind(
    harness: Harness,
    test_database: TestDatabase,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")

    # Both wait to read the payments, then go on together: only the invoice lock the cancellation takes keeps
    # the payment from landing on an invoice it is about to void.
    cancelled, recorded = await released_together(
        test_database.admin_url,
        admin_db,
        "LOCK TABLE app.client_payments IN ACCESS EXCLUSIVE MODE",
        [],
        [cancel(owner, project), record(sales, invoice["id"], "500000")],
    )

    outcomes = {(cancelled.status_code, recorded.status_code)}
    assert outcomes <= {(200, 409), (409, 201)}, (cancelled.text, recorded.text)
    if cancelled.status_code == 200:
        assert error_of(recorded) == (409, "INVOICE_NOT_OPEN")
    else:
        assert error_of(cancelled) == (409, "PAYMENT_PENDING")
    pending = await admin_db.fetchval(
        "SELECT count(*) FROM app.client_payments p JOIN app.client_invoices i ON i.id = p.invoice_id "
        "JOIN app.client_projects c ON c.id = i.client_project_id "
        "WHERE c.lifecycle = 'CANCELLED' AND p.status = 'PENDING_VERIFICATION'"
    )
    assert pending == 0
