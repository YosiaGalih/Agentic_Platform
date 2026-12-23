"""The cash drawer (docs/phase-5/DESIGN.md section 5.6; IMPLEMENTATION_PLAN.md Task 12): the opening float and
cash paid out are recorded by Sales/CS, Owner deposits and drawings only by Finance or the Owner, every entry
with a reason on the current business date; a wrong entry is reversed (never edited), and the cash paid for a
goods receipt is corrected with an Owner deposit, never reversed."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import KOPI, RECEIPTS, business_day, key, receipt_body, receipt_line, sale_menu

CASH = f"{KOPI}/cash-movements"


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
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


def cash_body(unit: uuid.UUID, kind: str, amount: str, reason: str) -> dict[str, str]:
    return {"business_unit_id": str(unit), "kind": kind, "amount": amount, "reason": reason}


async def record(
    http: httpx.AsyncClient, unit: uuid.UUID, kind: str, amount: str, reason: str, idempotency_key: str
) -> httpx.Response:
    return await http.post(CASH, json=cash_body(unit, kind, amount, reason), headers=key(idempotency_key))


async def recorded(
    http: httpx.AsyncClient, unit: uuid.UUID, kind: str, amount: str, reason: str, idempotency_key: str
) -> dict[str, Any]:
    response = await record(http, unit, kind, amount, reason, idempotency_key)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def reverse(
    http: httpx.AsyncClient, movement: dict[str, Any], reason: str = "Salah catat"
) -> httpx.Response:
    return await http.post(f"{CASH}/{movement['id']}/reverse", json={"reason": reason})


async def drawer(
    http: httpx.AsyncClient, unit: uuid.UUID, business_date: str | None = None
) -> dict[str, Any]:
    params = {"business_unit_id": str(unit)}
    if business_date is not None:
        params["business_date"] = business_date
    response = await http.get(CASH, params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


def summary(movement: dict[str, Any]) -> tuple[str, str, str, str]:
    return movement["kind"], movement["amount"], movement["reason"], movement["status"]


async def test_the_drawer_takes_the_float_and_cash_paid_out_on_the_business_day(
    kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    today = await business_day(kasir.client, unit)
    float_ = await recorded(
        kasir.client, unit, "MODAL_AWAL", "200000", "Uang kembalian pagi", "laci-modal-01"
    )
    assert summary(float_) == ("MODAL_AWAL", "200000", "Uang kembalian pagi", "TERCATAT")
    assert (float_["business_date"], float_["recorded_by"], float_["source_type"]) == (
        today,
        str(kasir.user.id),
        None,
    )
    parking = await recorded(kasir.client, unit, "KAS_KELUAR", "10000", "  Parkir  ", "laci-keluar-01")
    assert summary(parking) == ("KAS_KELUAR", "10000", "Parkir", "TERCATAT")

    day = await drawer(kasir.client, unit)
    assert day["business_date"] == today
    assert [summary(movement) for movement in day["movements"]] == [summary(float_), summary(parking)]
    assert await client_events(admin_db, "kopi_cash_movement", float_["id"], "kopi.cash.recorded") == [
        ("kopi.cash.recorded", kasir.user.id, {"kind": "MODAL_AWAL", "amount": "200000", "source_type": None})
    ]

    again = await record(kasir.client, unit, "MODAL_AWAL", "200000", "Uang kembalian pagi", "laci-modal-01")
    assert (again.status_code, again.json()) == (201, float_)
    reused = await record(kasir.client, unit, "MODAL_AWAL", "250000", "Uang kembalian pagi", "laci-modal-01")
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert len((await drawer(kasir.client, unit))["movements"]) == 2


@pytest.mark.parametrize(
    ("amount", "reason", "expected"),
    [
        ("0", "Parkir", [("amount", "string_pattern_mismatch")]),
        ("1500.5", "Parkir", [("amount", "string_pattern_mismatch")]),
        ("-5000", "Parkir", [("amount", "string_pattern_mismatch")]),
        ("100000001", "Parkir", [("amount", "out_of_range")]),
        ("50000000000", "Modal awal", [("amount", "out_of_range")]),
        ("5000", "   ", [("reason", "too_short")]),
        ("5000", "x" * 201, [("reason", "too_long")]),
    ],
)
async def test_an_entry_is_whole_rupiah_above_zero_with_a_reason(
    kasir: Member, unit: uuid.UUID, amount: str, reason: str, expected: list[tuple[str, str]]
) -> None:
    response = await record(kasir.client, unit, "KAS_KELUAR", amount, reason, f"laci-bentuk-{uuid.uuid4()}")
    assert field_errors(response) == expected
    assert (await drawer(kasir.client, unit))["movements"] == []


async def test_an_entry_is_at_most_one_hundred_million_rupiah(kasir: Member, unit: uuid.UUID) -> None:
    """The plan's bound for the drawer (1 to 100.000.000): a float typed with extra zeros is refused before it
    puts the expected cash off by billions (M3 review I-2)."""
    top = await recorded(kasir.client, unit, "MODAL_AWAL", "100000000", "Modal awal", "laci-batas-01")
    assert summary(top) == ("MODAL_AWAL", "100000000", "Modal awal", "TERCATAT")


async def test_owner_deposits_and_drawings_are_for_finance_or_the_owner(
    kasir: Member,
    finance: Member,
    owner: Member,
    outsider: Member,
    creative: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    for index, kind in enumerate(("SETORAN_OWNER", "PENGAMBILAN_OWNER")):
        response = await record(kasir.client, unit, kind, "300000", "Setor ke bank", f"laci-izin-{index}")
        assert error_of(response) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, kasir.user.id) == (
            "permission_denied",
            "kopi.cash.record",
            "kopi.dayclose.manage",
        )
    drawing = await recorded(
        finance.client, unit, "PENGAMBILAN_OWNER", "300000", "Diambil Owner", "laci-ambil-01"
    )
    assert summary(drawing) == ("PENGAMBILAN_OWNER", "300000", "Diambil Owner", "TERCATAT")
    deposit = await recorded(
        owner.client, unit, "SETORAN_OWNER", "50000", "Tambah kembalian", "laci-setor-01"
    )
    assert deposit["recorded_by"] == str(owner.user.id)
    float_ = await recorded(finance.client, unit, "MODAL_AWAL", "100000", "Kembalian", "laci-modal-02")
    assert float_["kind"] == "MODAL_AWAL"

    assert error_of(await reverse(kasir.client, drawing)) == (403, "PERMISSION_DENIED")
    assert len((await drawer(kasir.client, unit))["movements"]) == 3
    elsewhere = await record(outsider.client, unit, "MODAL_AWAL", "100000", "Kembalian", "laci-luar-01")
    assert error_of(elsewhere) == (403, "SCOPE_DENIED")
    assert error_of(await reverse(outsider.client, float_)) == (404, "NOT_FOUND")
    assert error_of(await creative.client.get(CASH, params={"business_unit_id": str(unit)})) == (
        403,
        "PERMISSION_DENIED",
    )
    anywhere = await owner.client.post(
        CASH,
        json=cash_body(uuid.uuid4(), "MODAL_AWAL", "1000", "Kembalian"),
        headers=key("laci-luar-02"),
    )
    assert error_of(anywhere) == (403, "SCOPE_DENIED")


async def test_a_wrong_entry_is_reversed_once_and_never_edited(
    kasir: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    parking = await recorded(kasir.client, unit, "KAS_KELUAR", "100000", "Parkir", "laci-balik-01")
    response = await reverse(kasir.client, parking, "  Salah ketik, harusnya 10000 ")
    assert response.status_code == 200, response.text
    reversed_ = response.json()
    assert summary(reversed_) == ("KAS_KELUAR", "100000", "Parkir", "DIBALIK")
    assert (reversed_["reversed_by"], reversed_["reverse_reason"]) == (
        str(kasir.user.id),
        "Salah ketik, harusnya 10000",
    )
    assert await client_events(admin_db, "kopi_cash_movement", parking["id"], "kopi.cash.reversed") == [
        ("kopi.cash.reversed", kasir.user.id, {"kind": "KAS_KELUAR", "amount": "100000", "source_type": None})
    ]
    assert error_of(await reverse(kasir.client, parking)) == (409, "CASH_NOT_REVERSIBLE")
    assert field_errors(await reverse(kasir.client, parking, " ")) == [("reason", "too_short")]

    drawing = await recorded(finance.client, unit, "PENGAMBILAN_OWNER", "50000", "Diambil", "laci-balik-02")
    assert (await reverse(finance.client, drawing)).status_code == 200
    assert [summary(movement)[3] for movement in (await drawer(kasir.client, unit))["movements"]] == [
        "DIBALIK",
        "DIBALIK",
    ]


async def test_cash_paid_for_a_receipt_is_not_reversed_here(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    today = await business_day(kasir.client, unit)
    body = receipt_body(
        unit,
        [receipt_line(menu.items["GELAS_12OZ"], "100", "BASE", "50000")],
        received_on=today,
        payment_source="KAS_LACI",
    )
    receipt = await kasir.client.post(RECEIPTS, json=body, headers=key("laci-terima-01"))
    assert receipt.status_code == 201, receipt.text
    [paid] = (await drawer(kasir.client, unit))["movements"]
    assert (summary(paid), paid["source_type"], paid["source_id"]) == (
        ("KAS_KELUAR", "50000", "Pembelian barang", "TERCATAT"),
        "RECEIPT",
        receipt.json()["id"],
    )
    refused = await reverse(owner.client, paid)
    assert error_of(refused) == (409, "CASH_NOT_REVERSIBLE")
    assert refused.json()["details"] == {"reason": ["RECEIPT"]}
    assert summary((await drawer(kasir.client, unit))["movements"][0])[3] == "TERCATAT"


async def test_the_drawer_of_another_day_is_read_by_date(
    harness: Harness, kasir: Member, unit: uuid.UUID
) -> None:
    harness.clock.offset = -timedelta(days=1)  # back, never ahead: the sessions stay valid
    yesterday = await business_day(kasir.client, unit)
    await recorded(kasir.client, unit, "MODAL_AWAL", "200000", "Kembalian", "laci-hari-01")
    harness.clock.offset = timedelta(0)
    today = await business_day(kasir.client, unit)
    assert today != yesterday
    await recorded(kasir.client, unit, "MODAL_AWAL", "150000", "Kembalian", "laci-hari-02")

    assert [summary(m)[1] for m in (await drawer(kasir.client, unit))["movements"]] == ["150000"]
    earlier = await drawer(kasir.client, unit, yesterday)
    assert (earlier["business_date"], [summary(m)[1] for m in earlier["movements"]]) == (
        yesterday,
        ["200000"],
    )
