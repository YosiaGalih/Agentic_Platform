"""The Owner's month over three units (docs/phase-6/DESIGN.md section 5.3; IMPLEMENTATION_PLAN.md Task 9):
every figure is the one of the unit's own report, nothing is added up across units, and what is compared with
what depends on the unit."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import JAKARTA

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    record_spend,
    run_detail,
    signed_in,
    start_run,
)
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    accepted_project,
    create_client,
    ready_unit,
    seed_invoice,
    seed_payment,
    seed_refund,
)
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    botol,
    confirmed,
    create_order,
    fulfil,
    key,
    order_body,
    pay,
    sale_menu,
    susu,
)
from tests.support.royalties import IMPORTS, accepted, csv_file, line, posted
from tests.support.stock import AGENT_IDEA
from tests.support.video import insert_video_spend

OVERVIEW = "/api/v1/insights/overview"
# The month after the one the tests run in: every date below exists and only the tests put rows in it.
_NOW = datetime.now(UTC).astimezone(JAKARTA).date()
THIS_MONTH = (_NOW.replace(day=1) + timedelta(days=32)).replace(day=1)
LAST_DAY = THIS_MONTH - timedelta(days=1)  # of last month
LAST_MONTH = LAST_DAY.replace(day=1)


def in_month(month: date, day: int) -> date:
    return month.replace(day=day)


def label(month: date) -> str:
    return f"{month:%Y-%m}"


def set_day(harness: Harness, day: date, hour: int = 12) -> None:
    """It is ``day`` in Jakarta for the application."""
    harness.clock.offset = datetime.combine(day, time(hour), JAKARTA) - datetime.now(UTC)


async def fresh(harness: Harness, who: Member) -> Member:
    client = harness.client()
    await login(harness, client, who.user)
    return Member(who.user, client, who.unit)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


async def overview(who: Member, month: date | None = None) -> dict[str, Any]:
    response = await who.client.get(OVERVIEW, params={} if month is None else {"month": label(month)})
    assert response.status_code == 200, response.text
    return dict(response.json())


async def kopi_period(who: Member, start: date, end: date) -> dict[str, Any]:
    response = await who.client.get(
        f"{KOPI}/reports/period",
        params={"business_unit_id": str(who.unit), "from": start.isoformat(), "to": end.isoformat()},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def close(who: Member, day: date, qris: str = "0") -> None:
    response = await who.client.post(
        f"{KOPI}/day-closes",
        json={
            "business_unit_id": str(who.unit),
            "business_date": day.isoformat(),
            "counted": {"cash": "0", "qris": qris, "transfer": "0"},
            "note": None,
        },
        headers=key(f"tutup-{day}"),
    )
    assert response.status_code == 201, response.text


# ---------------------------------------------------------------------- Kopi
async def test_kopi_is_compared_with_the_same_whole_days_of_the_month_before(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    set_day(harness, in_month(LAST_MONTH, 1))
    owner = await fresh(harness, owner)
    menu = await sale_menu(owner, owner.unit, admin_db)
    sold = [
        (in_month(LAST_MONTH, 10), botol(menu), "85000"),
        (in_month(LAST_MONTH, 20), botol(menu), "85000"),  # after the 14th: not compared
        (in_month(THIS_MONTH, 10), botol(menu), "85000"),
        (in_month(THIS_MONTH, 14), susu(menu, 1, "REGULER", "PANAS", "SAPI"), "25000"),
        (in_month(THIS_MONTH, 15), botol(menu), "85000"),  # today: still running
    ]
    for day, what, total in sold:
        set_day(harness, day)
        owner = await fresh(harness, owner)
        order = await create_order(owner.client, order_body(owner.unit, menu.langsung, what))
        order = await confirmed(owner.client, order, total, f"pesanan-{day}")
        if day == in_month(THIS_MONTH, 10):
            await pay(owner.client, order, "QRIS", total, f"pesanan-{day}")
            await fulfil(owner.client, order)
            await close(owner, day, qris=total)

    kopi = (await overview(owner))["kopi"]

    own = await kopi_period(owner, THIS_MONTH, in_month(THIS_MONTH, 14))
    before = await kopi_period(owner, LAST_MONTH, in_month(LAST_MONTH, 14))
    assert kopi == {
        "business_unit_id": str(owner.unit),
        "from": THIS_MONTH.isoformat(),
        "to": in_month(THIS_MONTH, 14).isoformat(),
        "summary": own["summary"],
        "open_days": 1,  # the 14th; the 10th is closed
        "running": False,
        "previous": {
            "from": LAST_MONTH.isoformat(),
            "to": in_month(LAST_MONTH, 14).isoformat(),
            "net": before["summary"]["net"],
        },
        "change_percent": 29,  # 110,000 against 85,000
        "caveat": own["caveat"],
    }
    assert (own["summary"]["net"], before["summary"]["net"]) == ("110000", "85000")

    # A past month is shown in full, against the whole month before it.
    past = (await overview(owner, LAST_MONTH))["kopi"]
    assert (past["from"], past["to"]) == (
        LAST_MONTH.isoformat(),
        str(LAST_DAY),
    )
    assert (past["summary"]["net"], past["previous"]["net"], past["change_percent"]) == ("170000", "0", None)


async def test_today_counts_once_it_is_closed(harness: Harness, owner: Member) -> None:
    today = in_month(THIS_MONTH, 15)
    set_day(harness, today)
    owner = await fresh(harness, owner)
    assert (await overview(owner))["kopi"]["to"] == in_month(THIS_MONTH, 14).isoformat()

    await close(owner, today)

    assert (await overview(owner))["kopi"]["to"] == today.isoformat()


async def test_the_first_day_of_a_month_is_shown_as_running_without_a_comparison(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    set_day(harness, THIS_MONTH)
    owner = await fresh(harness, owner)
    menu = await sale_menu(owner, owner.unit, admin_db)
    order = await create_order(owner.client, order_body(owner.unit, menu.langsung, botol(menu)))
    order = await confirmed(owner.client, order, "85000", "pesanan-pertama")

    kopi = (await overview(owner))["kopi"]

    assert (kopi["from"], kopi["to"], kopi["running"]) == (str(THIS_MONTH), str(THIS_MONTH), True)
    assert (kopi["summary"]["net"], kopi["open_days"]) == ("85000", 1)
    assert (kopi["previous"], kopi["change_percent"]) == (None, None)

    await pay(owner.client, order, "QRIS", "85000", "pesanan-pertama")
    await fulfil(owner.client, order)
    await close(owner, THIS_MONTH, qris="85000")
    kopi = (await overview(owner))["kopi"]
    assert (kopi["to"], kopi["running"], kopi["open_days"]) == (str(THIS_MONTH), False, 0)
    assert kopi["previous"] == {"from": str(LAST_MONTH), "to": str(LAST_MONTH), "net": "0"}

    # Before the cut-off hour the shop is still in the month before; the calendar is not.
    set_day(harness, THIS_MONTH, hour=2)
    owner = await fresh(harness, owner)
    night = await overview(owner)
    assert (night["month"], night["kopi"]) == (label(THIS_MONTH), None)
    assert night["clients"]["to"] == THIS_MONTH.isoformat()


# ---------------------------------------------------------------------- clients
async def test_client_money_is_the_cash_flow_report_and_receivables_are_todays(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")
    await ready_unit(owner)
    quote, project = await accepted_project(
        harness, owner, owner, await create_client(owner.client, owner.unit)
    )
    by = {"recorded_by": owner.user.id, "verified_by": owner.user.id}
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount="5000000", issued_by=owner.user.id)
    final = await seed_invoice(admin_db, quote["id"], kind="FINAL", amount="3000000", issued_by=owner.user.id)
    await seed_payment(admin_db, dp, cash="4000000", received_on=in_month(LAST_MONTH, 28), **by)
    await seed_payment(
        admin_db, dp, cash="980000", withholding="20000", received_on=in_month(THIS_MONTH, 3), **by
    )
    await seed_payment(admin_db, final, cash="1", status="PENDING_VERIFICATION", recorded_by=owner.user.id)
    await seed_refund(
        admin_db,
        project["id"],
        amount="100000",
        status="COMPLETED",
        requested_by=owner.user.id,
        decided_by=owner.user.id,
        paid_on=in_month(THIS_MONTH, 4),
    )
    today = in_month(THIS_MONTH, 15)
    set_day(harness, today)
    owner = await fresh(harness, owner)

    clients = (await overview(owner))["clients"]

    reports = "/api/v1/client-reports"
    unit = {"business_unit_id": str(owner.unit)}
    flow = await owner.client.get(
        f"{reports}/cash-flow", params=unit | {"from": label(LAST_MONTH), "to": label(THIS_MONTH)}
    )
    owed = await owner.client.get(f"{reports}/receivables", params=unit)
    before, now = flow.json()["rows"]
    keys = ("month", "cash_in", "withholding", "refunds", "net")
    assert clients == {
        "business_unit_id": str(owner.unit),
        "to": today.isoformat(),
        "current": {name: now[name] for name in keys},
        "previous": {name: before[name] for name in keys},
        "receivables": owed.json()["totals"]["ALL"],
        "receivables_as_of": today.isoformat(),
    }
    assert (clients["current"]["cash_in"], clients["current"]["net"]) == ("980000", "880000")
    assert (clients["previous"]["cash_in"], clients["receivables"]) == ("4000000", "3000000")

    # A past month: its own money, and still today's receivables.
    past = (await overview(owner, LAST_MONTH))["clients"]
    assert (past["to"], past["current"]["cash_in"]) == (
        str(LAST_DAY),
        "4000000",
    )
    assert (past["receivables"], past["receivables_as_of"]) == ("3000000", today.isoformat())


# ---------------------------------------------------------------------- stock
async def test_royalties_stay_apart_per_currency_and_name_the_last_import(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "STOCK_VIDEO")
    await accepted(owner, owner, admin_db, "A1")
    assert (await overview(owner))["stock"]["last_posted_at"] is None
    first = await posted(
        owner,
        finance,
        csv_file(
            line(date=in_month(LAST_MONTH, 9).isoformat(), gross="9.00", tax="2.00", net="7.00"),
            line(date=in_month(THIS_MONTH, 2).isoformat(), gross="5.00", tax="1.00", net="4.00", ref="a"),
            line(date=str(in_month(THIS_MONTH, 3)), gross="", tax="", net="50000", currency="IDR", ref="b"),
        ),
    )
    later = await posted(owner, finance, csv_file(line(date=str(LAST_DAY), net="1.00", ref="c")))
    assert (await overview(owner))["stock"]["last_posted_at"] == later["approved_at"]
    voided = await finance.client.post(
        f"{IMPORTS}/{later['id']}/void", json={"reason": "Salah unggah berkas"}
    )
    assert voided.status_code == 200, voided.text
    set_day(harness, in_month(THIS_MONTH, 15))
    owner = await fresh(harness, owner)

    stock = (await overview(owner))["stock"]

    report = await owner.client.get(
        "/api/v1/stock/reports/performance",
        params={
            "business_unit_id": str(owner.unit),
            "from": label(LAST_MONTH),
            "to": label(THIS_MONTH),
            "group_by": "month",
        },
    )
    keys = ("currency", "gross", "withholding", "net", "units")

    def of(month: date) -> list[dict[str, Any]]:
        rows = [row for row in report.json()["rows"] if row["key"] == label(month)]
        return [{name: row[name] for name in keys} for row in rows]

    assert stock == {
        "business_unit_id": str(owner.unit),
        "current": of(THIS_MONTH),
        "previous": of(LAST_MONTH),
        "previous_month": label(LAST_MONTH),
        "last_posted_at": first["approved_at"],
    }
    assert [(row["currency"], row["net"]) for row in stock["current"]] == [
        ("IDR", "50000.0000"),
        ("USD", "4.0000"),
    ]
    assert [(row["currency"], row["net"]) for row in stock["previous"]] == [("USD", "7.0000")]


# ---------------------------------------------------------------------- AI
async def seed_eval_spend(admin_db: asyncpg.Connection, owner: Member, amount: Decimal) -> None:
    """A settled model call of an evaluation today."""
    eval_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.agent_eval_runs (id, status, provider, model_id, effort, max_cost_usd, "
        "planned_calls, started_by, step_up_at, idempotency_key, request_fingerprint, created_at) "
        "VALUES ($1, 'QUEUED', 'scripted', 'scripted-planner-v1', 'medium', 1, 1, $2, now(), $3, $4, now())",
        eval_id,
        owner.user.id,
        f"eval-{eval_id}",
        "a" * 64,
    )
    await admin_db.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, eval_run_id, agent_key, requested_by, "
        "model_alias, status, reserved_usd, cost_usd, created_at, settled_at) "
        "VALUES (gen_random_uuid(), $1, $2, 'orchestrator', $3, 'planner', 'SETTLED', $4, $4, now(), now())",
        owner.unit,
        eval_id,
        owner.user.id,
        amount,
    )


async def test_ai_cost_counts_the_month_and_keeps_evaluations_and_videos_apart(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    task = await create_task(owner.client, owner.unit, "Ringkasan hari ini")
    run = await start_run(owner.client, task["id"])
    assert run.status_code == 202, run.text
    spend = {"run_id": run.json()["id"], "business_unit_id": owner.unit, "user_id": owner.user.id}
    await record_spend(admin_db, amount=Decimal("1.25"), **spend)
    await record_spend(admin_db, amount=Decimal("0.50"), **spend)
    await seed_eval_spend(admin_db, owner, Decimal("0.40"))
    await insert_video_spend(admin_db, business_units["STOCK_VIDEO"], owner.user.id, Decimal("3.77"))

    ai = (await overview(owner))["ai"]
    spent = [ai.pop(name) for name in ("runs_usd", "evals_usd", "videos_usd")]
    assert spent == ["1.75000000", "0.40000000", "3.77000000"]
    assert ai == {
        "drafts_days": 30,
        "drafts_rated": 0,
        "drafts_used": 0,
        "drafts_used_percent": None,
    }
    set_day(harness, THIS_MONTH, hour=1)
    owner = await fresh(harness, owner)
    assert Decimal((await overview(owner))["ai"]["runs_usd"]) == 0
    assert Decimal((await overview(owner, LAST_MONTH))["ai"]["runs_usd"]) == Decimal("1.75")


async def test_used_drafts_are_those_of_the_last_thirty_days_of_every_kind(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")

    async def rated(*verdicts: bool | None) -> None:
        task = await create_task(owner.client, owner.unit, "Ide klip musim hujan")
        run = await start_run(owner.client, task["id"])
        assert run.status_code == 202, run.text
        ideas = [
            ("create_stock_idea_draft", AGENT_IDEA | {"title": f"Hujan {n}"}) for n in range(len(verdicts))
        ]
        await drain(make_worker(harness, FakeProvider(plan(*ideas))))
        run_id = run.json()["id"]
        for step, used in zip((await run_detail(owner.client, run_id))["steps"], verdicts, strict=True):
            if used is not None:
                body = {"verdict": "USED", "expected_version": 0}
                if not used:
                    body |= {"verdict": "NOT_USED", "reason": "INACCURATE"}
                path = f"/api/v1/agent-runs/{run_id}/steps/{step['id']}/feedback"
                assert (await owner.client.put(path, json=body)).status_code == 200

    await rated(False, False)
    harness.clock.offset += timedelta(days=45)
    owner = await fresh(harness, owner)
    await rated(True, True, False, None)

    ai = (await overview(owner))["ai"]

    assert {name: ai[name] for name in ai if name.startswith("drafts")} == {
        "drafts_days": 30,
        "drafts_rated": 3,
        "drafts_used": 2,
        "drafts_used_percent": 67,
    }


# ---------------------------------------------------------------------- the page as a whole
@pytest.mark.usefixtures("midday")
async def test_an_empty_business_shows_zeros_and_no_total_over_the_units(owner: Member) -> None:
    body = await overview(owner)
    assert set(body) == {"month", "kopi", "clients", "stock", "ai"}
    assert (body["kopi"]["summary"]["order_count"], body["kopi"]["summary"]["net"]) == (0, "0")
    assert (body["kopi"]["open_days"], body["kopi"]["change_percent"]) == (0, None)
    assert (body["clients"]["current"]["cash_in"], body["clients"]["receivables"]) == ("0", "0")
    assert (body["stock"]["current"], body["stock"]["previous"], body["stock"]["last_posted_at"]) == (
        [],
        [],
        None,
    )
    # Plain digits, never "0E-8": the page shows what it cannot read as money as "no data".
    spent = [body["ai"][name] for name in ("runs_usd", "evals_usd", "videos_usd")]
    assert spent == ["0.00000000"] * 3


@pytest.mark.usefixtures("midday")
async def test_a_unit_that_is_switched_off_has_no_column(owner: Member, admin_db: asyncpg.Connection) -> None:
    await admin_db.execute("UPDATE app.business_units SET is_active = false WHERE code = 'STOCK_VIDEO'")
    try:
        body = await overview(owner)
        assert (body["stock"], body["kopi"] is None, body["clients"] is None) == (None, False, False)
    finally:
        await admin_db.execute("UPDATE app.business_units SET is_active = true WHERE code = 'STOCK_VIDEO'")


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "1999-12", "2026-12-01", ""])
async def test_a_month_is_a_real_month(owner: Member, month: str) -> None:
    response = await owner.client.get(OVERVIEW, params={"month": month})
    assert error_of(response) == (400, "VALIDATION_FAILED")


async def test_a_month_that_has_not_begun_is_refused(harness: Harness, owner: Member) -> None:
    set_day(harness, in_month(THIS_MONTH, 1), hour=0)
    owner = await fresh(harness, owner)
    assert (await overview(owner, THIS_MONTH))["month"] == label(THIS_MONTH)
    after = (THIS_MONTH + timedelta(days=32)).replace(day=1)
    response = await owner.client.get(OVERVIEW, params={"month": label(after)})
    assert (response.status_code, field_errors(response)) == (400, [("month", "in_future")])


@pytest.mark.parametrize(
    ("role", "unit"),
    [
        ("finance", "KOPI_RETAIL"),
        ("administrator", None),
        ("sales_cs", "CLIENT_SERVICES"),
        ("viewer_auditor", None),
    ],
)
async def test_only_the_owner_sees_the_three_units_together(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, role: str, unit: str | None
) -> None:
    user, http = await signed_in(harness, seed_user, "orang", (role, unit))
    response = await http.get(OVERVIEW)
    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, user.id) == (
        "permission_denied",
        "insights.overview.read",
        "insights.read",
    )
