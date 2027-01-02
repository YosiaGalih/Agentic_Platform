"""Calling off a goods receipt that was typed wrong (docs/phase-9/BUILD_RULINGS.md, ruling 33): the goods
leave the stock again, the average is what it would have been, the drawer gets its money back while its day is
open, and only the Owner does it, once, with a fresh MFA."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.identity.policy import ROLES, Permission, RoleCode

from tests.conftest import Harness, SeedUser
from tests.integration.test_insights_overview import fresh
from tests.integration.test_kopi_day_close import close
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale
from tests.support.creative import Member, member
from tests.support.kopi import (
    RECEIPTS,
    STOCK,
    STOCK_COUNTS,
    WASTE,
    balance,
    business_day,
    create_item,
    key,
    movements,
    receipt_body,
    receipt_line,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
WRONG = "Kelebihan satu nol"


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
async def beans(owner: Member, unit: uuid.UUID) -> str:
    return str((await create_item(owner.client, unit, "KOPI", kind="BAHAN", base_unit="GRAM"))["id"])


async def received(who: Member, unit: uuid.UUID, item: str, total: str, source: str = "TRANSFER") -> Any:
    day = await business_day(who.client, unit)
    response = await who.client.post(
        RECEIPTS,
        json=receipt_body(
            unit, [receipt_line(item, "1000", "BASE", total)], received_on=day, payment_source=source
        ),
        headers=key(f"terima-{uuid.uuid4()}"),
    )
    assert response.status_code == 201, response.text
    return response.json()


async def void(who: Member, receipt: Any, reason: str = WRONG) -> Any:
    return await who.client.post(f"{RECEIPTS}/{receipt['id']}/void", json={"reason": reason})


async def test_a_receipt_called_off_leaves_the_stock_as_if_it_was_never_written(
    owner: Member, kasir: Member, unit: uuid.UUID, beans: str, admin_db: asyncpg.Connection
) -> None:
    await received(kasir, unit, beans, "4000")
    wrong = await received(kasir, unit, beans, "40000")
    assert wrong["voided"] is None
    thrown = await kasir.client.post(
        WASTE, json={"item_id": beans, "quantity": "100", "reason": "Tumpah"}, headers=key("tumpah-01")
    )
    assert thrown.status_code == 201, thrown.text
    assert await balance(admin_db, beans) == (Decimal(1900), Decimal(22))

    response = await void(owner, wrong)
    assert response.status_code == 200, response.text
    day = await business_day(owner.client, unit)
    called_off = response.json()["voided"]
    assert (called_off["reason"], called_off["business_date"], called_off["own_request"]) == (
        WRONG,
        day,
        False,
    )
    assert called_off["voided_by"] == str(owner.user.id)
    assert {**response.json(), "voided": None} == wrong  # what was written stays

    assert await balance(admin_db, beans) == (Decimal(900), Decimal(4))
    last = (await movements(admin_db, beans))[-1]
    assert (last["kind"], last["source_type"]) == ("PENERIMAAN_BATAL", "RECEIPT_VOID")
    assert (last["quantity"], last["unit_cost"], last["value"]) == (-1000, 40, -40000)
    assert (last["on_hand_after"], last["avg_after"]) == (900, 4)
    assert (await client_events(admin_db, "kopi_receipt", wrong["id"], "kopi.receipt.voided")) == [
        (
            "kopi.receipt.voided",
            owner.user.id,
            {
                "lines": 1,
                "payment_source": "TRANSFER",
                "total": "40000",
                "cash_reversed": False,
                "step_up": True,
                "own_request": False,
            },
        )
    ]
    listed = (await kasir.client.get(RECEIPTS)).json()["receipts"]
    assert [(row["total"], row["voided"] is not None) for row in listed] == [("40000", True), ("4000", False)]
    card = (await owner.client.get(f"{STOCK}/{beans}/card")).json()["movements"]
    assert [row["kind"] for row in card][-1] == "PENERIMAAN_BATAL"

    # The right one is written as any other; the average takes it from there.
    await received(kasir, unit, beans, "4000")
    assert await balance(admin_db, beans) == (Decimal(1900), Decimal(4))


async def test_two_receipts_called_off_one_after_the_other(
    owner: Member, unit: uuid.UUID, beans: str, admin_db: asyncpg.Connection
) -> None:
    await received(owner, unit, beans, "4000")
    first = await received(owner, unit, beans, "40000")
    await received(owner, unit, beans, "6000")
    second = await received(owner, unit, beans, "90000")
    assert (await void(owner, first)).status_code == 200
    assert await balance(admin_db, beans) == (Decimal(3000), Decimal("33.333333"))
    last = await void(owner, second)
    assert last.json()["voided"]["own_request"] is True  # the Owner wrote it as well, and that is said
    assert await balance(admin_db, beans) == (Decimal(2000), Decimal(5))


async def test_the_drawer_gets_its_money_back_while_its_day_is_open(
    harness: Harness, owner: Member, unit: uuid.UUID, beans: str, admin_db: asyncpg.Connection
) -> None:
    today = await received(owner, unit, beans, "40000", "KAS_LACI")
    assert (await void(owner, today)).status_code == 200
    row = await admin_db.fetchrow(
        "SELECT status, reverse_reason, reversed_by FROM app.kopi_cash_movements WHERE source_id = $1",
        uuid.UUID(today["id"]),
    )
    assert tuple(row) == ("DIBALIK", WRONG, owner.user.id)

    earlier = await received(owner, unit, beans, "50000", "KAS_LACI")
    closed_on = await admin_db.fetchval(
        "SELECT business_date FROM app.kopi_purchase_receipts WHERE id = $1", uuid.UUID(earlier["id"])
    )
    nothing = {"cash": "0", "qris": "0", "transfer": "0"}
    shut = await close(owner.client, unit, closed_on.isoformat(), nothing, "tutup-0001", note="Uji")
    assert shut.status_code == 201, shut.text
    refused = await void(owner, earlier)
    assert error_of(refused) == (409, "DAY_CLOSED")
    harness.clock.advance(timedelta(days=1))
    owner = await fresh(harness, owner)
    called_off = await void(owner, earlier)
    assert called_off.status_code == 200, called_off.text
    assert called_off.json()["voided"]["business_date"] == (closed_on + timedelta(days=1)).isoformat()
    assert (
        await admin_db.fetchval(
            "SELECT status FROM app.kopi_cash_movements WHERE source_id = $1", uuid.UUID(earlier["id"])
        )
        == "TERCATAT"  # a closed day keeps its drawer
    )


async def test_only_the_owner_calls_a_receipt_off_with_a_fresh_mfa(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    beans: str,
    admin_db: asyncpg.Connection,
) -> None:
    receipt = await received(kasir, unit, beans, "40000")
    outsider = await member(harness, seed_user, business_units, "luar", "sales_cs", "CLIENT_SERVICES")
    assert error_of(await void(kasir, receipt)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.receipt.void",
        "kopi.inventory.approve",
    )
    assert error_of(await void(finance, receipt)) == (403, "PERMISSION_DENIED")  # who sees no receipts
    assert (await void(outsider, receipt)).status_code == 404
    assert field_errors(await void(owner, receipt, f"Salah{BIDI}")) == [("reason", "bidi_control_characters")]
    assert field_errors(await void(owner, receipt, "  ")) == [("reason", "too_short")]
    late = Member(owner.user, await stale(harness, owner), unit)
    assert error_of(await void(late, receipt)) == (401, "STEP_UP_REQUIRED")
    assert await balance(admin_db, beans) == (Decimal(1000), Decimal(40))


async def test_a_receipt_is_called_off_once_and_not_while_its_goods_are_being_counted(
    owner: Member, kasir: Member, finance: Member, unit: uuid.UUID, beans: str, admin_db: asyncpg.Connection
) -> None:
    receipt = await received(kasir, unit, beans, "40000")
    count = await kasir.client.post(
        STOCK_COUNTS,
        json={"business_unit_id": str(unit), "lines": [{"item_id": beans, "counted_quantity": "990"}]},
        headers=key("hitung-0001"),
    )
    assert count.status_code == 201, count.text
    assert error_of(await void(owner, receipt)) == (409, "ITEM_IN_PENDING_COUNT")
    decided = await finance.client.post(f"{STOCK_COUNTS}/{count.json()['id']}/approve")
    assert decided.status_code == 200, decided.text

    answers = await asyncio.gather(void(owner, receipt), void(owner, receipt))
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert error_of(await void(owner, receipt)) == (409, "RECEIPT_ALREADY_VOIDED")
    assert await balance(admin_db, beans) == (Decimal(-10), Decimal(0))
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_receipt_voids") == 1


def test_calling_off_needs_no_new_permission() -> None:
    """Whoever sees receipts and decides stock counts: today that is the Owner alone."""
    both = {Permission.KOPI_INVENTORY_RECORD, Permission.KOPI_INVENTORY_APPROVE}
    assert [code for code, role in ROLES.items() if both <= role.permissions] == [RoleCode.OWNER]
