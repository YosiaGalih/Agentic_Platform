"""Costs and bills (docs/phase-9/DESIGN.md section 4): who records and who decides, what counts and what
waits, a bill that is paid once, a cost that is taken back and never changed, months that are locked, and the
costs of the whole company that nobody with a role in one unit learns of."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.integration.test_campaigns import CAMPAIGNS, plan, reverse, spend, wib
from tests.integration.test_client_files import png, scan_jobs
from tests.support.agents import signed_in
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.clients import stale
from tests.support.creative import Member
from tests.support.stock import stock_events

EXPENSES = "/api/v1/finance/expenses"
PROOFS = "/api/v1/finance/expense-proofs"
MONTHS = "/api/v1/finance/months"
PNG = png()
UNITS = ("KOPI_RETAIL", "CLIENT_SERVICES", "STOCK_VIDEO")

type People = Callable[..., Awaitable[Member]]


@pytest.fixture
async def person(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> People:
    async def make(name: str, *roles: tuple[str, str | None], unit: str = "KOPI_RETAIL") -> Member:
        user, client = await signed_in(harness, seed_user, name, *roles)
        return Member(user, client, business_units[unit])

    return make


@pytest.fixture
async def owner(person: People) -> Member:
    return await person("owner", ("owner", None))


@pytest.fixture
async def finance(person: People) -> Member:
    """Finance of the coffee shop only."""
    return await person("fin_kopi", ("finance", "KOPI_RETAIL"))


@pytest.fixture
async def treasurer(person: People) -> Member:
    """Finance of the whole company."""
    return await person("fin_all", ("finance", None))


def last_month(harness: Harness) -> date:
    """A day of the month before this one."""
    return wib(harness).replace(day=1) - timedelta(days=5)


async def record(who: Member, day: date, key: str | None = None, **values: Any) -> httpx.Response:
    """A paid cost of the unit of ``who``."""
    body = {
        "business_unit_id": str(who.unit),
        "kind": "SEWA",
        "amount": "1500000",
        "spent_on": str(day),
        "paid_on": str(day),
        "payment_method": "TRANSFER",
        "payee": "Pemilik ruko",
    }
    return await who.client.post(
        EXPENSES, json=body | values, headers={"Idempotency-Key": key or f"biaya-{uuid.uuid4().hex}"}
    )


async def recorded(who: Member, day: date, **values: Any) -> dict[str, Any]:
    response = await record(who, day, **values)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


async def bill(who: Member, day: date, due: date, **values: Any) -> dict[str, Any]:
    unpaid = {"paid_on": None, "payment_method": None, "due_on": str(due)}
    return await recorded(who, day, **(unpaid | values))


async def move(who: Member, cost: str, step: str, key: str | None = None, **body: Any) -> httpx.Response:
    headers = {"Idempotency-Key": key or f"langkah-{uuid.uuid4().hex}"} if step == "reverse" else {}
    return await who.client.post(f"{EXPENSES}/{cost}/{step}", json=body, headers=headers)


async def one(who: Member, cost: str) -> dict[str, Any]:
    response = await who.client.get(f"{EXPENSES}/{cost}")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def listed(who: Member, **query: Any) -> dict[str, Any]:
    response = await who.client.get(EXPENSES, params=query)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def ids(found: dict[str, Any]) -> list[str]:
    return [row["id"] for row in found["items"]]


async def lock(who: Member, day: date) -> httpx.Response:
    return await who.client.post(f"{MONTHS}/{day:%Y-%m}/lock")


# ---------------------------------------------------------------------- recording
async def test_a_cost_is_recorded_once(
    harness: Harness, finance: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    first = await record(finance, today, "biaya-0001", note="Termasuk air")
    assert first.status_code == 201, first.text
    made = first.json()
    assert {name: made[name] for name in ("status", "amount", "payee", "paid_on", "due_on", "kind")} == {
        "status": "BOOKED",
        "amount": "1500000",
        "payee": "Pemilik ruko",
        "paid_on": str(today),
        "due_on": None,
        "kind": "SEWA",
    }
    again = await record(finance, today, "biaya-0001", note="Termasuk air")
    assert (again.status_code, again.json()["id"]) == (201, made["id"])
    assert again.headers["Idempotent-Replayed"] == "true"
    assert error_of(await record(finance, today, "biaya-0001")) == (409, "IDEMPOTENCY_KEY_REUSED")
    found = await listed(finance)
    assert (ids(found), found["booked"], found["waiting"]) == ([made["id"]], "1500000", "0")
    [(_, actor, metadata)] = await stock_events(admin_db, "expense", made["id"], "finance.expense.recorded")
    assert (actor, metadata["amount"], metadata["status"]) == (finance.user.id, "1500000", "BOOKED")
    said = await all_audit_text(admin_db)
    assert "Pemilik ruko" not in said
    assert "Termasuk air" not in said


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"amount": "0"}, "amount"),
        ({"amount": "1000000001"}, "amount"),
        ({"kind": "BAHAN"}, "kind"),  # goods of the shop are receipts, and stand in the cost of what was sold
        ({"kind": "LAIN_LAIN"}, "note"),
        ({"payee": None}, "payee"),
        ({"payee": "a\u202eb"}, "payee"),
        ({"note": "a\u200bb"}, "note"),
        ({"spent_on": "2019-12-31"}, "spent_on"),
        ({"paid_on": "2019-12-31"}, "paid_on"),
        ({"payment_method": None}, "payment_method"),
        ({"paid_on": None, "payment_method": None}, "due_on"),
        ({"paid_on": None, "due_on": "2026-12-31"}, "payment_method"),
        ({"due_on": "2026-12-31"}, "due_on"),  # what is paid is not due
    ],
)
async def test_what_a_cost_says_is_checked(
    harness: Harness, finance: Member, values: dict[str, Any], field: str
) -> None:
    refused = await record(finance, wib(harness), **values)
    assert [name for name, _ in field_errors(refused)] == [field]


async def test_days_that_make_no_sense_are_refused(harness: Harness, finance: Member) -> None:
    today = wib(harness)
    tomorrow = str(today + timedelta(days=1))
    assert field_errors(await record(finance, today, paid_on=tomorrow)) == [("paid_on", "OUT_OF_RANGE")]
    # Rent of the next month may be paid before it: it counts in its own month.
    ahead = await record(finance, today, spent_on=str(today + timedelta(days=40)))
    assert ahead.status_code == 201, ahead.text
    far = await record(finance, today, spent_on=str(today + timedelta(days=80)))
    assert field_errors(far) == [("spent_on", "OUT_OF_RANGE")]


async def test_a_bill_is_paid_once(harness: Harness, finance: Member, admin_db: asyncpg.Connection) -> None:
    today = wib(harness)
    made = await bill(finance, today, today + timedelta(days=9), kind="UTILITAS")
    await recorded(finance, today)
    found = await listed(finance, view="BILLS")
    assert (ids(found), made["paid_on"]) == ([made["id"]], None)
    late = await move(
        finance, made["id"], "pay", paid_on=str(today + timedelta(days=1)), payment_method="QRIS"
    )
    assert field_errors(late) == [("paid_on", "OUT_OF_RANGE")]
    paid = await move(finance, made["id"], "pay", paid_on=str(today), payment_method="QRIS")
    assert paid.status_code == 200, paid.text
    assert (paid.json()["paid_on"], paid.json()["payment_method"]) == (str(today), "QRIS")
    [event] = paid.json()["events"]
    assert (event["kind"], event["by"]["id"]) == ("PAID", str(finance.user.id))
    twice = await move(finance, made["id"], "pay", paid_on=str(today), payment_method="TUNAI")
    assert error_of(twice) == (409, "INVALID_EXPENSE_TRANSITION")
    assert ids(await listed(finance, view="BILLS")) == []
    assert len(await stock_events(admin_db, "expense", made["id"], "finance.expense.paid")) == 1


# ---------------------------------------------------------------------- approval
async def test_a_large_cost_waits_for_the_owner(
    harness: Harness, owner: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    at_the_limit = await recorded(finance, today, amount="2000000", payee="Toko mesin")
    assert (at_the_limit["status"], at_the_limit["approval_required"]) == ("BOOKED", False)
    made = await recorded(finance, today, amount="2000001")
    assert (made["status"], made["approval_required"]) == ("WAITING", True)
    found = await listed(finance)
    assert (found["booked"], found["waiting"]) == ("2000000", "2000001")
    assert ids(await listed(owner, view="WAITING")) == [made["id"]]

    assert error_of(await move(finance, made["id"], "approve")) == (403, "PERMISSION_DENIED")
    denied = await last_denial(admin_db, finance.user.id)
    assert denied == ("permission_denied", "finance.expense.approve", "finance.expenses.approve")
    assert error_of(await move(finance, made["id"], "reverse", reason="Salah")) == (
        409,
        "INVALID_EXPENSE_TRANSITION",
    )
    old = Member(owner.user, await stale(harness, owner), owner.unit)
    assert error_of(await move(old, made["id"], "approve")) == (401, "STEP_UP_REQUIRED")
    done = await move(owner, made["id"], "approve")
    assert done.status_code == 200, done.text
    [event] = done.json()["events"]
    assert (done.json()["status"], event["kind"], event["own_request"]) == ("BOOKED", "APPROVED", False)
    assert (await listed(finance))["booked"] == "4000001"
    assert error_of(await move(owner, made["id"], "decline", reason="Tidak jadi")) == (
        409,
        "INVALID_EXPENSE_TRANSITION",
    )


async def test_the_owner_decides_an_own_cost_and_it_says_so(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    made = await recorded(owner, wib(harness), amount="9000000", business_unit_id=None)
    assert made["status"] == "WAITING"  # also what the Owner writes: somebody looks at it a second time
    done = await move(owner, made["id"], "approve")
    assert done.json()["events"][0]["own_request"] is True
    [(_, _, metadata)] = await stock_events(admin_db, "expense", made["id"], "finance.expense.approved")
    assert (metadata["own_request"], metadata["step_up"], metadata["company"]) == (True, True, True)


async def test_one_payment_is_not_cut_into_pieces(
    harness: Harness, finance: Member, treasurer: Member
) -> None:
    """The same person, unit, day, kind and payee together: what is above the limit waits."""
    today = wib(harness)
    whole = await recorded(finance, today, amount="1200000")
    assert whole["status"] == "BOOKED"
    assert (await recorded(finance, today, amount="800000"))["status"] == "BOOKED"
    assert (await recorded(finance, today, amount="1"))["status"] == "WAITING"
    assert (await recorded(finance, today, amount="1", payee="pemilik  RUKO"))["status"] == "WAITING"
    # Another day, kind, payee or person is another payment; what was taken back does not count.
    assert (await recorded(finance, today - timedelta(days=1), amount="900000"))["status"] == "BOOKED"
    assert (await recorded(finance, today, amount="900000", kind="JASA"))["status"] == "BOOKED"
    assert (await recorded(finance, today, amount="900000", payee="Toko cat"))["status"] == "BOOKED"
    assert (await recorded(treasurer, today, amount="900000"))["status"] == "BOOKED"
    assert (await move(finance, whole["id"], "reverse", reason="Salah catat")).status_code == 200
    assert (await recorded(finance, today, amount="1200000"))["status"] == "BOOKED"


async def test_two_pieces_at_the_same_moment(harness: Harness, finance: Member) -> None:
    today = wib(harness)
    answers = await asyncio.gather(*(record(finance, today, amount="1500000") for _ in range(3)))
    assert sorted(answer.json()["status"] for answer in answers) == ["BOOKED", "WAITING", "WAITING"]


async def test_what_waits_is_declined_or_withdrawn(
    harness: Harness, owner: Member, finance: Member, treasurer: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    first = (await recorded(finance, today, amount="3000000"))["id"]
    unsaid = await move(owner, first, "decline")
    assert [name for name, _ in field_errors(unsaid)] == ["reason"]
    done = await move(owner, first, "decline", reason="Tunggu bulan depan")
    assert (done.json()["status"], done.json()["events"][0]["note"]) == ("DECLINED", "Tunggu bulan depan")
    second = (await recorded(finance, today, amount="3000000"))["id"]
    # Only the person who wrote it takes it off the table again.
    assert error_of(await move(treasurer, second, "withdraw")) == (403, "PERMISSION_DENIED")
    assert (await move(finance, second, "withdraw")).json()["status"] == "WITHDRAWN"
    assert error_of(await move(owner, second, "approve")) == (409, "INVALID_EXPENSE_TRANSITION")
    found = await listed(finance)
    assert (len(found["items"]), found["booked"], found["waiting"]) == (2, "0", "0")
    assert "Tunggu bulan depan" not in await all_audit_text(admin_db)


async def test_two_decisions_at_the_same_moment(harness: Harness, owner: Member, finance: Member) -> None:
    made = (await recorded(finance, wib(harness), amount="3000000"))["id"]
    answers = await asyncio.gather(move(owner, made, "approve"), move(finance, made, "withdraw"))
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert len((await one(owner, made))["events"]) == 1


# ---------------------------------------------------------------------- taking back
async def test_a_cost_is_taken_back_once_and_never_changed(
    harness: Harness, owner: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    small = await recorded(finance, today)
    back = await move(finance, small["id"], "reverse", "balik-0001", reason="Salah unit")
    assert back.status_code == 200, back.text
    assert (back.json()["reversal"]["reason"], back.json()["reversal"]["spent_on"]) == (
        "Salah unit",
        str(today),
    )
    again = await move(finance, small["id"], "reverse", "balik-0001", reason="Salah unit")
    assert (again.status_code, again.headers["Idempotent-Replayed"]) == (200, "true")
    assert error_of(await move(finance, small["id"], "reverse", reason="Lagi")) == (
        409,
        "EXPENSE_ALREADY_REVERSED",
    )
    # What the Owner approved, the Owner takes back.
    large = (await recorded(finance, today, amount="5000000"))["id"]
    assert (await move(owner, large, "approve")).status_code == 200
    assert error_of(await move(finance, large, "reverse", reason="Salah")) == (403, "PERMISSION_DENIED")
    old = Member(owner.user, await stale(harness, owner), owner.unit)
    assert error_of(await move(old, large, "reverse", reason="Salah")) == (401, "STEP_UP_REQUIRED")
    assert (await move(owner, large, "reverse", reason="Salah")).status_code == 200
    found = await listed(finance)
    assert (found["booked"], len(found["items"])) == ("0", 2)
    # A bill that was taken back is not due and is not paid any more.
    due = (await bill(finance, today, today))["id"]
    assert (await move(finance, due, "reverse", reason="Dobel")).status_code == 200
    assert ids(await listed(finance, view="BILLS")) == []
    assert error_of(await move(finance, due, "pay", paid_on=str(today), payment_method="TUNAI")) == (
        409,
        "INVALID_EXPENSE_TRANSITION",
    )
    assert "Salah unit" not in await all_audit_text(admin_db)


# ---------------------------------------------------------------------- who sees what
async def test_costs_of_the_company_are_for_company_roles(
    harness: Harness,
    person: People,
    owner: Member,
    finance: Member,
    treasurer: Member,
    admin_db: asyncpg.Connection,
) -> None:
    today = wib(harness)
    everywhere = await person("fin_three", *(("finance", unit) for unit in UNITS))
    shared = await recorded(treasurer, today, amount="1100000", business_unit_id=None, kind="LANGGANAN")
    assert shared["business_unit_id"] is None
    for who in (finance, everywhere):
        assert error_of(await record(who, today, business_unit_id=None)) == (403, "SCOPE_DENIED")
        assert error_of(await who.client.get(f"{EXPENSES}/{shared['id']}")) == (404, "NOT_FOUND")
        for step, body in (("reverse", {"reason": "Salah"}), ("withdraw", {}), ("approve", {})):
            assert error_of(await move(who, shared["id"], step, **body)) == (404, "NOT_FOUND")
        found = await listed(who)
        assert (ids(found), found["booked"]) == ([], "0")
        assert error_of(await who.client.get(EXPENSES, params={"company": "true"})) == (403, "SCOPE_DENIED")
    denied = await last_denial(admin_db, everywhere.user.id)
    assert denied[0] == "scope_denied"
    assert ids(await listed(owner, company=True)) == [shared["id"]]
    assert ids(await listed(owner, business_unit_id=str(owner.unit))) == []
    assert ids(await listed(owner)) == [shared["id"]]


async def test_costs_of_a_unit_stay_in_the_unit(
    harness: Harness, person: People, finance: Member, business_units: dict[str, uuid.UUID]
) -> None:
    today = wib(harness)
    made = await recorded(finance, today)
    other = await person("fin_stock", ("finance", "STOCK_VIDEO"), unit="STOCK_VIDEO")
    assert error_of(await other.client.get(f"{EXPENSES}/{made['id']}")) == (404, "NOT_FOUND")
    assert error_of(await move(other, made["id"], "reverse", reason="Salah")) == (404, "NOT_FOUND")
    kopi = str(business_units["KOPI_RETAIL"])
    assert error_of(await record(other, today, business_unit_id=kopi)) == (403, "SCOPE_DENIED")
    assert error_of(await other.client.get(EXPENSES, params={"business_unit_id": kopi})) == (
        403,
        "SCOPE_DENIED",
    )


async def test_who_records_and_who_only_reads(harness: Harness, person: People, finance: Member) -> None:
    today = wib(harness)
    made = (await bill(finance, today, today))["id"]
    auditor = await person("auditor", ("viewer_auditor", "KOPI_RETAIL"))
    assert ids(await listed(auditor)) == [made]
    assert error_of(await record(auditor, today)) == (403, "PERMISSION_DENIED")
    pay = {"paid_on": str(today), "payment_method": "TUNAI"}
    assert error_of(await move(auditor, made, "pay", **pay)) == (403, "PERMISSION_DENIED")
    assert error_of(await move(auditor, made, "reverse", reason="Salah")) == (403, "PERMISSION_DENIED")
    for role in ("administrator", "marketing_operator", "sales_cs"):
        nobody = await person(f"no_{role[:8]}", (role, "KOPI_RETAIL"))
        assert error_of(await nobody.client.get(EXPENSES)) == (403, "PERMISSION_DENIED")
        assert error_of(await nobody.client.get(f"{EXPENSES}/{made}")) == (403, "PERMISSION_DENIED")
        assert error_of(await record(nobody, today)) == (403, "PERMISSION_DENIED")


async def test_the_list_is_narrowed_by_days_and_kind(harness: Harness, finance: Member) -> None:
    today = wib(harness)
    before = await recorded(finance, last_month(harness), amount="100000")
    now = await recorded(finance, today, amount="200000", kind="JASA")
    first = today.replace(day=1)
    found = await listed(finance, **{"from": str(first), "to": str(today)})
    assert (ids(found), found["booked"]) == ([now["id"]], "200000")
    assert ids(await listed(finance, kind="SEWA")) == [before["id"]]
    assert ids(await listed(finance)) == [now["id"], before["id"]]
    backwards = await finance.client.get(EXPENSES, params={"from": str(today), "to": str(first)})
    if today != first:
        assert error_of(backwards) == (400, "PERIOD_TOO_LONG")


# ---------------------------------------------------------------------- locked months
async def test_a_locked_month_takes_nothing(
    harness: Harness, owner: Member, finance: Member, treasurer: Member, admin_db: asyncpg.Connection
) -> None:
    today, before = wib(harness), last_month(harness)
    kept = await recorded(finance, before)
    due = (await bill(finance, before, today, kind="UTILITAS"))["id"]
    assert error_of(await lock(treasurer, before)) == (403, "PERMISSION_DENIED")
    assert error_of(await lock(owner, today)) == (409, "MONTH_NOT_OVER")
    old = Member(owner.user, await stale(harness, owner), owner.unit)
    assert error_of(await lock(old, before)) == (401, "STEP_UP_REQUIRED")
    waits = (await recorded(finance, before, amount="3000000", payee="Toko mesin"))["id"]
    assert error_of(await lock(owner, before)) == (409, "MONTH_WAITS")
    assert (await move(finance, waits, "withdraw")).status_code == 200
    done = await lock(owner, before)
    assert done.status_code == 200, done.text
    assert (done.json()["month"], done.json()["locked_by"]["id"]) == (f"{before:%Y-%m}", str(owner.user.id))
    assert error_of(await lock(owner, before)) == (409, "MONTH_ALREADY_LOCKED")

    refused = await record(owner, before, amount="1000")
    assert error_of(refused) == (409, "MONTH_LOCKED")
    assert refused.json()["details"]["month"] == [f"{before:%Y-%m}"]
    assert error_of(await record(finance, today, paid_on=str(before))) == (409, "MONTH_LOCKED")
    pay = {"paid_on": str(before), "payment_method": "TUNAI"}
    assert error_of(await move(finance, due, "pay", **pay)) == (409, "MONTH_LOCKED")
    assert (await move(finance, due, "pay", **(pay | {"paid_on": str(today)}))).status_code == 200
    # A mistake in a locked month is taken back in this one.
    back = await move(finance, kept["id"], "reverse", reason="Salah unit")
    assert back.status_code == 200, back.text
    assert (back.json()["reversal"]["spent_on"], back.json()["reversal"]["paid_on"]) == (
        str(today),
        str(today),
    )
    row = await admin_db.fetchrow(
        "SELECT reason_code, safe_metadata FROM app.audit_logs WHERE action = 'finance.month.denied' "
        "AND actor_user_id = $1",
        owner.user.id,
    )
    assert (row["reason_code"], row["safe_metadata"]["month"]) == ("MONTH_LOCKED", f"{before:%Y-%m}")


async def test_the_months_say_what_is_locked_and_what_waits(
    harness: Harness, finance: Member, treasurer: Member
) -> None:
    today, before = wib(harness), last_month(harness)
    await recorded(finance, before, amount="3000000")
    response = await treasurer.client.get(MONTHS)
    assert response.status_code == 200, response.text
    months = {row["month"]: row for row in response.json()["items"]}
    assert len(months) == 24
    running, last = months[f"{today:%Y-%m}"], months[f"{before:%Y-%m}"]
    assert (running["over"], running["waits"], running["locked_at"]) == (False, False, None)
    assert (last["over"], last["waits"], last["locked_at"]) == (True, True, None)
    # Who sees one unit is not told about the others.
    seen = (await finance.client.get(MONTHS)).json()["items"]
    assert {row["waits"] for row in seen} == {None}


async def test_a_month_is_locked_while_somebody_writes_in_it(
    harness: Harness, owner: Member, finance: Member
) -> None:
    """Either the cost was first and the lock came after it, or the lock was first and refused it."""
    before = last_month(harness)
    locked, *costs = await asyncio.gather(
        lock(owner, before), *(record(finance, before, amount="1000") for _ in range(4))
    )
    assert locked.status_code == 200, locked.text
    assert {error_of(cost) if cost.status_code != 201 else None for cost in costs} <= {
        None,
        (409, "MONTH_LOCKED"),
    }
    booked = sum(cost.status_code == 201 for cost in costs)
    assert (await listed(finance))["booked"] == str(booked * 1000)


# ---------------------------------------------------------------------- proofs
async def send_proof(who: Member, cost: str, body: bytes = PNG, key: str | None = None) -> httpx.Response:
    return await who.client.post(
        PROOFS,
        params={"expense_id": cost},
        content=body,
        headers={
            "Idempotency-Key": key or f"bukti-{uuid.uuid4().hex}",
            "content-type": "application/octet-stream",
        },
    )


async def scanned_clean(admin_db: asyncpg.Connection, proof: str) -> None:
    """What the media worker writes about a clean proof."""
    await admin_db.execute(
        "UPDATE app.client_document_files SET scan_status = 'CLEAN', scanned_at = now() WHERE id = $1",
        uuid.UUID(proof),
    )


async def test_a_proof_is_scanned_and_belongs_to_its_cost(
    harness: Harness, owner: Member, finance: Member, treasurer: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    cost = (await recorded(finance, today))["id"]
    first = await send_proof(finance, cost, key="bukti-0001")
    assert first.status_code == 201, first.text
    proof = first.json()["id"]
    assert (await send_proof(finance, cost, key="bukti-0001")).json()["id"] == proof
    assert await scan_jobs(admin_db, proof) == [("SCAN_DOCUMENT", "QUEUED")]
    [seen] = (await one(finance, cost))["proofs"]
    assert (seen["id"], seen["scan_status"]) == (proof, "SCANNING")
    url = f"{EXPENSES}/{cost}/proofs/{proof}/download-url"
    assert error_of(await finance.client.post(url)) == (409, "PROOF_NOT_CLEAN")
    await scanned_clean(admin_db, proof)
    signed = await treasurer.client.post(url)
    assert signed.status_code == 200, signed.text
    assert "EXPENSE_PROOF" in signed.json()["url"] or "expense" in signed.json()["url"].lower()
    # Not through another cost, and not through Client Services.
    other = (await recorded(finance, today, payee="Toko cat"))["id"]
    wrong = await finance.client.post(f"{EXPENSES}/{other}/proofs/{proof}/download-url")
    assert error_of(wrong) == (404, "NOT_FOUND")
    around = await owner.client.post(f"/api/v1/client-document-files/{proof}/download-url")
    assert error_of(around) == (404, "NOT_FOUND")
    for _ in range(4):
        assert (await send_proof(finance, cost)).status_code == 201
    assert error_of(await send_proof(finance, cost)) == (409, "TOO_MANY_PROOFS")
    assert error_of(await send_proof(finance, other, b"<html>")) == (415, "UNSUPPORTED_MEDIA_TYPE")


async def test_a_proof_of_the_company_is_for_company_roles(
    harness: Harness, person: People, finance: Member, treasurer: Member, admin_db: asyncpg.Connection
) -> None:
    cost = (await recorded(treasurer, wib(harness), business_unit_id=None))["id"]
    proof = (await send_proof(treasurer, cost)).json()["id"]
    await scanned_clean(admin_db, proof)
    clients = await person(
        "clients",
        ("finance", "CLIENT_SERVICES"),
        ("administrator", "CLIENT_SERVICES"),
        unit="CLIENT_SERVICES",
    )
    for who in (finance, clients):
        assert error_of(await send_proof(who, cost)) == (404, "NOT_FOUND")
        url = f"{EXPENSES}/{cost}/proofs/{proof}/download-url"
        assert error_of(await who.client.post(url)) == (404, "NOT_FOUND")
    around = await clients.client.post(f"/api/v1/client-document-files/{proof}/download-url")
    assert error_of(around) == (404, "NOT_FOUND")
    assert (await treasurer.client.post(f"{EXPENSES}/{cost}/proofs/{proof}/download-url")).status_code == 200


async def test_who_reads_a_cost_adds_no_proof(harness: Harness, person: People, finance: Member) -> None:
    cost = (await recorded(finance, wib(harness)))["id"]
    auditor = await person("auditor", ("viewer_auditor", "KOPI_RETAIL"))
    assert error_of(await send_proof(auditor, cost)) == (403, "PERMISSION_DENIED")


# ---------------------------------------------------------------------- costs of campaigns
async def test_a_campaign_is_no_way_around_the_limit(
    harness: Harness, person: People, owner: Member, finance: Member
) -> None:
    today = wib(harness)
    marketer = await person("marketer", ("marketing_operator", "KOPI_RETAIL"))
    campaign = (await plan(marketer, today)).json()["id"]
    small = await spend(marketer, campaign, today, amount="1500000")
    assert (small.status_code, small.json()["status"]) == (201, "BOOKED")
    large = await spend(marketer, campaign, today, amount="600000")  # together more than the limit
    assert (large.status_code, large.json()["status"]) == (201, "WAITING")
    seen = (await marketer.client.get(f"{CAMPAIGNS}/{campaign}/costs")).json()
    assert (seen["spent"], seen["waiting"]) == ("1500000", "600000")
    assert (await marketer.client.get(f"{CAMPAIGNS}/{campaign}")).json()["spent"] == "1500000"
    [row] = [row for row in (await listed(finance))["items"] if row["id"] == large.json()["id"]]
    assert row["campaign"] == {"id": campaign, "name": "Promo kemarau"}
    assert (await move(owner, large.json()["id"], "approve")).status_code == 200
    assert (await marketer.client.get(f"{CAMPAIGNS}/{campaign}")).json()["spent"] == "2100000"
    assert error_of(await reverse(marketer, large.json()["id"])) == (403, "PERMISSION_DENIED")
    assert (await reverse(marketer, small.json()["id"])).status_code == 200
    # What waits, its writer takes off the table where it was written.
    third = (await spend(marketer, campaign, today, amount="2500000")).json()["id"]
    assert error_of(await reverse(marketer, third)) == (409, "INVALID_EXPENSE_TRANSITION")
    away = await marketer.client.post(f"/api/v1/marketing/costs/{third}/withdraw")
    assert (away.status_code, away.json()["status"]) == (200, "WITHDRAWN")
    assert (await marketer.client.get(f"{CAMPAIGNS}/{campaign}/costs")).json()["waiting"] == "0"


async def test_neither_are_several_campaigns(harness: Harness, person: People, finance: Member) -> None:
    today = wib(harness)
    marketer = await person("marketer", ("marketing_operator", "KOPI_RETAIL"))
    first, second = [(await plan(marketer, today)).json()["id"] for _ in range(2)]
    assert (await spend(finance, first, today, amount="1500000")).json()["status"] == "BOOKED"
    other = await spend(finance, second, today, amount="600000")
    assert (other.status_code, other.json()["status"]) == (201, "WAITING")


async def test_a_campaign_cost_does_not_slip_into_a_locked_month(
    harness: Harness, person: People, owner: Member
) -> None:
    today, before = wib(harness), last_month(harness)
    marketer = await person("marketer", ("marketing_operator", "KOPI_RETAIL"))
    campaign = (await plan(marketer, today)).json()["id"]
    kept = (await spend(marketer, campaign, before)).json()["id"]
    assert (await lock(owner, before)).status_code == 200
    assert error_of(await spend(marketer, campaign, before)) == (409, "MONTH_LOCKED")
    assert (await reverse(marketer, kept)).status_code == 200
    assert (await marketer.client.get(f"{CAMPAIGNS}/{campaign}")).json()["spent"] == "0"
