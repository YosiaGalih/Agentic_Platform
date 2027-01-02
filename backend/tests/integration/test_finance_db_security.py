"""Database-level defences of the finance module (docs/phase-9/DESIGN.md sections 4 and 8), as the real roles.

* A cost belongs to a unit, or to the whole company ("Bersama"): the latter only for a session that sees every
  active unit.
* A cost is added and never changed. What may move: a waiting one is decided once, a bill is paid once.
* More than the limit waits, for every writer.
* A locked month takes no cost and no payment dated in it, for every role; it is locked when nothing in it
  waits, and never opened again.
* A proof belongs to its cost, and its file is one that was sent in for costs.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import date, timedelta

import asyncpg
import pytest

from tests.conftest import TestDatabase
from tests.integration.test_publications_db_security import change
from tests.integration.test_video_db_security import CheckFailed, Denied, Duplicate, _connected
from tests.integration.test_video_finals_db_security import owner, roles  # noqa: F401
from tests.support.campaigns import insert_campaign
from tests.support.finance import (
    BILL,
    DECEMBER,
    LIMIT,
    NOVEMBER,
    WAITING,
    insert_cost,
    insert_event,
    insert_lock,
    insert_proof,
    link_proof,
)
from tests.support.video import DAY, insert_row

TABLES = ("expenses", "expense_events", "expense_files", "finance_period_locks")

type Roles = dict[str, asyncpg.Connection]


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


# ------------------------------------------------------------------ who reaches it
async def test_only_the_api_touches_the_money_of_the_company(
    roles: Roles,  # noqa: F811
) -> None:
    for role in ("agent", "media"):
        for table in TABLES:
            with pytest.raises(Denied):
                await roles[role].execute(f"SELECT * FROM app.{table}")
    for column in ("payee", "note"):  # names of people and what was bought: not for a reminder
        with pytest.raises(Denied):
            await roles["scheduler"].execute(f"SELECT {column} FROM app.expenses")
    for table in ("expense_events", "expense_files"):
        with pytest.raises(Denied):
            await roles["scheduler"].execute(f"SELECT * FROM app.{table}")


async def test_a_shared_cost_is_for_who_sees_every_unit(
    test_database: TestDatabase,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,  # noqa: F811
) -> None:
    kopi, clients, stock = (business_units[c] for c in ("KOPI_RETAIL", "CLIENT_SERVICES", "STOCK_VIDEO"))
    shared = await insert_cost(admin_db, None, owner, **WAITING)
    await change(admin_db, "expenses", shared, status="BOOKED", version=2)
    await insert_event(admin_db, None, owner, shared, "APPROVED", own_request=True)
    file = await insert_proof(admin_db, clients, owner)
    await link_proof(admin_db, None, owner, shared, file)
    own = await insert_cost(admin_db, kopi, owner)
    tables = ("expenses", "expense_events", "expense_files")

    async def seen(*units: uuid.UUID) -> list[int]:
        async with _connected(test_database.app_url, *units) as session:
            return [
                await session.fetchval(f"SELECT count(*) FROM app.{t} WHERE business_unit_id IS NULL")
                for t in tables
            ]

    assert await seen(kopi, clients, stock) == [1, 1, 1]
    assert await seen(kopi, clients) == [0, 0, 0]
    assert await seen() == [0, 0, 0]
    async with _connected(test_database.app_url, kopi, clients) as session:
        assert await session.fetchval("SELECT id FROM app.expenses") == own
        with pytest.raises(Denied):
            await insert_cost(session, None, owner)
        with pytest.raises(Denied):
            await insert_cost(session, stock, owner)
    try:  # the units outlive a test
        await admin_db.execute("UPDATE app.business_units SET is_active = false WHERE id = $1", stock)
        assert await seen(kopi, clients) == [1, 1, 1]  # a unit that is closed is nobody's any more
        await admin_db.execute("UPDATE app.business_units SET is_active = false")
        assert await seen(kopi, clients, stock) == [0, 0, 0]
    finally:
        await admin_db.execute("UPDATE app.business_units SET is_active = true")


# ------------------------------------------------------------------ what a cost is
async def test_what_was_put_off_about_the_company_is_for_who_sees_every_unit(
    test_database: TestDatabase,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,  # noqa: F811
) -> None:
    kopi, clients, stock = (business_units[c] for c in ("KOPI_RETAIL", "CLIENT_SERVICES", "STOCK_VIDEO"))
    put_off = {
        "rule": "FINANCE_BILL_DUE",
        "kind": "SNOOZE",
        "until_at": DAY + timedelta(days=7),
        "dismissed_by": owner,
    }

    async def add(session: asyncpg.Connection) -> None:
        row = {"id": uuid.uuid4(), "business_unit_id": None, "subject_id": "x", "created_at": DAY, **put_off}
        await insert_row(session, "insight_dismissals", row)

    await add(admin_db)
    count = "SELECT count(*) FROM app.insight_dismissals"
    async with _connected(test_database.app_url, kopi, clients) as session:
        assert await session.fetchval(count) == 0
        with pytest.raises(Denied):
            await add(session)
    async with _connected(test_database.app_url, kopi, clients, stock) as session:
        await add(session)
        assert await session.fetchval(count) == 2


async def test_a_cost_says_where_it_belongs_and_when_it_was_or_will_be_paid(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    await insert_cost(api, unit, owner)
    await insert_cost(api, None, owner, **BILL)
    campaign = await insert_campaign(api, unit, owner)
    await insert_cost(api, unit, owner, campaign_id=campaign, kind="BAHAN", payee=None, payment_method=None)
    for wrong in (
        {"kind": "MAKAN"},
        {"kind": "BAHAN"},  # what the shop buys is a receipt of goods, not a cost
        {"paid_on": None},  # neither paid nor due
        {"payment_method": "CEK"},
        BILL | {"payment_method": "TUNAI"},
        {"payee": " "},
        {"amount": 0},
        {"amount": -5},
        {"status": "DECLINED"},
        {"currency_code": "USD"},
        {"version": 2},
    ):
        with pytest.raises(CheckFailed):
            await insert_cost(api, unit, owner, **wrong)
    with pytest.raises(CheckFailed):  # a campaign has a unit
        await insert_cost(api, None, owner, campaign_id=campaign)


async def test_more_than_the_limit_waits_for_every_writer(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    campaign = await insert_campaign(roles["superuser"], unit, owner)
    for role in ("api", "superuser"):
        await insert_cost(roles[role], unit, owner, amount=LIMIT)
        await insert_cost(roles[role], unit, owner, **WAITING)
        for wrong in (
            {"amount": LIMIT + 1},
            {"amount": LIMIT + 1, "campaign_id": campaign, "kind": "IKLAN"},
            {"amount": LIMIT + 1, "status": "BOOKED", "approval_required": True},  # nobody approved it
            {"status": "WAITING"},
        ):
            with pytest.raises(CheckFailed):
                await insert_cost(roles[role], unit, owner, **wrong)
    # A smaller one may wait as well: several to the same person on one day (docs/phase-9/BUILD_RULINGS.md).
    await insert_cost(roles["api"], unit, owner, status="WAITING", approval_required=True)


# ------------------------------------------------------------------ what may move
@pytest.mark.parametrize("decision", ["BOOKED", "DECLINED", "WITHDRAWN"])
async def test_a_waiting_cost_is_decided_once(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    decision: str,
) -> None:
    api = roles["api"]
    cost = await insert_cost(api, unit, owner, **WAITING)
    for role in ("api", "superuser"):
        for wrong in (
            {"status": decision},  # without counting the version
            {"status": decision, "version": 2, "payment_method": "TUNAI"},
            {"version": 2},
            {"paid_on": date(2026, 12, 6), "version": 2},
        ):
            with pytest.raises(Denied):
                await change(roles[role], "expenses", cost, **wrong)
    await change(api, "expenses", cost, status=decision, version=2)
    for again in ("WAITING", "BOOKED", "DECLINED", "WITHDRAWN"):
        for role in ("api", "superuser"):
            with pytest.raises(Denied):
                await change(roles[role], "expenses", cost, status=again, version=3)


async def test_a_bill_is_paid_once_and_nothing_else_of_a_cost_changes(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    paid = {"paid_on": date(2026, 12, 18), "payment_method": "QRIS"}
    waiting = await insert_cost(api, unit, owner, **WAITING | BILL)
    with pytest.raises(Denied):  # nobody agreed to it yet
        await change(api, "expenses", waiting, **paid, version=2)
    back = await insert_cost(api, unit, owner, **BILL)
    await insert_cost(api, unit, owner, **BILL, reverses_id=back, amount=-1_500_000, note="Dobel")
    with pytest.raises(Denied):  # it was taken back
        await change(api, "expenses", back, **paid, version=2)
    bill = await insert_cost(api, unit, owner, **BILL)
    for values in (
        {"amount": 1},
        {"due_on": date(2027, 1, 1)},
        {"kind": "GAJI"},
        {"payee": "Lain"},
        {"note": "x"},
    ):
        for role in ("api", "superuser"):
            with pytest.raises(Denied):
                await change(roles[role], "expenses", bill, **values)
    await change(api, "expenses", bill, **paid, version=2)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "expenses", bill, paid_on=date(2026, 12, 19), version=3)
        with pytest.raises(Denied):
            await change(roles[role], "expenses", bill, paid_on=None, payment_method=None, version=3)
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.expenses WHERE id = $1", bill)


async def test_only_a_booked_cost_is_taken_back_once_by_its_mirror(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    mirror = {"amount": -1_500_000, "note": "Salah unit"}
    cost = await insert_cost(api, None, owner)
    for wrong in (
        {"note": None},
        {"spent_on": date(2026, 12, 6)},  # the month is open: the mirror stands on the day of the cost
        {"paid_on": date(2026, 12, 6)},
        BILL,
        {"payee": "Orang lain"},
        {"kind": "GAJI"},
        {"status": "WAITING", "approval_required": True},
    ):
        with pytest.raises(CheckFailed):
            await insert_cost(api, None, owner, **mirror | {"reverses_id": cost} | wrong)
    with pytest.raises(CheckFailed):  # a cost of the company is not taken back in a unit
        await insert_cost(api, unit, owner, **mirror, reverses_id=cost)
    await insert_cost(api, None, owner, **mirror, reverses_id=cost)
    with pytest.raises(Duplicate):
        await insert_cost(api, None, owner, **mirror, reverses_id=cost)
    waiting = await insert_cost(api, unit, owner, status="WAITING", approval_required=True)
    with pytest.raises(CheckFailed):  # it is withdrawn instead
        await insert_cost(api, unit, owner, **mirror, reverses_id=waiting)


async def test_what_happened_to_a_cost_is_written_down_as_it_happened(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    business_units: dict[str, uuid.UUID],
) -> None:
    api = roles["api"]
    other = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, created_at, updated_at) "
        "VALUES ($1, 'lain@kbt.test', 'Lain', 'INVITED', 'https://idp', now(), now())",
        other,
    )
    cost = await insert_cost(api, unit, owner, **WAITING)
    with pytest.raises(CheckFailed):  # it still waits
        await insert_event(api, unit, other, cost, "APPROVED")
    await change(api, "expenses", cost, status="BOOKED", version=2)
    for actor, kind, wrong in (
        (owner, "APPROVED", {}),  # their own, and not said so
        (other, "APPROVED", {"own_request": True}),
        (other, "APPROVED", {"step_up_at": None}),
        (other, "APPROVED", {"business_unit_id": business_units["STOCK_VIDEO"]}),
        (other, "DECLINED", {}),
        (other, "PAID", {"own_request": False}),
        (other, "LOST", {}),
    ):
        with pytest.raises(CheckFailed):
            await insert_event(api, unit, actor, cost, kind, **wrong)
    await insert_event(api, unit, other, cost, "APPROVED")
    with pytest.raises(Duplicate):
        await insert_event(api, unit, other, cost, "APPROVED")
    await insert_event(api, unit, owner, cost, "PAID")
    for role in ("api", "superuser"):
        for statement in ("UPDATE app.expense_events SET note = 'x'", "DELETE FROM app.expense_events"):
            with pytest.raises(Denied):
                await roles[role].execute(statement)


# ------------------------------------------------------------------ months
async def test_a_locked_month_takes_nothing_dated_in_it_and_never_opens_again(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    november = {"spent_on": date(2026, 11, 30), "paid_on": date(2026, 11, 30)}
    before = await insert_cost(api, unit, owner, **november)
    bill = await insert_cost(api, unit, owner, **BILL | {"spent_on": date(2026, 11, 30)})
    waiting = await insert_cost(api, None, owner, **WAITING | {"spent_on": date(2026, 11, 1)})
    with pytest.raises(CheckFailed):  # nobody decided about it yet
        await insert_lock(api, owner, NOVEMBER)
    await change(api, "expenses", waiting, status="WITHDRAWN", version=2)
    with pytest.raises(CheckFailed):
        await insert_lock(api, owner, date(2026, 11, 2))
    await insert_lock(api, owner, NOVEMBER)
    with pytest.raises(Duplicate):
        await insert_lock(api, owner, NOVEMBER)
    for role in ("api", "superuser"):
        for dates in (november, {"spent_on": date(2026, 11, 1)}, {"paid_on": date(2026, 11, 30)}):
            with pytest.raises(CheckFailed):
                await insert_cost(roles[role], unit, owner, **dates)
        with pytest.raises(CheckFailed):
            await change(
                roles[role], "expenses", bill, paid_on=date(2026, 11, 30), payment_method="TUNAI", version=2
            )
        for statement in (
            "DELETE FROM app.finance_period_locks",
            "UPDATE app.finance_period_locks SET month = '2026-10-01'",
        ):
            with pytest.raises(Denied):
                await roles[role].execute(statement)
    # The bill of November is paid in December; the wrong cost of November is taken back in December.
    await change(api, "expenses", bill, paid_on=date(2026, 12, 2), payment_method="TUNAI", version=2)
    mirror = {"reverses_id": before, "amount": -1_500_000, "note": "Salah catat"}
    with pytest.raises(CheckFailed):
        await insert_cost(api, unit, owner, **mirror, **november)
    await insert_cost(api, unit, owner, **mirror)
    assert await api.fetchval("SELECT count(*) FROM app.finance_period_locks") == 1


async def test_only_who_sees_every_unit_locks_a_month_and_everybody_may_know_it(
    test_database: TestDatabase,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    roles: Roles,  # noqa: F811
) -> None:
    async with _connected(test_database.app_url, unit) as session:
        with pytest.raises(Denied):
            await insert_lock(session, owner, NOVEMBER)
        await insert_lock(roles["api"], owner, NOVEMBER)
        assert await session.fetchval("SELECT month FROM app.finance_period_locks") == NOVEMBER


async def test_a_month_is_locked_after_the_costs_that_were_on_their_way(
    test_database: TestDatabase,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    """The lock waits for a cost that is being written, and then sees it."""
    units = tuple(business_units.values())
    async with (
        _connected(test_database.app_url, *units) as writer,
        _connected(test_database.app_url, *units) as locker,
    ):
        cost = writer.transaction()
        await cost.start()
        await insert_cost(writer, unit, owner, **WAITING)
        locking = asyncio.create_task(insert_lock(locker, owner, DECEMBER))
        await asyncio.sleep(0.3)
        assert not locking.done()
        await cost.commit()
        with pytest.raises(CheckFailed):
            await locking


# ------------------------------------------------------------------ proofs
async def test_a_proof_is_a_file_sent_in_for_costs_of_the_same_unit(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    business_units: dict[str, uuid.UUID],
) -> None:
    api = roles["api"]
    clients = business_units["CLIENT_SERVICES"]
    cost, shared = await insert_cost(api, unit, owner), await insert_cost(api, None, owner)
    file = await insert_proof(api, unit, owner)

    async def refused(of: uuid.UUID, of_unit: uuid.UUID | None, candidate: uuid.UUID) -> None:
        with pytest.raises(CheckFailed):
            await link_proof(api, of_unit, owner, of, candidate)

    await refused(cost, unit, await insert_proof(api, clients, owner))
    await refused(cost, unit, await insert_proof(api, unit, owner, "PAYMENT_PROOF"))
    await refused(shared, None, file)  # one of the company is filed under Client Services
    await refused(cost, None, file)
    await link_proof(api, unit, owner, cost, file)
    await link_proof(api, None, owner, shared, await insert_proof(api, clients, owner))
    with pytest.raises(Duplicate):
        await link_proof(api, unit, owner, await insert_cost(api, unit, owner), file)
    for role in ("api", "superuser"):
        for statement in ("UPDATE app.expense_files SET file_id = file_id", "DELETE FROM app.expense_files"):
            with pytest.raises(Denied):
                await roles[role].execute(statement)


async def test_the_media_worker_takes_a_proof_of_a_cost_like_any_other(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    content = b"0123456789"
    digest = hashlib.sha256(content).hexdigest()
    file = await insert_proof(roles["api"], unit, owner, sha256=digest, size_bytes=len(content))
    upload = {"file_id": file, "business_unit_id": unit, "content": content, "created_at": DAY}
    await insert_row(roles["api"], "client_document_uploads", upload)
    await roles["media"].execute(
        "UPDATE app.client_document_files SET scan_status = 'CLEAN', scanned_at = now() WHERE id = $1", file
    )
