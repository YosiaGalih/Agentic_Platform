"""What people ask about their own data (docs/phase-10/DESIGN.md section 4): only the Owner answers, nothing
happens before somebody recognised the person, the copy holds what is kept and nothing of anybody else, and
an erasure leaves no name behind where the system itself had written it."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.identity.policy import ROLES, RoleCode
from app.domains.privacy.erasure import erase_person
from app.domains.privacy.people import PersonKind
from app.domains.privacy.reapply import ErasedLine, reapply
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import Harness, SeedUser, TestDatabase, cli_env
from tests.integration.test_agent_client_tools import INTAKE, linked_task, put_link, run_task
from tests.support.agents import FakeProvider, create_task, drain, make_worker, plan, start_run
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.cli import run_cli
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_project,
    audit_text,
    client_events,
    create_client,
    create_quote,
    quote_action,
    quote_content,
    ready_unit,
    seed_invoice,
    seed_payment,
    seed_refund,
    stale,
    submit_quote,
    video_ids,
)
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    SaleMenu,
    botol,
    confirmed,
    create_order,
    fulfil,
    kopi_unit,
    order_body,
    pay,
    sale_menu,
)

PRIVACY = "/api/v1/privacy"
REQUESTS = f"{PRIVACY}/requests"
CUSTOMERS = f"{KOPI}/customers"
ERASED_PEOPLE = Path(__file__).resolve().parents[3] / "scripts" / "erased-people.sql"


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return kopi_unit(business_units)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def kasir(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def rina(kasir: Member, unit: uuid.UUID) -> dict[str, Any]:
    return await _customer(kasir, unit, "Rina Wulandari", "0813-9876-5432")


async def _customer(who: Member, unit: uuid.UUID, name: str, phone: str | None = None) -> dict[str, Any]:
    response = await who.client.post(
        CUSTOMERS, json={"business_unit_id": str(unit), "name": name, "phone": phone}
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def body_of(person: dict[str, Any], kind: str, **changes: Any) -> dict[str, Any]:
    return {
        "person_kind": "CLIENT" if "display_name" in person else "KOPI_CUSTOMER",
        "person_id": person["id"],
        "kind": kind,
        "received_at": datetime.now(UTC).isoformat(),
        "received_via": "WHATSAPP",
        "identity_checked": True,
        **changes,
    }


async def ask(owner: Member, person: dict[str, Any], kind: str, **changes: Any) -> dict[str, Any]:
    response = await owner.client.post(REQUESTS, json=body_of(person, kind, **changes))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def step(http: httpx.AsyncClient, request: dict[str, Any], name: str, **body: Any) -> httpx.Response:
    return await http.post(
        f"{REQUESTS}/{request['id']}/{name}", json={"expected_version": request["version"], **body}
    )


def rows_of(response: httpx.Response) -> list[dict[str, str]]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def everything(rows: list[dict[str, str]]) -> str:
    return "\n".join(" | ".join(row.values()) for row in rows)


# ------------------------------------------------------------------ who
@pytest.mark.parametrize("role", sorted(code for code in ROLES if code != RoleCode.OWNER))
async def test_nobody_but_the_owner_sees_or_answers_a_request(
    role: str,
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    owner: Member,
    rina: dict[str, Any],
) -> None:
    other = await member(harness, seed_user, business_units, "lain", role, "KOPI_RETAIL")
    request = await ask(owner, rina, "HAPUS")
    one = f"{REQUESTS}/{request['id']}"
    refusals = [
        await other.client.get(f"{PRIVACY}/people", params={"q": "Rina"}),
        await other.client.get(f"{PRIVACY}/idle-customers"),
        await other.client.get(REQUESTS),
        await other.client.get(one),
        await other.client.post(REQUESTS, json=body_of(rina, "SALINAN")),
        await step(other.client, request, "identity"),
        await other.client.post(f"{one}/copy"),
        await step(other.client, request, "close", refusal="WITHDRAWN"),
        await step(other.client, request, "erase"),
    ]
    assert [error_of(refusal) for refusal in refusals] == [(403, "PERMISSION_DENIED")] * 9
    assert await last_denial(admin_db, other.user.id) == (
        "permission_denied",
        "privacy.request.erase",
        "privacy.manage",
    )
    assert await admin_db.fetchval("SELECT name FROM app.kopi_customers") == "Rina Wulandari"


# ------------------------------------------------------------------ recording
async def test_a_person_is_found_by_name_number_or_address(
    owner: Member, sales: Member, rina: dict[str, Any]
) -> None:
    client = await create_client(sales.client, sales.unit, contact_name="Rina Hartono")

    async def found(words: str) -> list[tuple[str, str]]:
        response = await owner.client.get(f"{PRIVACY}/people", params={"q": words})
        assert response.status_code == 200, response.text
        return [(person["kind"], person["id"]) for person in response.json()["items"]]

    both = [("KOPI_CUSTOMER", rina["id"]), ("CLIENT", client["id"])]
    assert await found("rina") == both
    assert await found("+62 813 9876 5432") == both[:1]
    assert await found("98765432") == both[:1]
    assert await found("rina@kopi") == both[1:]
    assert await found("100%") == []
    short = await owner.client.get(f"{PRIVACY}/people", params={"q": " r "})
    assert (short.status_code, field_errors(short)) == (400, [("q", "too_short")])


async def test_a_request_has_three_days(
    owner: Member, rina: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    received = datetime.now(UTC) - timedelta(hours=80)
    request = await ask(owner, rina, "SALINAN", received_at=received.isoformat(), received_via="DATANG")
    assert datetime.fromisoformat(request["due_at"]) == received + timedelta(hours=72)
    assert (request["status"], request["overdue"], request["received_via"]) == ("OPEN", True, "DATANG")
    assert request["person"]["name"] == "Rina Wulandari"
    later = await ask(owner, rina, "PERBAIKAN")
    assert later["overdue"] is False
    listed = (await owner.client.get(REQUESTS)).json()["items"]
    assert [row["id"] for row in listed] == [request["id"], later["id"]]
    assert (await owner.client.get(REQUESTS, params={"closed": True})).json()["items"] == []
    assert "Rina" not in await audit_text(admin_db)


async def test_a_request_that_cannot_be_is_refused(owner: Member, rina: dict[str, Any]) -> None:
    async def refused(**changes: Any) -> httpx.Response:
        return await owner.client.post(REQUESTS, json=body_of(rina, "SALINAN") | changes)

    now = datetime.now(UTC)
    future = await refused(received_at=(now + timedelta(hours=1)).isoformat())
    assert field_errors(future) == [("received_at", "future")]
    old = await refused(received_at=(now - timedelta(days=400)).isoformat())
    assert field_errors(old) == [("received_at", "too_early")]
    assert field_errors(await refused(person_id=str(uuid.uuid4()))) == [("person_id", "unknown")]
    assert field_errors(await refused(person_kind="CLIENT")) == [("person_id", "unknown")]
    assert (await refused(kind="LAINNYA")).status_code == 400
    assert (await refused(note="Rina minta dihapus")).status_code == 400
    await ask(owner, rina, "SALINAN")
    assert error_of(await refused()) == (409, "REQUEST_OPEN")


async def test_nothing_happens_before_the_person_was_recognised(owner: Member, rina: dict[str, Any]) -> None:
    copy = await ask(owner, rina, "SALINAN", identity_checked=False)
    erase = await ask(owner, rina, "HAPUS", identity_checked=False)
    assert copy["identity_checked_by"] is None
    unknown = (409, "IDENTITY_NOT_CHECKED")
    assert error_of(await owner.client.post(f"{REQUESTS}/{copy['id']}/copy")) == unknown
    assert error_of(await step(owner.client, copy, "close")) == unknown
    assert error_of(await step(owner.client, erase, "erase")) == unknown
    refused = await step(owner.client, erase, "close", refusal="NOT_IDENTIFIED")
    assert (refused.json()["status"], refused.json()["refusal"]) == ("REFUSED", "NOT_IDENTIFIED")

    known = await step(owner.client, copy, "identity")
    assert known.json()["identity_checked_by"]["id"] == str(owner.user.id)
    assert error_of(await step(owner.client, copy, "identity")) == (409, "VERSION_CONFLICT")
    assert (await owner.client.post(f"{REQUESTS}/{copy['id']}/copy")).status_code == 200


# ------------------------------------------------------------------ the copy
async def _finished(
    kasir: Member, unit: uuid.UUID, menu: SaleMenu, customer: dict[str, Any], note: str, tag: str
) -> dict[str, Any]:
    order = await create_order(
        kasir.client, order_body(unit, menu.langsung, botol(menu), customer_id=customer["id"], note=note)
    )
    return await confirmed(kasir.client, order, "85000", tag)


async def test_the_copy_of_a_customer_holds_their_orders_and_nobody_elses(
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    rina: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    budi = await _customer(kasir, unit, "Budi Santoso", "0899-1111-2222")
    order = await _finished(kasir, unit, menu, rina, "Titip di satpam", "pesanan-rina")
    await pay(kasir.client, order, "TUNAI", order["totals"]["total"], "bayar-rina")
    await _finished(kasir, unit, menu, budi, "Tanpa es", "pesanan-budi")

    request = await ask(owner, rina, "SALINAN")
    made = await owner.client.post(f"{REQUESTS}/{request['id']}/copy")
    rows = rows_of(made)
    text = everything(rows)
    assert [row["Bagian"] for row in rows] == ["Data diri"] * 3 + ["Pesanan", "Pembayaran"]
    for part in ("Nama: Rina Wulandari", "Telepon: 0813-9876-5432", "Titip di satpam", order["number"]):
        assert part in text
    for stranger in ("Budi", "0899", "Tanpa es", "HPP", "hpp"):
        assert stranger not in text
    named = made.headers["content-disposition"]
    assert request["id"][:8] in named
    assert "rina" not in named.lower()
    assert made.headers["cache-control"] == "no-store"

    # It can be made again while the request is open, and it is closed by hand.
    assert (await owner.client.post(f"{REQUESTS}/{request['id']}/copy")).status_code == 200
    now = (await owner.client.get(f"{REQUESTS}/{request['id']}")).json()
    assert now["copied_at"] is not None
    done = (await step(owner.client, now, "close")).json()
    assert (done["status"], done["closed_by"]["id"]) == ("DONE", str(owner.user.id))
    assert error_of(await owner.client.post(f"{REQUESTS}/{request['id']}/copy")) == (409, "REQUEST_CLOSED")
    made_twice = await client_events(admin_db, "privacy_request", request["id"], "privacy.copy_made")
    assert [event[1] for event in made_twice] == [owner.user.id] * 2
    assert "Rina" not in await audit_text(admin_db)


async def test_a_request_is_answered_by_what_it_asked_for(owner: Member, rina: dict[str, Any]) -> None:
    copy, repair, erase = [await ask(owner, rina, kind) for kind in ("SALINAN", "PERBAIKAN", "HAPUS")]
    assert error_of(await step(owner.client, copy, "close")) == (409, "COPY_NOT_MADE")
    assert error_of(await step(owner.client, erase, "close")) == (409, "ERASE_INSTEAD")
    assert error_of(await step(owner.client, copy, "erase")) == (409, "OTHER_KIND")
    assert error_of(await owner.client.post(f"{REQUESTS}/{erase['id']}/copy")) == (409, "OTHER_KIND")
    assert (await step(owner.client, repair, "close")).json()["status"] == "DONE"


async def test_the_copy_of_a_client_holds_their_money_and_names_what_is_not_in_it(
    harness: Harness, owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit)
    other = await create_client(sales.client, sales.unit, display_name="PT Lain Sendiri")
    await create_quote(sales.client, client_id=other["id"], title="Rahasia pelanggan lain")
    quote, project = await accepted_project(harness, sales, owner, client)
    first = await create_quote(sales.client, client_id=client["id"], title="Paket Lebaran")
    first = await submit_quote(sales.client, first)
    refused = (await quote_action(owner.client, first, "reject", reason="Terlalu mahal")).json()
    second = await sales.client.post(
        f"/api/v1/client-quotes/{first['id']}/versions",
        json={**quote_content(title="Paket Lebaran hemat"), "expected_version": refused["version"]},
    )
    assert second.status_code == 200, second.text
    invoice = await seed_invoice(admin_db, quote["id"], kind="DP", amount="1000000", issued_by=owner.user.id)
    await seed_payment(
        admin_db,
        invoice,
        cash="980000",
        withholding="20000",
        withholding_ref="BP-77",
        recorded_by=owner.user.id,
    )
    request = await ask(owner, client, "SALINAN")
    rows = rows_of(await owner.client.post(f"{REQUESTS}/{request['id']}/copy"))
    text = everything(rows)
    sections = {row["Bagian"] for row in rows}
    assert {"Data diri", "Penawaran", "Proyek", "Invoice", "Pembayaran", "Tidak di file ini"} <= sections
    for part in (
        client["display_name"],
        "rina@kopinusantara.test",
        quote["number"],
        project["code"],
        "BP-77",
        "980000",
        "versi 1, diganti versi lain. Paket Lebaran.",
        "versi 2, draf. Paket Lebaran hemat.",
    ):
        assert part in text
    assert "PT Lain" not in text
    assert "Rahasia" not in text
    left = [row["Isi"] for row in rows if row["Bagian"] == "Tidak di file ini"]
    assert any(line.startswith("Dokumen PDF") for line in left)


# ------------------------------------------------------------------ erasing
async def test_erasing_a_customer_leaves_the_order_and_no_name(
    harness: Harness,
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    rina: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    order = await _finished(kasir, unit, menu, rina, "Antar ke rumah Rina", "pesanan-rina")
    request = await ask(owner, rina, "HAPUS")
    assert request["open_work"] == [{"code": "ORDERS", "count": 1}]
    refused = await step(owner.client, request, "erase")
    assert error_of(refused) == (409, "WORK_STILL_OPEN")
    assert refused.json()["details"] == {"open": ["ORDERS:1"]}
    await fulfil(kasir.client, order, pay_later=True)
    owing = await step(owner.client, request, "erase")
    assert owing.json()["details"] == {"open": ["DEBT:1"]}
    await pay(kasir.client, order, "TUNAI", order["totals"]["total"], "bayar-rina")

    old = await stale(harness, owner)
    assert error_of(await step(old, request, "erase")) == (401, "STEP_UP_REQUIRED")
    done = await step(owner.client, request, "erase")
    assert done.status_code == 200, done.text
    after = done.json()
    name = f"Pelanggan dihapus {rina['id'][-4:].upper()}"
    assert (after["status"], after["person"]["name"], after["person"]["phone"]) == ("DONE", name, None)
    assert (after["person"]["erased"], after["open_work"]) == (True, [])
    assert after["remains"] == [{"code": "ORDERS", "count": 1}]  # nobody wrote a reason or a reference

    shown = (await kasir.client.get(f"{KOPI}/orders/{order['id']}")).json()
    assert (shown["note"], shown["totals"]["total"]) == (None, order["totals"]["total"])
    found = await owner.client.get(f"{PRIVACY}/people", params={"q": "Rina"})
    assert found.json()["items"] == []
    audit = await audit_text(admin_db)
    assert "privacy.person_erased" in audit
    # The whole number: four digits turn up in the random ids of other tests.
    for trace in ("Rina", "9876-5432", "98765432", "Antar ke rumah"):
        assert trace not in audit

    # Nobody writes on them again, and there is nothing left to ask about.
    kept = (await kasir.client.get(f"{CUSTOMERS}/{rina['id']}")).json()
    assert kept["erased"] is True
    change = {"expected_version": kept["version"], "name": "Rina lagi"}
    changed = await owner.client.patch(f"{CUSTOMERS}/{rina['id']}", json=change)
    assert error_of(changed) == (409, "PERSON_ERASED")
    again = await owner.client.post(REQUESTS, json=body_of(rina, "SALINAN"))
    assert error_of(again) == (409, "ALREADY_ERASED")
    assert error_of(await step(owner.client, after, "erase")) == (409, "REQUEST_CLOSED")
    late = order_body(unit, menu.langsung, botol(menu), customer_id=rina["id"])
    assert field_errors(await kasir.client.post(f"{KOPI}/orders", json=late)) == [("customer_id", "archived")]


async def test_erasing_a_client_reaches_what_the_assistant_was_shown(
    harness: Harness, owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit, display_name="Kedai Melati Sari")
    task = await linked_task(sales, "Brief Kedai Melati Sari", client_id=client["id"])
    intake = {**INTAKE, "objective": "Video untuk Kedai Melati Sari."}
    run_id, _ = await run_task(
        harness,
        sales,
        task["id"],
        FakeProvider(plan(("draft_client_intake", intake), text="Kedai Melati Sari minta video.")),
    )

    async def kept() -> str:
        rows = await admin_db.fetch(
            "SELECT input_snapshot::text || coalesce(plan_summary, '') || coalesce(result_summary, '') AS t "
            "FROM app.agent_runs UNION ALL SELECT input::text || coalesce(output::text, '') "
            "FROM app.tool_executions UNION ALL SELECT payload::text FROM app.agent_events "
            "UNION ALL SELECT content::text FROM app.client_agent_drafts"
        )
        return "\n".join(row["t"] for row in rows)

    assert (await kept()).count("Melati") >= 3
    request = await ask(owner, client, "HAPUS")
    done = await step(owner.client, request, "erase")
    assert done.status_code == 200, done.text
    # The title of the task was typed by a person: the page says where to look.
    assert done.json()["places"] == [{"kind": "TASK", "id": task["id"], "title": "Brief Kedai Melati Sari"}]
    left = await kept()
    assert "Melati" not in left
    detail = await owner.client.get(f"/api/v1/agent-runs/{run_id}")
    assert (detail.status_code, detail.json()["run"]["plan_summary"]) == (200, None)
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_agent_drafts") == 0
    row = await admin_db.fetchrow("SELECT * FROM app.clients WHERE id = $1", uuid.UUID(client["id"]))
    assert {row[name] for name in ("contact_name", "phone", "email", "billing_address", "npwp", "note")} == {
        None
    }
    assert row["status"] == "ARCHIVED"
    shown = (await sales.client.get(f"/api/v1/clients/{client['id']}")).json()
    assert shown["erased"] is True
    again = {"expected_version": shown["version"], "phone": "+62 812-3456-7890"}
    changed = await sales.client.patch(f"/api/v1/clients/{client['id']}", json=again)
    assert error_of(changed) == (409, "PERSON_ERASED")


KEPT_ABOUT_RUNS = (
    "SELECT to_jsonb(r)::text FROM app.agent_runs r "
    "UNION ALL SELECT to_jsonb(t)::text FROM app.tool_executions t "
    "UNION ALL SELECT to_jsonb(e)::text FROM app.agent_events e "
    "UNION ALL SELECT to_jsonb(n)::text FROM app.notifications n"
)
KEPT_ABOUT_WORK = (
    "SELECT title FROM app.client_projects UNION ALL SELECT title FROM app.client_project_videos "
    "UNION ALL SELECT concat(title, description) FROM app.creative_projects "
    "UNION ALL SELECT audience FROM app.creative_briefs"
)


async def _named(admin_db: asyncpg.Connection, statement: str, name: str) -> int:
    return sum(name in str(row[0]) for row in await admin_db.fetch(statement))


async def test_erasing_a_client_reaches_the_work_that_was_made_for_them(
    harness: Harness, owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    """A run of a task that was linked later, and one of the studio project of their video, were shown the
    client too. Titles nobody may change any more become the code of the project."""
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit, display_name="Kedai Melati Sari")
    loose = await create_task(sales.client, sales.unit, "Ide untuk Melati")
    summary = FakeProvider(plan(text="Rencana untuk Melati."))
    await run_task(harness, sales, loose["id"], summary)
    linked = await put_link(sales.client, loose["id"], client_id=client["id"], project_id=None)
    assert linked.status_code == 200, linked.text
    _, project = await accepted_project(
        harness, sales, owner, client, title="Profil Kedai Melati Sari", dp_percent=0
    )
    video = (await video_ids(admin_db, project["id"]))[0]
    path = f"{CLIENT_PROJECTS}/{project['id']}"
    started = await owner.client.post(f"{path}/videos/{video}/studio-project")
    assert started.status_code == 201, started.text
    studio = uuid.UUID(
        next(v["studio_project"]["id"] for v in started.json()["videos"] if v["id"] == str(video))
    )
    work = await create_task(sales.client, sales.unit, "Susun adegan")
    await admin_db.execute(
        "UPDATE app.creative_projects SET task_id = $2, title = 'Melati di pagi hari', "
        "description = 'Melati' WHERE id = $1",
        studio,
        uuid.UUID(work["id"]),
    )
    # The brief of the studio still names the client as they were called then.
    renamed = await sales.client.patch(
        f"/api/v1/clients/{client['id']}",
        json={"expected_version": client["version"], "display_name": "Kedai Kenanga"},
    )
    assert renamed.status_code == 200, renamed.text
    waiting = await start_run(owner.client, work["id"])
    assert waiting.status_code == 202, waiting.text
    request = await ask(owner, client, "HAPUS")
    assert {"code": "AGENT_RUNS", "count": 1} in request["open_work"]
    await drain(make_worker(harness, summary))
    cancelled = await owner.client.post(
        f"{path}/cancel",
        json={"reason": "Melati pindah kota"},
        headers={"Idempotency-Key": "batal-melati"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert await _named(admin_db, KEPT_ABOUT_RUNS, "Melati") >= 3
    assert await _named(admin_db, KEPT_ABOUT_WORK, "Melati") >= 3

    done = await step(owner.client, request, "erase")
    assert done.status_code == 200, done.text
    assert await _named(admin_db, KEPT_ABOUT_RUNS, "Melati") == 0
    assert await _named(admin_db, KEPT_ABOUT_WORK, "Melati") == 0
    row = await admin_db.fetchrow(
        "SELECT p.title, p.code, v.title AS video, v.code AS video_code, c.title AS studio "
        "FROM app.client_projects p JOIN app.client_project_videos v ON v.client_project_id = p.id "
        "JOIN app.creative_projects c ON c.id = v.creative_project_id"
    )
    assert row["title"] == row["code"]
    assert (row["video"], row["studio"]) == (row["video_code"], row["video_code"])
    # What stays is counted: the quote with its PDF, how it was accepted, why the project stopped, and so on.
    left = {found["code"]: found["count"] for found in done.json()["remains"]}
    assert left == {"DOCUMENTS": 1, "NOTES": 2, "PROJECTS": 1, "STUDIO": 1, "TASKS": 1}
    assert [place["kind"] for place in done.json()["places"]] == ["TASK"]


async def test_a_quote_that_was_never_sent_and_our_notes_are_counted(
    owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    """They hold what was written about the client, and no screen empties them."""
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit)
    quote = await create_quote(sales.client, client_id=client["id"], client_note="Untuk Ibu Rina")
    asked = await submit_quote(sales.client, quote)
    rejected = await quote_action(owner.client, asked, "reject", reason="Ibu Rina sudah pindah")
    assert rejected.status_code == 200, rejected.text
    request = await ask(owner, client, "HAPUS")
    assert request["remains"] == [{"code": "QUOTES", "count": 1}, {"code": "NOTES", "count": 1}]


async def test_a_run_asked_for_during_an_erasure_is_not_shown_the_old_name(
    owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit, display_name="Kedai Melati Sari")
    task = await linked_task(sales, "Brief", client_id=client["id"])
    async with admin_db.transaction():  # an erasure that is not finished yet
        await admin_db.execute("SELECT 1 FROM app.clients WHERE id = $1 FOR UPDATE", uuid.UUID(client["id"]))
        run = asyncio.create_task(start_run(sales.client, task["id"]))
        await asyncio.sleep(0.5)
        assert not run.done()
        await admin_db.execute(
            "UPDATE app.clients SET display_name = 'Klien dihapus 0000' WHERE id = $1",
            uuid.UUID(client["id"]),
        )
    started = await run
    assert started.status_code == 202, started.text
    assert await _named(admin_db, "SELECT input_snapshot::text FROM app.agent_runs", "Melati") == 0


async def test_a_client_with_open_work_is_not_erased(
    harness: Harness, owner: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    await ready_unit(replace(owner, unit=sales.unit))
    client = await create_client(sales.client, sales.unit)
    quote, project = await accepted_project(harness, sales, owner, client)
    invoice = await seed_invoice(admin_db, quote["id"], kind="DP", amount="1000000", issued_by=owner.user.id)
    await seed_payment(
        admin_db, invoice, cash="400000", status="PENDING_VERIFICATION", recorded_by=owner.user.id
    )
    await seed_refund(
        admin_db,
        project["id"],
        amount="100000",
        status="REQUESTED",
        requested_by=owner.user.id,
        decided_by=owner.user.id,
    )
    await create_quote(sales.client, client_id=client["id"])
    request = await ask(owner, client, "HAPUS")
    assert {work["code"]: work["count"] for work in request["open_work"]} == {
        "QUOTES": 1,
        "PROJECTS": 1,
        "INVOICES": 1,
        "PAYMENTS": 1,
        "REFUNDS": 1,
    }
    assert error_of(await step(owner.client, request, "erase")) == (409, "WORK_STILL_OPEN")
    assert (
        await admin_db.fetchval("SELECT display_name FROM app.clients WHERE id = $1", uuid.UUID(client["id"]))
        == client["display_name"]
    )
    kept = await step(owner.client, request, "close", refusal="STILL_OPEN")
    assert (kept.json()["status"], kept.json()["refusal"]) == ("REFUSED", "STILL_OPEN")


# ------------------------------------------------------------------ after a restore
async def test_a_restored_database_erases_again_from_the_list(
    test_database: TestDatabase,
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    rina: dict[str, Any],
    admin_db: asyncpg.Connection,
    tmp_path: Path,
) -> None:
    gone = await _customer(kasir, unit, "Budi Santoso", "0899-1111-2222")
    done = await step(owner.client, await ask(owner, gone, "HAPUS"), "erase")
    assert done.status_code == 200, done.text
    # The list a backup writes beside its dump, by the same query.
    found = await admin_db.fetch(ERASED_PEOPLE.read_text(encoding="utf-8"))
    (known,) = [row[0] for row in found]
    assert set(known) == {"kind", "id", "erased_at", "erased_by"}
    listed = tmp_path / "kbt.erased.jsonl"
    every = [known, known | {"id": rina["id"]}, known | {"id": str(uuid.uuid4())}]
    listed.write_text("\n".join(json.dumps(one) for one in every), encoding="utf-8")
    env = cli_env(test_database)

    again = await run_cli("privacy-reapply", "--list", str(listed), env=env)
    assert again.code == 0, again.output
    assert again.report == {
        "command": "privacy-reapply",
        "ok": True,
        "erased": 1,
        "already_erased": 1,
        "not_in_this_database": 1,
        "failed_ids": [],
    }
    row = await admin_db.fetchrow("SELECT * FROM app.kopi_customers WHERE id = $1", uuid.UUID(rina["id"]))
    assert (row["name"], row["phone"], row["erased_by"]) == (
        f"Pelanggan dihapus {rina['id'][-4:].upper()}",
        None,
        owner.user.id,
    )
    assert "privacy.person_erased_again" in await audit_text(admin_db)

    listed.write_text('{"kind": "CLIENT", "id": "Rina Wulandari"}', encoding="utf-8")
    bad = await run_cli("privacy-reapply", "--list", str(listed), env=env)
    assert (bad.code, bad.report["reason"]) == (1, "line 1 is not an erasure")
    assert "Rina" not in bad.output


async def test_one_person_who_cannot_be_erased_again_does_not_hold_up_the_others(
    harness: Harness,
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    rina: dict[str, Any],
    admin_db: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budi = await _customer(kasir, unit, "Budi Santoso", "0899-1111-2222")

    async def erase(session: AsyncSession, row: Any, **how: Any) -> None:
        if str(row.id) == rina["id"]:
            await session.execute(text("SELECT 1 / 0"))
        await erase_person(session, row, **how)

    monkeypatch.setattr("app.domains.privacy.reapply.erase_person", erase)
    line = {"kind": PersonKind.KOPI_CUSTOMER, "erased_at": datetime.now(UTC), "erased_by": owner.user.id}
    done = await reapply(
        harness.services.database,
        harness.services.audit,
        harness.clock,
        [ErasedLine(id=uuid.UUID(person["id"]), **line) for person in (rina, budi)],
    )
    assert (done.erased, done.failed) == (1, (rina["id"],))
    names = await admin_db.fetch("SELECT name FROM app.kopi_customers ORDER BY name")
    assert [row["name"] for row in names] == [f"Pelanggan dihapus {budi['id'][-4:].upper()}", rina["name"]]


# ------------------------------------------------------------------ customers nobody asked about
async def test_a_customer_without_an_order_for_two_years_is_suggested_and_erased_by_the_owner(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    rina: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    ordered = order_body(unit, menu.langsung, botol(menu), customer_id=rina["id"])
    order = await create_order(kasir.client, ordered)
    early = await owner.client.post(
        REQUESTS, json=body_of(rina, "HAPUS", received_via="RETENSI", identity_checked=False)
    )
    assert error_of(early) == (409, "NOT_IDLE")

    harness.clock.advance(timedelta(days=731))
    later = await member(harness, seed_user, business_units, "pemilik-kini", "owner", "KOPI_RETAIL")
    new = await _customer(later, unit, "Budi Santoso")
    idle = await later.client.get(f"{PRIVACY}/idle-customers")
    assert idle.status_code == 200, idle.text
    [only] = idle.json()["items"]
    assert only["person"]["id"] == rina["id"] != new["id"]
    assert only["last_order_on"] is not None

    for kind, checked in (("SALINAN", False), ("HAPUS", True)):
        wrong = await later.client.post(
            REQUESTS,
            json=body_of(
                rina,
                kind,
                received_via="RETENSI",
                identity_checked=checked,
                received_at=harness.clock.now().isoformat(),
            ),
        )
        assert field_errors(wrong) == [("received_via", "retention_is_an_erasure")]
    request = await ask(
        later,
        rina,
        "HAPUS",
        received_via="RETENSI",
        identity_checked=False,
        received_at=harness.clock.now().isoformat(),
    )
    assert (await later.client.get(f"{PRIVACY}/idle-customers")).json()["items"] == []
    # The order is still a draft: somebody has to finish it first.
    assert error_of(await step(later.client, request, "erase")) == (409, "WORK_STILL_OPEN")
    cancelled = await later.client.post(
        f"{KOPI}/orders/{order['id']}/cancel",
        json={"reason": "Tidak jadi"},
    )
    assert cancelled.status_code == 200, cancelled.text
    done = await step(later.client, request, "erase")
    assert done.status_code == 200, done.text
    assert done.json()["identity_checked_at"] is None  # nobody asked, so nobody was recognised
    assert await admin_db.fetchval(
        "SELECT name FROM app.kopi_customers WHERE id = $1", uuid.UUID(rina["id"])
    ) == (f"Pelanggan dihapus {rina['id'][-4:].upper()}")
