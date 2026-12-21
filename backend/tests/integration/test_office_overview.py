"""Client Services cards on the office overview (docs/phase-4/DESIGN.md section 5.14; IMPLEMENTATION_PLAN.md
Task 14): counts only, each one shown to holders of the permission that acts on it in that unit and ``null``
to everyone else; units other than Client Services carry no cards."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import jakarta_today

from tests.conftest import Harness, SeedUser
from tests.support.clients import (
    accepted_project,
    create_client,
    create_quote,
    ready_unit,
    seed_invoice,
    seed_payment,
    seed_refund,
    submit_quote,
)
from tests.support.creative import Member, member

OVERVIEW = "/api/v1/office/overview"
CARDS = (
    "quotes_pending_approval",
    "payments_pending_verification",
    "refunds_pending_approval",
    "withholding_refs_missing",
    "receivables_overdue",
    "milestones_overdue",
)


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
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


async def cards_of(who: Member) -> dict[str, Any]:
    response = await who.client.get(OVERVIEW)
    assert response.status_code == 200, response.text
    return {unit["code"]: unit["client_cards"] for unit in response.json()["business_units"]}


def only(**shown: int) -> dict[str, int | None]:
    return {card: shown.get(card) for card in CARDS}


async def test_client_cards_count_only_what_each_reader_may_act_on(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    today = jakarta_today(harness.clock)
    quote, project = await accepted_project(harness, sales, owner, client)
    issuer = {"issued_by": finance.user.id}
    await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="1000000", due_on=today - timedelta(days=1), **issuer
    )
    final = await seed_invoice(admin_db, quote["id"], kind="FINAL", amount="1000000", due_on=today, **issuer)
    settled, _ = await accepted_project(harness, sales, owner, client)
    paid_late = await seed_invoice(
        admin_db, settled["id"], kind="DP", amount="500000", due_on=today - timedelta(days=5), **issuer
    )
    paid = {"recorded_by": sales.user.id, "verified_by": finance.user.id}
    await seed_payment(admin_db, paid_late, cash="500000", **paid)
    await seed_payment(
        admin_db, final, cash="100000", status="PENDING_VERIFICATION", recorded_by=sales.user.id
    )
    await seed_payment(
        admin_db, final, cash="490000", withholding="10000", **paid
    )  # bukti potong still missing
    await seed_payment(admin_db, final, cash="98000", withholding="2000", withholding_ref="BP-0001", **paid)
    await seed_refund(
        admin_db,
        project["id"],
        amount="50000",
        status="REQUESTED",
        requested_by=finance.user.id,
        decided_by=owner.user.id,
    )
    await seed_refund(
        admin_db,
        project["id"],
        amount="50000",
        status="APPROVED",
        requested_by=finance.user.id,
        decided_by=owner.user.id,
    )
    pending = await create_quote(sales.client, client_id=client["id"])
    await submit_quote(sales.client, pending)
    await create_quote(sales.client, client_id=client["id"])  # a draft waits for nobody
    milestones = f"/api/v1/client-projects/{project['id']}/milestones"
    for title, due_on in (("Storyboard", today - timedelta(days=2)), ("Final cut", today)):
        added = await sales.client.post(milestones, json={"title": title, "due_on": due_on.isoformat()})
        assert added.status_code == 201, added.text

    everything = only(
        quotes_pending_approval=1,
        payments_pending_verification=1,
        refunds_pending_approval=1,
        withholding_refs_missing=1,
        receivables_overdue=1,
        milestones_overdue=1,
    )
    owner_cards = await cards_of(owner)
    assert owner_cards["CLIENT_SERVICES"] == everything
    assert owner_cards["STOCK_VIDEO"] is None
    assert (await cards_of(finance))["CLIENT_SERVICES"] == only(
        payments_pending_verification=1,
        withholding_refs_missing=1,
        receivables_overdue=1,
        milestones_overdue=1,
    )
    assert (await cards_of(creative)) == {"CLIENT_SERVICES": only(milestones_overdue=1)}  # no money numbers
    assert (await cards_of(sales))["CLIENT_SERVICES"] == only(milestones_overdue=1)


async def test_a_cancelled_project_leaves_the_overdue_cards(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    today = jakarta_today(harness.clock)
    quote, project = await accepted_project(harness, sales, owner, client)
    await seed_invoice(
        admin_db,
        quote["id"],
        kind="DP",
        amount="1000000",
        issued_by=finance.user.id,
        state="CLOSED",
        due_on=today - timedelta(days=3),
    )
    added = await sales.client.post(
        f"/api/v1/client-projects/{project['id']}/milestones",
        json={"title": "Storyboard", "due_on": (today - timedelta(days=1)).isoformat()},
    )
    assert added.status_code == 201, added.text
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Klien mundur', cancel_step_up_at = now() WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )

    cards = (await cards_of(owner))["CLIENT_SERVICES"]

    assert (cards["receivables_overdue"], cards["milestones_overdue"]) == (0, 0)
