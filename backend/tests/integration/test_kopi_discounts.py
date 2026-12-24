"""Manual discounts on kopi orders (docs/phase-5/IMPLEMENTATION_PLAN.md Task 9): within the unit's policy they
apply at once; above it the Owner approves the order as it stands (step-up, bound to its payload hash)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale
from tests.support.creative import Member, member
from tests.support.kopi import (
    DISCOUNT_POLICY,
    ORDERS,
    SaleMenu,
    botol,
    confirm,
    confirmed,
    create_order,
    get_order,
    order_body,
    order_moves,
    sale_menu,
    susu,
    update_body,
)


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def kasir(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")


@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


def approval(order: dict[str, Any], decision: str = "APPROVED", **extra: Any) -> dict[str, Any]:
    return {"decision": decision, "payload_hash": order["payload_hash"], **extra}


async def decide(who: Member, order: dict[str, Any], body: dict[str, Any]) -> Any:
    return await who.client.post(f"{ORDERS}/{order['id']}/discount-approval", json=body)


async def test_a_discount_within_the_policy_applies_at_once(kasir: Member, menu: SaleMenu) -> None:
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("PERSEN", "10"))
    )
    assert (order["status"], order["needs_discount_approval"]) == ("DRAFT", False)
    assert (order["totals"]["discount"], order["totals"]["total"]) == ("15100", "135900")
    assert [(line["line_discount"], line["line_net"]) for line in order["lines"]] == [
        ("6600", "59400"),
        ("8500", "76500"),
    ]
    within = await create_order(
        kasir.client,
        order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("RUPIAH", "15100")),
    )
    assert (within["status"], within["totals"]["total"]) == ("DRAFT", "135900")
    above = await create_order(
        kasir.client,
        order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("RUPIAH", "15101")),
    )
    assert (above["status"], above["needs_discount_approval"]) == ("MENUNGGU_DISKON", True)
    too_much = await kasir.client.post(
        ORDERS,
        json=order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("RUPIAH", "151001")),
    )
    assert error_of(too_much) == (400, "DISCOUNT_TOO_LARGE")
    for bad in (("PERSEN", "0"), ("PERSEN", "101"), ("PERSEN", "12.5"), ("RUPIAH", "-5"), ("NONE", "10")):
        refused = await kasir.client.post(
            ORDERS, json=order_body(menu.unit, menu.langsung, susu(menu), discount=bad)
        )
        assert error_of(refused) == (400, "VALIDATION_FAILED"), bad
    done = await confirmed(kasir.client, order, "135900", "konfirmasi-diskon-01")
    assert done["discount"] == {"kind": "PERSEN", "value": "10"}
    assert done["totals"]["discount"] == "15100"


async def test_a_discount_above_the_policy_waits_for_the_owner_on_the_order_as_it_stands(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("PERSEN", "15"))
    )
    assert (order["status"], order["needs_discount_approval"]) == ("MENUNGGU_DISKON", True)
    assert (order["totals"]["discount"], order["totals"]["total"]) == ("22650", "128350")
    assert len(order["payload_hash"]) == 64
    assert error_of(await confirm(kasir.client, order, "128350", "konfirmasi-tunggu-01")) == (
        409,
        "DISCOUNT_ABOVE_POLICY",
    )
    assert await order_moves(admin_db, order["id"]) == []

    # Neither the cashier nor finance decides; the Owner needs a fresh MFA.
    for who in (kasir, finance):
        assert error_of(await decide(who, order, approval(order))) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, who.user.id) == (
            "permission_denied",
            "kopi.discount.decide",
            "kopi.discounts.approve",
        )
    late = await stale(harness, owner)
    assert error_of(await late.post(f"{ORDERS}/{order['id']}/discount-approval", json=approval(order))) == (
        401,
        "STEP_UP_REQUIRED",
    )

    # The cashier changes the order: the Owner's old view no longer matches it.
    changed = await kasir.client.put(
        f"{ORDERS}/{order['id']}", json=update_body(order, lines=[susu(menu, 3), botol(menu)])
    )
    assert changed.status_code == 200, changed.text
    changed_order = changed.json()
    assert changed_order["payload_hash"] != order["payload_hash"]
    assert changed_order["status"] == "MENUNGGU_DISKON"
    assert error_of(await decide(owner, changed_order, approval(order))) == (409, "ORDER_CHANGED")
    assert field_errors(
        await decide(owner, changed_order, {"decision": "APPROVED", "payload_hash": "x"})
    ) == [("payload_hash", "string_pattern_mismatch")]

    approved = await decide(owner, changed_order, approval(changed_order))
    assert approved.status_code == 200, approved.text
    decision = approved.json()["discount_decision"]
    assert (decision["decision"], decision["decided_by"], decision["own_request"]) == (
        "APPROVED",
        str(owner.user.id),
        False,
    )
    assert approved.json()["status"] == "MENUNGGU_DISKON"
    stored = await admin_db.fetchrow(
        "SELECT payload_hash, step_up_at, own_request FROM app.kopi_discount_approvals WHERE order_id = $1",
        uuid.UUID(order["id"]),
    )
    assert stored is not None
    assert (stored["payload_hash"], stored["own_request"]) == (changed_order["payload_hash"], False)
    assert stored["step_up_at"] is not None
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_order", order["id"], "kopi.discount.approved"
    )
    assert actor == owner.user.id
    assert metadata == {
        "order_id": order["id"],
        "discount_kind": "PERSEN",
        "discount_value": "15",
        "discount": "27600",
        "total": "156400",
        "step_up": True,
        "own_request": False,
    }
    assert error_of(await decide(owner, changed_order, approval(changed_order))) == (
        409,
        "DISCOUNT_ALREADY_DECIDED",
    )

    # 3 x 33000 + 85000 = 184000; 15 % is 27600.
    done = await confirmed(kasir.client, changed_order, "156400", "konfirmasi-tunggu-02")
    assert (done["status"], done["totals"]["discount"]) == ("DIKONFIRMASI", "27600")
    assert error_of(await decide(owner, done, approval(changed_order))) == (409, "INVALID_ORDER_TRANSITION")


async def test_an_approval_lapses_when_the_order_changes_and_a_rejection_needs_a_reason(
    owner: Member, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu), discount=("PERSEN", "20"))
    )
    approved = await decide(owner, order, approval(order))
    assert approved.status_code == 200, approved.text
    # A changed line is a different order: the approval no longer applies.
    moved = await kasir.client.put(
        f"{ORDERS}/{order['id']}", json=update_body(approved.json(), lines=[susu(menu, 1)])
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["discount_decision"] is None
    assert error_of(await confirm(kasir.client, moved.json(), "26400", "konfirmasi-lapse-01")) == (
        409,
        "DISCOUNT_ABOVE_POLICY",
    )

    current = moved.json()
    assert field_errors(await decide(owner, current, approval(current, "REJECTED"))) == [
        ("reason", "required")
    ]
    rejected = await decide(
        owner, current, approval(current, "REJECTED", reason="Terlalu besar untuk satu gelas")
    )
    assert rejected.status_code == 200, rejected.text
    assert (
        rejected.json()["discount_decision"]["decision"],
        rejected.json()["discount_decision"]["reason"],
    ) == (
        "REJECTED",
        "Terlalu besar untuk satu gelas",
    )
    assert error_of(await confirm(kasir.client, current, "26400", "konfirmasi-lapse-02")) == (
        409,
        "DISCOUNT_ABOVE_POLICY",
    )
    assert await client_events(admin_db, "kopi_order", order["id"], "kopi.discount.rejected") != []

    # Within the policy again: back to a plain draft that confirms without anyone.
    lower = await kasir.client.put(
        f"{ORDERS}/{order['id']}",
        json=update_body(rejected.json(), discount={"kind": "PERSEN", "value": "10"}),
    )
    assert lower.status_code == 200, lower.text
    assert (lower.json()["status"], lower.json()["needs_discount_approval"]) == ("DRAFT", False)
    assert error_of(await decide(owner, lower.json(), approval(lower.json()))) == (
        409,
        "INVALID_ORDER_TRANSITION",
    )
    done = await confirmed(kasir.client, lower.json(), "29700", "konfirmasi-lapse-03")
    assert done["totals"]["discount"] == "3300"
    transitions = [
        (row["from_status"], row["to_status"])
        for row in await admin_db.fetch(
            "SELECT from_status, to_status FROM app.kopi_order_transitions "
            "WHERE order_id = $1 ORDER BY created_at",
            uuid.UUID(order["id"]),
        )
    ]
    assert transitions == [
        (None, "MENUNGGU_DISKON"),
        ("MENUNGGU_DISKON", "DRAFT"),
        ("DRAFT", "DIKONFIRMASI"),
    ]


async def test_the_owner_may_approve_their_own_order_and_it_is_recorded_as_such(
    owner: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(
        owner.client, order_body(menu.unit, menu.langsung, botol(menu), discount=("PERSEN", "50"))
    )
    approved = await decide(owner, order, approval(order))
    assert approved.status_code == 200, approved.text
    assert approved.json()["discount_decision"]["own_request"] is True
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_order", order["id"], "kopi.discount.approved"
    )
    assert (actor, metadata["own_request"], metadata["step_up"]) == (owner.user.id, True, True)
    done = await confirmed(owner.client, order, "42500", "konfirmasi-pemilik-01")
    assert done["status"] == "DIKONFIRMASI"
    assert (await get_order(owner.client, done))["discount_decision"]["decision"] == "APPROVED"


async def test_a_saved_discount_that_comes_to_need_approval_can_be_decided_and_confirmed(
    owner: Member, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    """A discount within the policy when the draft was saved goes above it when the Owner lowers the policy
    (or a price or promo changes): confirmation asks for an approval, and the Owner gives it on that draft."""
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("PERSEN", "8"))
    )
    assert (order["status"], order["needs_discount_approval"]) == ("DRAFT", False)
    lowered = await owner.client.post(
        DISCOUNT_POLICY, json={"business_unit_id": str(menu.unit), "max_manual_percent": 5}
    )
    assert lowered.status_code == 201, lowered.text

    waiting = await get_order(kasir.client, order)
    assert (waiting["status"], waiting["needs_discount_approval"]) == ("DRAFT", True)
    assert error_of(await confirm(kasir.client, waiting, "138920", "konfirmasi-turun-01")) == (
        409,
        "DISCOUNT_ABOVE_POLICY",
    )

    approved = await decide(owner, waiting, approval(waiting))
    assert approved.status_code == 200, approved.text
    assert (approved.json()["status"], approved.json()["discount_decision"]["decision"]) == (
        "MENUNGGU_DISKON",
        "APPROVED",
    )
    moved = await admin_db.fetch(
        "SELECT from_status, to_status FROM app.kopi_order_transitions "
        "WHERE order_id = $1 ORDER BY created_at",
        uuid.UUID(order["id"]),
    )
    assert [(row["from_status"], row["to_status"]) for row in moved][-1] == ("DRAFT", "MENUNGGU_DISKON")
    done = await confirmed(kasir.client, approved.json(), "138920", "konfirmasi-turun-02")
    assert done["status"] == "DIKONFIRMASI"


async def test_a_draft_that_needs_no_approval_has_nothing_to_decide(
    owner: Member, kasir: Member, menu: SaleMenu
) -> None:
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("PERSEN", "8"))
    )
    assert (order["status"], order["needs_discount_approval"]) == ("DRAFT", False)
    assert error_of(await decide(owner, order, approval(order))) == (409, "INVALID_ORDER_TRANSITION")
