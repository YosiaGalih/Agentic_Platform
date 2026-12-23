"""KOPI BUKA TUTUP stock counts (docs/phase-5/DESIGN.md sections 5.2 and 9; IMPLEMENTATION_PLAN.md Task 6):
the cashier submits what was counted, another person approves with a fresh MFA, and the difference is worked
out again at approval against the balance at the time of the count, so movements recorded in between still
count."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    RECEIPTS,
    STOCK_COUNTS,
    WASTE,
    balance,
    business_day,
    key,
    kopi_menu,
    movements,
    receipt_body,
    receipt_line,
    seed_balance,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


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
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kopi", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def stranger(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "asing", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def both(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """One person who is both cashier and finance in Kopi Retail."""
    user, client = await signed_in(
        harness, seed_user, "ganda", ("sales_cs", "KOPI_RETAIL"), ("finance", "KOPI_RETAIL")
    )
    return Member(user, client, business_units["KOPI_RETAIL"])


def count_body(unit: uuid.UUID, *lines: tuple[str, str], note: str | None = None) -> dict[str, Any]:
    return {
        "business_unit_id": str(unit),
        "lines": [{"item_id": item, "counted_quantity": counted} for item, counted in lines],
        "note": note,
    }


async def request_count(who: Member, unit: uuid.UUID, idem: str, *lines: tuple[str, str]) -> dict[str, Any]:
    response = await who.client.post(STOCK_COUNTS, json=count_body(unit, *lines), headers=key(idem))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def decide(who: Member, count: dict[str, Any], action: str, **body: Any) -> Any:
    return await who.client.post(f"{STOCK_COUNTS}/{count['id']}/{action}", json=body)


def by_item(count: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["item_code"]: line for line in count["lines"]}


# ---------------------------------------------------------------------- the difference at approval
async def test_an_approved_count_adjusts_by_the_difference_at_the_time_of_the_count(
    owner: Member, kasir: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    milk, coffee, cup = menu.items["SUSU_SAPI"], menu.items["KOPI"], menu.items["GELAS_12OZ"]
    await seed_balance(admin_db, milk, "1000", "20")
    await seed_balance(admin_db, coffee, "500", "250")
    await seed_balance(admin_db, cup, "100", "1500")
    today = await business_day(kasir.client, unit)

    body = count_body(unit, (milk, "900"), (coffee, "500"), (cup, "105"), note="Opname malam")
    response = await kasir.client.post(STOCK_COUNTS, json=body, headers=key("opname-malam-01"))
    assert response.status_code == 201, response.text
    count = response.json()
    assert {name: count[name] for name in ("status", "business_date", "note", "requested_by", "version")} == {
        "status": "PENDING",
        "business_date": today,
        "note": "Opname malam",
        "requested_by": str(kasir.user.id),
        "version": 1,
    }
    assert (count["decided_by"], count["decided_at"], count["decision_reason"], count["own_request"]) == (
        None,
        None,
        None,
        False,
    )
    assert [
        (
            line["item_code"],
            line["counted_quantity"],
            line["system_quantity_at_count"],
            line["difference_at_count"],
        )
        for line in count["lines"]
    ] == [
        ("GELAS_12OZ", "105.000", "100.000", "5.000"),
        ("KOPI", "500.000", "500.000", "0.000"),
        ("SUSU_SAPI", "900.000", "1000.000", "-100.000"),
    ]  # in item code order
    assert all(line["difference_at_approval"] is None for line in count["lines"])
    assert await balance(admin_db, milk) == (Decimal("1000.000"), Decimal("20.000000"))
    assert await client_events(admin_db, "kopi_stock_count", count["id"], "kopi.stock_count.requested") == [
        ("kopi.stock_count.requested", kasir.user.id, {"lines": 3})
    ]
    again = await kasir.client.post(STOCK_COUNTS, json=body, headers=key("opname-malam-01"))
    assert (again.status_code, again.json()) == (201, count)
    changed = count_body(unit, (milk, "901"))
    assert error_of(await kasir.client.post(STOCK_COUNTS, json=changed, headers=key("opname-malam-01"))) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )

    # Milk is thrown away after the count; it still counts on top of the adjustment.
    wasted = await kasir.client.post(
        WASTE, json={"item_id": milk, "quantity": "50", "reason": "Basi"}, headers=key("waste-susu-opname")
    )
    assert wasted.status_code == 201, wasted.text
    pending = await finance.client.get(
        STOCK_COUNTS, params={"business_unit_id": str(unit), "status": "PENDING"}
    )
    assert [row["id"] for row in pending.json()["counts"]] == [count["id"]]

    approved = await decide(finance, count, "approve")
    assert approved.status_code == 200, approved.text
    done = approved.json()
    assert (done["status"], done["decided_by"], done["own_request"], done["version"]) == (
        "APPROVED",
        str(finance.user.id),
        False,
        2,
    )
    lines = by_item(done)
    assert (lines["SUSU_SAPI"]["difference_at_approval"], lines["SUSU_SAPI"]["value_at_approval"]) == (
        "-100.000",
        "-2000.0000",
    )
    assert (lines["KOPI"]["difference_at_approval"], lines["KOPI"]["value_at_approval"]) == (
        "0.000",
        "0.0000",
    )
    assert (lines["GELAS_12OZ"]["difference_at_approval"], lines["GELAS_12OZ"]["value_at_approval"]) == (
        "5.000",
        "7500.0000",
    )
    assert await balance(admin_db, milk) == (Decimal("850.000"), Decimal("20.000000"))
    assert await balance(admin_db, coffee) == (Decimal("500.000"), Decimal("250.000000"))
    assert await balance(admin_db, cup) == (Decimal("105.000"), Decimal("1500.000000"))
    last = (await movements(admin_db, milk))[-1]
    assert (last["kind"], last["quantity"], last["unit_cost"], last["value"], last["source_type"]) == (
        "PENYESUAIAN",
        Decimal("-100.000"),
        Decimal("20.000000"),
        Decimal("-2000.0000"),
        "STOCK_COUNT",
    )
    assert last["source_id"] == uuid.UUID(count["id"])
    assert [row["kind"] for row in await movements(admin_db, coffee)] == ["PENERIMAAN"]
    stored = await admin_db.fetchrow(
        "SELECT decided_by, decision_business_date, step_up_at FROM app.kopi_stock_counts WHERE id = $1",
        uuid.UUID(count["id"]),
    )
    assert (stored["decided_by"], stored["decision_business_date"].isoformat()) == (finance.user.id, today)
    assert stored["step_up_at"] is not None
    assert await client_events(admin_db, "kopi_stock_count", count["id"], "kopi.stock_count.approved") == [
        (
            "kopi.stock_count.approved",
            finance.user.id,
            {
                "lines": 3,
                "adjusted": 2,
                "differences": [
                    {"item_id": cup, "difference": "5.000"},
                    {"item_id": milk, "difference": "-100.000"},
                ],
                "differences_truncated": False,
                "step_up": True,
                "own_request": False,
            },
        )
    ]

    # Decided once; the cashier reads the result without its value.
    assert error_of(await decide(finance, count, "approve")) == (409, "STOCK_COUNT_NOT_PENDING")
    assert error_of(await decide(finance, count, "reject", reason="Salah hitung")) == (
        409,
        "STOCK_COUNT_NOT_PENDING",
    )
    read = await kasir.client.get(f"{STOCK_COUNTS}/{count['id']}")
    assert read.status_code == 200, read.text
    assert by_item(read.json())["SUSU_SAPI"]["difference_at_approval"] == "-100.000"
    assert all(line["value_at_approval"] is None for line in read.json()["lines"])


# ---------------------------------------------------------------------- who decides
async def test_another_person_with_a_fresh_mfa_decides_a_count(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    both: Member,
    marketing: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    milk, coffee = menu.items["SUSU_SAPI"], menu.items["KOPI"]
    await seed_balance(admin_db, milk, "1000", "20")
    await seed_balance(admin_db, coffee, "500", "250")
    count = await request_count(kasir, unit, "opname-siapa-01", (milk, "990"))

    assert error_of(await decide(kasir, count, "approve")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.stock_count.approve",
        "kopi.inventory.approve",
    )
    assert error_of(await decide(outsider, count, "approve")) == (404, "NOT_FOUND")
    assert error_of(await marketing.client.get(f"{STOCK_COUNTS}/{count['id']}")) == (403, "PERMISSION_DENIED")
    assert error_of(await marketing.client.get(STOCK_COUNTS, params={"business_unit_id": str(unit)})) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await outsider.client.get(STOCK_COUNTS, params={"business_unit_id": str(unit)})) == (
        403,
        "SCOPE_DENIED",
    )
    late = await stale(harness, finance)
    assert error_of(await late.post(f"{STOCK_COUNTS}/{count['id']}/approve", json={})) == (
        401,
        "STEP_UP_REQUIRED",
    )
    assert (await kasir.client.get(f"{STOCK_COUNTS}/{count['id']}")).json()["status"] == "PENDING"
    assert await balance(admin_db, milk) == (Decimal("1000.000"), Decimal("20.000000"))

    # An item waits in one count at a time.
    busy = await both.client.post(
        STOCK_COUNTS, json=count_body(unit, (coffee, "1"), (milk, "1")), headers=key("opname-sibuk-01")
    )
    assert error_of(busy) == (409, "ITEM_IN_PENDING_COUNT")
    assert busy.json()["details"] == {"item_ids": [milk], "count_ids": [count["id"]]}

    # A person who both counts and approves does not decide their own count.
    own = await request_count(both, unit, "opname-ganda-01", (coffee, "480"))
    for action, body in (("approve", {}), ("reject", {"reason": "Ulang"})):
        assert error_of(await decide(both, own, action, **body)) == (409, "SELF_APPROVAL")
        assert await last_denial(admin_db, both.user.id) == (
            "self_approval_forbidden",
            f"kopi.stock_count.{action}",
            None,
        )
    assert (await both.client.get(f"{STOCK_COUNTS}/{own['id']}")).json()["status"] == "PENDING"

    # A rejection needs a reason; it changes no stock.
    assert error_of(await decide(finance, own, "reject")) == (400, "VALIDATION_FAILED")
    assert field_errors(await decide(finance, own, "reject", reason="   ")) == [("reason", "too_short")]
    rejected = await decide(finance, own, "reject", reason="Hitung ulang besok pagi")
    assert rejected.status_code == 200, rejected.text
    assert (rejected.json()["status"], rejected.json()["decision_reason"]) == (
        "REJECTED",
        "Hitung ulang besok pagi",
    )
    assert all(line["difference_at_approval"] is None for line in rejected.json()["lines"])
    assert await balance(admin_db, coffee) == (Decimal("500.000"), Decimal("250.000000"))
    assert await client_events(admin_db, "kopi_stock_count", own["id"], "kopi.stock_count.rejected") == [
        ("kopi.stock_count.rejected", finance.user.id, {"lines": 1, "step_up": True, "own_request": False})
    ]

    # The global Owner may decide their own count; it is recorded as such.
    mine = await request_count(owner, unit, "opname-pemilik-01", (coffee, "495"))
    approved = await decide(owner, mine, "approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["own_request"] is True
    assert await balance(admin_db, coffee) == (Decimal("495.000"), Decimal("250.000000"))
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_stock_count", mine["id"], "kopi.stock_count.approved"
    )
    assert (actor, metadata["own_request"], metadata["step_up"]) == (owner.user.id, True, True)

    # The cashier's count is still decided by finance, against the balance when it was counted.
    first = await decide(finance, count, "approve")
    assert first.status_code == 200, first.text
    assert await balance(admin_db, milk) == (Decimal("990.000"), Decimal("20.000000"))


# ---------------------------------------------------------------------- what a count may hold
async def test_a_count_names_each_active_item_once(
    owner: Member,
    kasir: Member,
    finance: Member,
    stranger: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    milk, coffee, oat = menu.items["SUSU_SAPI"], menu.items["KOPI"], menu.items["SUSU_OAT"]
    item = await admin_db.fetchrow("SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(oat))
    archived = await owner.client.patch(
        f"{ITEMS}/{oat}", json={"expected_version": item["version"], "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text

    def post(body: dict[str, Any], idem: str = "opname-salah-01") -> Any:
        return kasir.client.post(STOCK_COUNTS, json=body, headers=key(idem))

    assert field_errors(await post(count_body(unit, (milk, "1"), (milk, "2")))) == [
        ("lines[1].item_id", "duplicate")
    ]
    assert field_errors(await post(count_body(unit, (str(uuid.uuid4()), "1"), (oat, "1")))) == [
        ("lines[0].item_id", "unknown"),
        ("lines[1].item_id", "inactive"),
    ]
    assert field_errors(await post(count_body(unit, (coffee, "10000001")))) == [
        ("lines[0].counted_quantity", "out_of_range")
    ]
    assert field_errors(await post(count_body(unit, (coffee, "1"), note=f"ok{BIDI}"))) == [
        ("note", "bidi_control_characters")
    ]
    for shape in (
        count_body(unit),
        count_body(unit, (coffee, "-1")),
        count_body(unit, (coffee, "1.0001")),
        {**count_body(unit, (coffee, "1")), "lines": [{"item_id": coffee, "counted_quantity": "1"}] * 201},
    ):
        assert error_of(await post(shape))[0] == 400
    assert error_of(await kasir.client.post(STOCK_COUNTS, json=count_body(unit, (coffee, "1")))) == (
        400,
        "VALIDATION_FAILED",
    )
    denied = await finance.client.post(
        STOCK_COUNTS, json=count_body(unit, (coffee, "1")), headers=key("opname-uang-01")
    )
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.stock_count.request",
        "kopi.inventory.record",
    )
    assert error_of(
        await stranger.client.post(
            STOCK_COUNTS, json=count_body(unit, (coffee, "1")), headers=key("opname-luar-01")
        )
    ) == (403, "SCOPE_DENIED")
    assert error_of(await kasir.client.get(f"{STOCK_COUNTS}/{uuid.uuid4()}")) == (404, "NOT_FOUND")

    # Zero is a count, and stock below zero is counted back up at the average.
    await seed_balance(admin_db, coffee, "100", "250")
    spilled = await kasir.client.post(
        WASTE,
        json={"item_id": coffee, "quantity": "130", "reason": "Tumpah"},
        headers=key("waste-kopi-opname"),
    )
    assert spilled.status_code == 201, spilled.text
    zero = await request_count(kasir, unit, "opname-nol-01", (coffee, "0"))
    assert by_item(zero)["KOPI"]["difference_at_count"] == "30.000"
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_counts") == 1
    settled = await decide(finance, zero, "approve")
    assert settled.status_code == 200, settled.text
    assert by_item(settled.json())["KOPI"]["value_at_approval"] == "7500.0000"
    assert await balance(admin_db, coffee) == (Decimal("0.000"), Decimal("250.000000"))


async def test_two_counts_of_the_same_item_at_once_leave_one_pending(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "1000", "20")
    responses = await asyncio.gather(
        *(
            kasir.client.post(
                STOCK_COUNTS,
                json=count_body(unit, (milk, f"{990 + n}")),
                headers=key(f"opname-paralel-{n:02d}"),
            )
            for n in range(6)
        )
    )
    codes = sorted(response.status_code for response in responses)
    assert codes == [201, 409, 409, 409, 409, 409], [response.text for response in responses]
    assert {response.json()["code"] for response in responses if response.status_code == 409} == {
        "ITEM_IN_PENDING_COUNT"
    }
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_counts WHERE status = 'PENDING'") == 1


# ---------------------------------------------------------------------- M1 review
async def test_the_same_count_sent_twice_at_once_records_one_count(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    """A double tap sends one key twice before the first answer: both get the one count (M1 review #1)."""
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "1000", "20")
    body = count_body(unit, (milk, "990"))
    responses = await asyncio.gather(
        *(kasir.client.post(STOCK_COUNTS, json=body, headers=key("opname-ketuk-dua")) for _ in range(2))
    )
    assert [response.status_code for response in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_counts") == 1


async def test_an_item_never_received_is_not_counted_up_from_nothing(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    """Stock that never came in by a receipt or production has no cost, so a count may not create it: the
    opening stock is recorded as a receipt (M1 review #2). A count of zero, or of an item received at no
    cost, is still accepted."""
    menu = await kopi_menu(owner, unit)
    coffee, milk, cups = menu.items["KOPI"], menu.items["SUSU_SAPI"], menu.items["GELAS_12OZ"]
    await seed_balance(admin_db, milk, "1000", "20")
    refused = await kasir.client.post(
        STOCK_COUNTS, json=count_body(unit, (milk, "990"), (coffee, "3000")), headers=key("opname-stok-awal")
    )
    assert field_errors(refused) == [("lines[1].counted_quantity", "no_opening_cost")]
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_counts") == 0

    zero = await kasir.client.post(
        STOCK_COUNTS, json=count_body(unit, (coffee, "0")), headers=key("opname-nol-1")
    )
    assert zero.status_code == 201, zero.text
    today = await business_day(kasir.client, unit)
    sample = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(unit, [receipt_line(cups, "50", "BASE", "0")], received_on=today),
        headers=key("terima-contoh-01"),
    )
    assert sample.status_code == 201, sample.text
    found = await kasir.client.post(
        STOCK_COUNTS, json=count_body(unit, (cups, "60")), headers=key("opname-gelas")
    )
    assert found.status_code == 201, found.text
