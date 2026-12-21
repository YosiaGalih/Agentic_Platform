"""``/api/v1/client-refunds`` (docs/phase-4/DESIGN.md sections 5.13 and 6; IMPLEMENTATION_PLAN.md Task 13):
Finance asks for a refund of a cancelled project, at most the cash received less the refunds still alive; the
Owner approves it with a step-up before the money leaves; Finance records the transfer with its bank
reference, or cancels an approved refund that was not transferred. PPh 23 withheld is never refunded as
cash."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import jakarta_today

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_project,
    client_events,
    create_client,
    ready_unit,
    seed_invoice,
    seed_payment,
    stale,
)
from tests.support.creative import Member, member, released_together

REFUNDS = "/api/v1/client-refunds"
PAYMENTS = "/api/v1/client-payments"
INVOICES = "/api/v1/client-invoices"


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
async def paid_project(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    *,
    amount: str = "5000000",
    cash: str = "4900000",
    withholding: str = "100000",
) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    """A project whose DP invoice of ``amount`` got ``cash`` plus ``withholding`` verified (by Finance):
    (project, invoice, payment). Still ``OPEN``."""
    quote, project = await accepted_project(harness, sales, owner, client)
    invoice = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amount, issued_by=finance.user.id)
    payment = await seed_payment(
        admin_db,
        invoice,
        cash=cash,
        withholding=withholding,
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    return project, invoice, payment


async def cancel(owner: Member, project: dict[str, Any]) -> None:
    response = await owner.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/cancel",
        json={"reason": "Klien membatalkan kampanye"},
        headers={"Idempotency-Key": f"cancel-{uuid.uuid4()}"},
    )
    assert response.status_code == 200, response.text


async def cancelled_project(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    **figures: str,
) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    project, invoice, payment = await paid_project(
        harness, sales, owner, finance, client, admin_db, **figures
    )
    await cancel(owner, project)
    return project, invoice, payment


async def ask(
    who: Member | httpx.AsyncClient,
    project: dict[str, Any],
    amount: str,
    *,
    key: str | None = None,
    reason: str = "DP dikembalikan sesuai keputusan Owner",
) -> httpx.Response:
    http = who.client if isinstance(who, Member) else who
    return await http.post(
        REFUNDS,
        json={"client_project_id": project["id"], "amount": amount, "reason": reason},
        headers={"Idempotency-Key": key or f"refund-{uuid.uuid4()}"},
    )


async def asked(who: Member, project: dict[str, Any], amount: str) -> Any:
    response = await ask(who, project, amount)
    assert response.status_code == 201, response.text
    return response.json()


async def act(http: httpx.AsyncClient, refund: dict[str, Any], action: str, **body: Any) -> httpx.Response:
    return await http.post(f"{REFUNDS}/{refund['id']}/{action}", json=body)


async def acted(http: httpx.AsyncClient, refund: dict[str, Any], action: str, **body: Any) -> Any:
    response = await act(http, refund, action, **body)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------- request
async def test_finance_asks_for_at_most_the_cash_received(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)

    too_much = await ask(finance, project, "4900001")  # the 100,000 withheld is not cash
    assert error_of(too_much) == (409, "REFUND_EXCEEDS_PAID")
    assert too_much.json()["details"] == {"refundable": ["4900000"]}
    key = f"refund-{uuid.uuid4()}"
    response = await ask(finance, project, "4900000", key=key)
    assert response.status_code == 201, response.text
    refund = response.json()
    assert (refund["status"], refund["amount"], refund["currency_code"]) == ("REQUESTED", "4900000", "IDR")
    assert refund["project"] == {"id": project["id"], "code": project["code"]}
    assert refund["client"]["id"] == client["id"]
    assert refund["requested_by"]["id"] == str(finance.user.id)
    assert refund["reason"] == "DP dikembalikan sesuai keputusan Owner"
    assert (refund["decided_by"], refund["paid_on"], refund["bank_reference"]) == (None, None, None)

    replay = await ask(finance, project, "4900000", key=key)
    assert (replay.status_code, replay.json()["id"]) == (201, refund["id"])
    assert error_of(await ask(finance, project, "1000", key=key)) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert error_of(await ask(finance, project, "1")) == (409, "REFUND_EXCEEDS_PAID")  # all of it is asked
    assert field_errors(await ask(finance, project, "0")) == [("amount", "not_positive")]
    assert field_errors(await ask(finance, project, "100", reason=" ")) == [("reason", "too_short")]

    events = await client_events(admin_db, "client_refund", refund["id"], "client.refund.requested")
    assert [(actor, meta) for _, actor, meta in events] == [
        (finance.user.id, {"amount": "4900000", "project_code": project["code"]})
    ]
    transitions = await admin_db.fetch(
        "SELECT from_status, to_status FROM app.client_refund_transitions WHERE refund_id = $1",
        uuid.UUID(refund["id"]),
    )
    assert [(row["from_status"], row["to_status"]) for row in transitions] == [(None, "REQUESTED")]


async def test_only_a_cancelled_project_is_refunded_and_only_finance_or_the_owner_asks(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await paid_project(harness, sales, owner, finance, client, admin_db)

    assert error_of(await ask(finance, project, "1000")) == (409, "PROJECT_NOT_CANCELLED")
    assert error_of(await ask(sales, project, "1000")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.refund.request",
        "clients.refunds.request",
    )
    assert error_of(await ask(outsider, project, "1000")) == (404, "NOT_FOUND")
    await cancel(owner, project)
    assert (await ask(owner, project, "1000")).status_code == 201


# ---------------------------------------------------------------------- approval and transfer
async def test_the_owner_approves_before_the_transfer_and_finance_records_it(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)
    refund = await asked(finance, project, "4900000")
    today = jakarta_today(harness.clock)

    assert error_of(
        await act(finance.client, refund, "complete", paid_on=str(today), bank_reference="TRF-9")
    ) == (
        409,
        "REFUND_NOT_APPROVED",  # no transfer before the Owner's approval
    )
    assert error_of(await act(finance.client, refund, "approve")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "client.refund.approve",
        "clients.refunds.approve",
    )
    assert error_of(await act(await stale(harness, owner), refund, "approve")) == (401, "STEP_UP_REQUIRED")
    approved = await acted(owner.client, refund, "approve")
    assert (approved["status"], approved["decided_by"]["id"]) == ("APPROVED", str(owner.user.id))
    assert error_of(await act(owner.client, refund, "approve")) == (409, "REFUND_NOT_REQUESTED")

    missing = await act(finance.client, refund, "complete", paid_on=str(today))
    assert error_of(missing) == (400, "VALIDATION_FAILED")
    assert field_errors(
        await act(
            finance.client, refund, "complete", paid_on=str(today + timedelta(days=1)), bank_reference="T"
        )
    ) == [("paid_on", "in_future")]
    assert field_errors(
        await act(
            finance.client, refund, "complete", paid_on=str(today - timedelta(days=1)), bank_reference="T"
        )
    ) == [("paid_on", "before_approval")]
    assert field_errors(
        await act(finance.client, refund, "complete", paid_on=str(today), bank_reference=" ")
    ) == [("bank_reference", "too_short")]
    assert error_of(
        await act(sales.client, refund, "complete", paid_on=str(today), bank_reference="TRF-9")
    ) == (403, "PERMISSION_DENIED")
    done = await acted(finance.client, refund, "complete", paid_on=str(today), bank_reference="TRF-REFUND-9")
    assert (done["status"], done["paid_on"], done["bank_reference"], done["completed_by"]["id"]) == (
        "COMPLETED",
        str(today),
        "TRF-REFUND-9",
        str(finance.user.id),
    )
    assert error_of(await act(finance.client, refund, "cancel", reason="Batal")) == (
        409,
        "REFUND_NOT_APPROVED",
    )

    events = await client_events(
        admin_db, "client_refund", refund["id"], "client.refund.approved", "client.refund.completed"
    )
    assert [(action, actor, meta) for action, actor, meta in events] == [
        (
            "client.refund.approved",
            owner.user.id,
            {"amount": "4900000", "step_up": True, "own_request": False},
        ),
        ("client.refund.completed", finance.user.id, {"amount": "4900000", "paid_on": str(today)}),
    ]
    transitions = await admin_db.fetch(
        "SELECT from_status, to_status, actor_id FROM app.client_refund_transitions WHERE refund_id = $1 "
        "ORDER BY created_at",
        uuid.UUID(refund["id"]),
    )
    assert [(row["from_status"], row["to_status"], row["actor_id"]) for row in transitions] == [
        (None, "REQUESTED", finance.user.id),
        ("REQUESTED", "APPROVED", owner.user.id),
        ("APPROVED", "COMPLETED", finance.user.id),
    ]


async def test_a_rejected_or_cancelled_refund_no_longer_counts(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)
    first = await asked(finance, project, "4900000")

    assert error_of(await act(finance.client, first, "reject", reason="Tidak")) == (403, "PERMISSION_DENIED")
    assert error_of(await act(await stale(harness, owner), first, "reject", reason="Tidak")) == (
        401,
        "STEP_UP_REQUIRED",
    )
    assert field_errors(await act(owner.client, first, "reject", reason=" ")) == [("reason", "too_short")]
    rejected = await acted(owner.client, first, "reject", reason="DP hangus sesuai syarat")
    assert (rejected["status"], rejected["reject_reason"]) == ("REJECTED", "DP hangus sesuai syarat")

    second = await asked(finance, project, "4900000")  # the rejected one frees the amount
    assert error_of(await act(finance.client, second, "cancel", reason="Belum")) == (
        409,
        "REFUND_NOT_APPROVED",
    )
    await acted(owner.client, second, "approve")
    assert error_of(await act(sales.client, second, "cancel", reason="Batal")) == (403, "PERMISSION_DENIED")
    cancelled = await acted(finance.client, second, "cancel", reason="Klien memilih kredit proyek baru")
    assert (cancelled["status"], cancelled["cancel_reason"]) == (
        "CANCELLED",
        "Klien memilih kredit proyek baru",
    )

    third = await asked(finance, project, "4900000")  # and so does a cancelled one
    assert third["status"] == "REQUESTED"
    events = await client_events(
        admin_db, "client_refund", second["id"], "client.refund.cancelled"
    ) + await client_events(admin_db, "client_refund", first["id"], "client.refund.rejected")
    assert [(action, meta) for action, _, meta in events] == [
        ("client.refund.cancelled", {"amount": "4900000"}),
        ("client.refund.rejected", {"amount": "4900000", "step_up": True, "own_request": False}),
    ]
    assert "DP hangus" not in str(events)


async def test_the_owner_approving_a_refund_they_asked_for_is_recorded(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)
    refund = await asked(owner, project, "1000000")
    await acted(owner.client, refund, "approve")
    events = await client_events(admin_db, "client_refund", refund["id"], "client.refund.approved")
    assert [(actor, meta["own_request"]) for _, actor, meta in events] == [(owner.user.id, True)]


async def test_two_requests_at_once_never_refund_more_than_was_paid(
    harness: Harness,
    test_database: TestDatabase,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)

    # Both requests wait to read the project's refunds, then go on together: only the project lock keeps the
    # second from judging the amount before the first is committed.
    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "LOCK TABLE app.client_refunds IN ACCESS EXCLUSIVE MODE",
        [],
        [ask(finance, project, "3000000"), ask(owner, project, "3000000")],
    )

    assert sorted(response.status_code for response in responses) == [201, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert (refused.json()["code"], refused.json()["details"]) == (
        "REFUND_EXCEEDS_PAID",
        {"refundable": ["1900000"]},
    )


async def test_a_reversal_after_cancellation_keeps_the_refunds_within_the_cash(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, invoice, payment = await cancelled_project(
        harness, sales, owner, finance, client, admin_db, cash="1000000", withholding="0"
    )
    closed = (await finance.client.get(f"{INVOICES}/{invoice}")).json()
    assert (closed["state"], closed["payment_status"]) == ("CLOSED", "PARTIALLY_PAID")
    refund = await asked(finance, project, "1000000")

    reverse = {"reason": "Dana ditarik bank"}
    assert error_of(await owner.client.post(f"{PAYMENTS}/{payment}/reverse", json=reverse)) == (
        409,
        "REFUND_EXCEEDS_PAID",  # the refund asked for would be more than the cash left
    )
    await acted(owner.client, refund, "reject", reason="Dana kembali ke klien lewat bank")
    reversed_ = await owner.client.post(f"{PAYMENTS}/{payment}/reverse", json=reverse)
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["status"] == "REVERSED"
    assert error_of(await ask(finance, project, "1")) == (409, "REFUND_EXCEEDS_PAID")


async def test_who_reads_refunds(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    project, _, _ = await cancelled_project(harness, sales, owner, finance, client, admin_db)
    first = await asked(finance, project, "1000000")
    second = await asked(finance, project, "2000000")
    await acted(owner.client, second, "approve")

    for reader in (sales, finance, owner):
        listed = (await reader.client.get(REFUNDS, params={"client_project_id": project["id"]})).json()
        assert [item["id"] for item in listed["items"]] == [second["id"], first["id"]]  # newest first
        assert (await reader.client.get(f"{REFUNDS}/{first['id']}")).json()["status"] == "REQUESTED"
    approved = (await finance.client.get(REFUNDS, params={"status": "APPROVED"})).json()["items"]
    assert [item["id"] for item in approved] == [second["id"]]
    page = (await finance.client.get(REFUNDS, params={"limit": 1})).json()
    rest = (await finance.client.get(REFUNDS, params={"limit": 1, "cursor": page["next_cursor"]})).json()
    assert [item["id"] for item in page["items"] + rest["items"]] == [second["id"], first["id"]]

    for path in (REFUNDS, f"{REFUNDS}/{first['id']}"):
        assert error_of(await creative.client.get(path)) == (403, "PERMISSION_DENIED"), path
    assert (await outsider.client.get(REFUNDS)).json()["items"] == []
    assert error_of(await outsider.client.get(f"{REFUNDS}/{first['id']}")) == (404, "NOT_FOUND")
    assert error_of(await act(outsider.client, first, "approve")) == (404, "NOT_FOUND")
