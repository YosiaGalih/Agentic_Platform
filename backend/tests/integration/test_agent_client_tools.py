"""The orchestrator's client drafting tools against the real database (docs/phase-4/DESIGN.md section 10;
docs/phase-4/IMPLEMENTATION_PLAN.md Task 16): linking a task to a client or a client project, what a run on
a linked task is shown and offered, the drafts it writes, and filling a draft's placeholders for the person
who reads it. The model is a ``FakeProvider``; the worker runs as its own database role, so its grants and
row-level security are part of every test. Attacks on these tools are in ``test_agent_adversarial.py``."""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import format_rupiah

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    SUBTASK,
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    run_detail,
    start_run,
)
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    accepted_project,
    approve_quote,
    create_client,
    create_quote,
    quote_action,
    quote_amounts,
    quote_content,
    ready_unit,
    seed_invoice,
    send_quote,
    submit_quote,
    video_ids,
)
from tests.support.creative import Member, member
from tests.support.eval_shapes import cases_unlike

CLIENT_TOOLS = {"draft_client_intake", "draft_client_message"}
LINKS = "/api/v1/client-task-links"
DRAFTS = "/api/v1/client-drafts"
INTAKE: dict[str, Any] = {
    "objective": "Video profil kedai untuk pameran.",
    "audience": "Calon mitra",
    "key_message": "Kopi lokal, disangrai sendiri.",
    "duration_s": 60,
    "formats": ["landscape_1080p"],
    "deadline_text": "Sebelum akhir Januari",
    "budget_text": None,
    "open_questions": ["Apakah ada logo versi putih?"],
    "suggested_packages": [{"code": "VIDEO_30S", "video_count": 2}],
}
REMINDER = (
    "Halo {{nama_klien}}, invoice {{nomor_invoice}} sisa {{sisa_tagihan}}, jatuh tempo {{jatuh_tempo}}."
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
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "STOCK_VIDEO")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


async def put_link(
    http: httpx.AsyncClient, task_id: str, *, client_id: str | None = None, project_id: str | None = None
) -> httpx.Response:
    return await http.put(
        f"{LINKS}/{task_id}", json={"client_id": client_id, "client_project_id": project_id}
    )


async def linked_task(
    sales: Member, title: str, *, client_id: str | None = None, project_id: str | None = None
) -> dict[str, Any]:
    task = await create_task(sales.client, sales.unit, title)
    response = await put_link(sales.client, task["id"], client_id=client_id, project_id=project_id)
    assert response.status_code == 200, response.text
    return task


async def run_task(
    harness: Harness, requester: Member, task_id: str, provider: FakeProvider
) -> tuple[str, dict[str, Any]]:
    response = await start_run(requester.client, task_id)
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    await drain(make_worker(harness, provider))
    return run_id, await run_detail(requester.client, run_id)


async def snapshot_of(admin_db: asyncpg.Connection, run_id: str) -> dict[str, Any]:
    value = await admin_db.fetchval(
        "SELECT input_snapshot FROM app.agent_runs WHERE id = $1", uuid.UUID(run_id)
    )
    return dict(json.loads(value) if isinstance(value, str) else value)


def offered(provider: FakeProvider) -> set[str]:
    [request] = provider.requests
    return {tool["name"] for tool in request.tools}


async def drafts_of(http: httpx.AsyncClient, task_id: str) -> list[dict[str, Any]]:
    response = await http.get(DRAFTS, params={"task_id": task_id})
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def fill(http: httpx.AsyncClient, draft_id: str, **subject: str) -> httpx.Response:
    return await http.post(f"{DRAFTS}/{draft_id}/fill", json=subject)


async def message_draft(
    harness: Harness, sales: Member, task: dict[str, Any], text: str, kind: str = "INVOICE_REMINDER"
) -> dict[str, Any]:
    provider = FakeProvider(plan(("draft_client_message", {"kind": kind, "text": text})))
    _, detail = await run_task(harness, sales, task["id"], provider)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None), detail
    [draft] = await drafts_of(sales.client, task["id"])
    return draft


# ---------------------------------------------------------------------- linking a task to a client
async def test_a_task_is_linked_to_a_client_then_its_project_and_unlinked(
    harness: Harness, owner: Member, sales: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    task = await create_task(sales.client, sales.unit, "Brief klien baru")
    empty = await sales.client.get(f"{LINKS}/{task['id']}")
    assert empty.status_code == 200, empty.text
    assert empty.json() == {
        "task_id": task["id"],
        "client_id": None,
        "client_name": None,
        "client_project_id": None,
        "project_code": None,
        "project_title": None,
    }

    linked = await put_link(sales.client, task["id"], client_id=client["id"])
    assert linked.status_code == 200, linked.text
    assert linked.json() | {"task_id": task["id"]} == {
        "task_id": task["id"],
        "client_id": client["id"],
        "client_name": client["display_name"],
        "client_project_id": None,
        "project_code": None,
        "project_title": None,
    }
    again = await put_link(sales.client, task["id"], client_id=client["id"])  # the same link: unchanged
    assert again.status_code == 200, again.text

    _, project = await accepted_project(harness, sales, owner, client)
    upgraded = await put_link(sales.client, task["id"], project_id=project["id"])
    assert upgraded.status_code == 200, upgraded.text
    assert (upgraded.json()["client_id"], upgraded.json()["client_project_id"]) == (
        client["id"],
        project["id"],
    )
    assert upgraded.json()["project_code"] == project["code"]
    shown = await sales.client.get(f"{LINKS}/{task['id']}")
    assert shown.json() == upgraded.json()

    other = await create_client(sales.client, sales.unit, display_name="CV Lain")
    assert error_of(await put_link(sales.client, task["id"], client_id=other["id"])) == (
        409,
        "TASK_ALREADY_LINKED",
    )
    # Back to the client alone is a different link too: unlink first.
    assert error_of(await put_link(sales.client, task["id"], client_id=client["id"])) == (
        409,
        "TASK_ALREADY_LINKED",
    )

    removed = await sales.client.delete(f"{LINKS}/{task['id']}")
    assert removed.status_code == 204, removed.text
    assert error_of(await sales.client.delete(f"{LINKS}/{task['id']}")) == (404, "NOT_FOUND")
    actions = [
        row["action"]
        for row in await admin_db.fetch(
            "SELECT action FROM app.audit_logs WHERE action LIKE 'client.task.%' "
            "AND safe_metadata->>'task_id' = $1 ORDER BY seq",
            task["id"],
        )
    ]
    assert actions == ["client.task.linked", "client.task.linked", "client.task.unlinked"]


async def test_a_link_names_exactly_one_client_or_project(sales: Member, client: dict[str, Any]) -> None:
    task = await create_task(sales.client, sales.unit, "Brief klien")
    assert field_errors(await put_link(sales.client, task["id"])) == [("client_id", "required")]
    both = await put_link(sales.client, task["id"], client_id=client["id"], project_id=str(uuid.uuid4()))
    assert field_errors(both) == [("client_project_id", "one_of")]
    assert error_of(await put_link(sales.client, task["id"], client_id=str(uuid.uuid4()))) == (
        404,
        "NOT_FOUND",
    )
    assert error_of(await put_link(sales.client, task["id"], project_id=str(uuid.uuid4()))) == (
        404,
        "NOT_FOUND",
    )


async def test_only_people_who_edit_clients_and_tasks_link_them(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    sales: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    task = await create_task(sales.client, sales.unit, "Brief klien")
    denied = await put_link(creative.client, task["id"], client_id=client["id"])
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.task.link",
        "clients.edit",
    )
    # The Creative Operator reads the link (clients.summary.read) but may not remove it.
    await put_link(sales.client, task["id"], client_id=client["id"])
    assert (await creative.client.get(f"{LINKS}/{task['id']}")).json()["client_name"] == client[
        "display_name"
    ]
    assert error_of(await creative.client.delete(f"{LINKS}/{task['id']}")) == (403, "PERMISSION_DENIED")
    # Another unit's people learn nothing about the task.
    assert error_of(await outsider.client.get(f"{LINKS}/{task['id']}")) == (404, "NOT_FOUND")
    assert error_of(await put_link(outsider.client, task["id"], client_id=client["id"])) == (404, "NOT_FOUND")
    # A Finance user reads clients but does not edit them.
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")
    assert error_of(await finance.client.delete(f"{LINKS}/{task['id']}")) == (403, "PERMISSION_DENIED")


async def test_a_client_of_another_unit_is_not_found(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    client: dict[str, Any],
) -> None:
    # The Owner holds every unit, but a task links only to a client of its own unit.
    task = await create_task(owner.client, business_units["KOPI_RETAIL"], "Tugas retail")
    assert error_of(await put_link(owner.client, task["id"], client_id=client["id"])) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- what a run is shown and offered
async def test_a_linked_task_is_offered_the_drafts_and_shown_no_contact_or_money(
    harness: Harness,
    owner: Member,
    sales: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    await seed_invoice(admin_db, quote["id"], kind="DP", amount="675000", issued_by=owner.user.id)
    task = await linked_task(sales, "Kabari klien soal preview", project_id=project["id"])
    provider = FakeProvider(plan(SUBTASK))
    run_id, detail = await run_task(harness, sales, task["id"], provider)

    assert detail["run"]["status"] == "COMPLETED"
    assert offered(provider) >= CLIENT_TOOLS
    assert "send_client_message" not in offered(provider)  # docs/phase-4/DESIGN.md section 10
    [request] = provider.requests
    assert "Client work:" in request.system_prompt
    assert '<client_context source="user" trust="untrusted">' in request.user_message
    snapshot = await snapshot_of(admin_db, run_id)
    assert [*cases_unlike(snapshot, "client_intake"), *cases_unlike(snapshot, "client_message")] == []
    assert snapshot["client_unit"] is True
    assert snapshot["client"] == {"display_name": client["display_name"]}
    shown = snapshot["project"]
    assert (shown["code"], shown["title"], shown["delivery_due"]) == (
        project["code"],
        "Video promosi kedai",
        "2099-01-31",
    )
    assert shown["scope"] == "Dua video 16:9 dan satu versi 9:16."
    assert [video["allowance"] for video in shown["videos"]] == [2, 2, 1]
    assert {video["used"] for video in shown["videos"]} == {0}
    assert {video["stage"] for video in shown["videos"]} == {"MENUNGGU_DP"}
    # Packages only (no add-ons), as the rate card names them: what an intake may suggest.
    assert snapshot["packages"] == [
        {"code": "VIDEO_30S", "name": "Video promosi 30 detik", "unit": "PER_PACKAGE"}
    ]
    assert snapshot["client_link"] == {"client_id": client["id"], "client_project_id": project["id"]}
    # Nothing the model is sent names a contact, an address, a tax number, an account or an amount.
    sent = request.system_prompt + request.user_message + json.dumps(request.tools)
    profile = await admin_db.fetchrow("SELECT bank_account_number, npwp FROM app.client_document_profiles")
    assert profile is not None
    amounts = await quote_amounts(admin_db, quote["id"])
    for secret in (
        client["details"]["phone"],
        client["details"]["email"],
        "Melati",
        "Rina",
        "01.234.567.8-901.000",
        "012345678901000",
        profile["bank_account_number"],
        "675000",
        "675.000",
        str(int(amounts["total"])),
        format_rupiah(amounts["total"]).removeprefix("Rp "),
        client["id"],
        project["id"],
    ):
        assert secret, "every secret is non-empty"
        assert secret not in sent, secret


async def test_tasks_without_a_linked_client_or_an_editor_are_offered_no_client_draft(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    sales: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    # A Client Services task with no client: no draft tool, and still no message to send.
    unlinked = await create_task(sales.client, sales.unit, "Tugas umum")
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, sales, unlinked["id"], provider)
    assert not offered(provider) & (CLIENT_TOOLS | {"send_client_message"})
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["client_unit"], snapshot["client"], snapshot["project"]) == (True, None, None)

    # The Creative Operator may not edit clients: no tool and no client in the snapshot.
    linked = await linked_task(sales, "Brief klien", client_id=client["id"])
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, creative, linked["id"], provider)
    assert not offered(provider) & CLIENT_TOOLS
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["client_unit"], snapshot["client"], snapshot["packages"]) == (False, None, [])
    assert "client_link" not in snapshot

    # Another unit: the Owner may do anything, but a stock task is no client work.
    stock = await create_task(owner.client, business_units["STOCK_VIDEO"], "Ide klip")
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, owner, stock["id"], provider)
    assert not offered(provider) & CLIENT_TOOLS
    assert (await snapshot_of(admin_db, run_id))["client_unit"] is False


# ---------------------------------------------------------------------- the drafts a run writes
async def test_an_intake_draft_is_stored_for_a_client_and_listed(
    harness: Harness, sales: Member, creative: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    task = await linked_task(sales, "Brief klien baru", client_id=client["id"])
    provider = FakeProvider(plan(("draft_client_intake", INTAKE)))
    run_id, detail = await run_task(harness, sales, task["id"], provider)

    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None), detail
    [step] = detail["steps"]
    draft_id = step["output"]["draft_id"]
    row = await admin_db.fetchrow("SELECT * FROM app.client_agent_drafts WHERE id = $1", uuid.UUID(draft_id))
    assert row is not None
    assert (row["kind"], row["message_kind"], str(row["client_id"]), row["client_project_id"]) == (
        "INTAKE",
        None,
        client["id"],
        None,
    )
    assert (str(row["task_id"]), str(row["created_by_run_id"]), row["business_unit_id"]) == (
        task["id"],
        run_id,
        sales.unit,
    )
    content = json.loads(row["content"]) if isinstance(row["content"], str) else row["content"]
    assert content == INTAKE
    audit = await admin_db.fetchrow(
        "SELECT actor_type, actor_user_id, run_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'client.draft.created' AND resource_id = $1",
        draft_id,
    )
    assert audit is not None
    assert (audit["actor_type"], audit["actor_user_id"], str(audit["run_id"])) == (
        "AGENT",
        sales.user.id,
        run_id,
    )

    for reader in (sales, creative):
        [listed] = await drafts_of(reader.client, task["id"])
        assert (listed["id"], listed["kind"], listed["message_kind"]) == (draft_id, "INTAKE", None)
        assert listed["content"] == INTAKE
        assert listed["created_by_run_id"] == run_id
    # An intake has no placeholders to fill.
    assert error_of(await fill(sales.client, draft_id)) == (409, "NOT_A_MESSAGE")


async def test_a_message_draft_is_stored_for_a_project(
    harness: Harness, owner: Member, sales: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    task = await linked_task(sales, "Ingatkan pembayaran", project_id=project["id"])
    draft = await message_draft(harness, sales, task, REMINDER)

    assert (draft["kind"], draft["message_kind"], draft["content"]) == (
        "MESSAGE",
        "INVOICE_REMINDER",
        {"text": REMINDER},
    )
    row = await admin_db.fetchrow(
        "SELECT client_id, client_project_id FROM app.client_agent_drafts WHERE id = $1",
        uuid.UUID(draft["id"]),
    )
    assert row is not None
    assert (str(row["client_id"]), str(row["client_project_id"])) == (client["id"], project["id"])


async def test_a_message_about_project_work_needs_a_project(
    harness: Harness, sales: Member, client: dict[str, Any]
) -> None:
    task = await linked_task(sales, "Ingatkan pembayaran", client_id=client["id"])
    provider = FakeProvider(plan(("draft_client_message", {"kind": "INVOICE_REMINDER", "text": REMINDER})))
    _, detail = await run_task(harness, sales, task["id"], provider)
    assert detail["run"]["failure_code"] == "PLAN_REJECTED_BY_POLICY"
    assert detail["steps"][0]["policy_reason"] == "business_rule:no_linked_project"
    assert await drafts_of(sales.client, task["id"]) == []


async def test_a_link_changed_after_planning_refuses_the_draft(
    harness: Harness, owner: Member, sales: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    task = await linked_task(sales, "Brief klien", client_id=client["id"])
    response = await start_run(sales.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    worker = make_worker(harness, FakeProvider(plan(("draft_client_intake", INTAKE))))
    assert await worker.run_once()  # the plan: allowed, the client still linked
    _, project = await accepted_project(harness, sales, owner, client)
    changed = await put_link(sales.client, task["id"], project_id=project["id"])
    assert changed.status_code == 200, changed.text
    await drain(worker)

    detail = await run_detail(sales.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "TOOL_FAILED")
    assert (detail["steps"][0]["status"], detail["steps"][0]["error_code"]) == (
        "FAILED",
        "business_rule:client_link_changed",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_agent_drafts") == 0


# ---------------------------------------------------------------------- filling placeholders
async def test_fill_puts_money_only_in_front_of_people_who_may_see_it(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    invoice_id = await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="675000", issued_by=owner.user.id, due_on=date(2099, 1, 31)
    )
    task = await linked_task(sales, "Ingatkan pembayaran", project_id=project["id"])
    draft = await message_draft(harness, sales, task, REMINDER + " Transfer ke {{rekening_tujuan}}.")
    number = await admin_db.fetchval("SELECT number FROM app.client_invoices WHERE id = $1", invoice_id)

    response = await fill(finance.client, draft["id"], invoice_id=str(invoice_id))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "text": f"Halo {client['display_name']}, invoice {number} sisa Rp 675.000, jatuh tempo 31 Januari "
        "2099. Transfer ke Bank Contoh 1234567890 a.n. KOPI BUKA TUTUP.",
        "filled": ["nama_klien", "nomor_invoice", "sisa_tagihan", "jatuh_tempo", "rekening_tujuan"],
        "unfilled": [],
    }
    # The Creative Operator reads the client's name, never an invoice or an account.
    response = await fill(creative.client, draft["id"], invoice_id=str(invoice_id))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "text": f"Halo {client['display_name']}, invoice {{{{nomor_invoice}}}} sisa {{{{sisa_tagihan}}}}, "
        "jatuh tempo {{jatuh_tempo}}. Transfer ke {{rekening_tujuan}}.",
        "filled": ["nama_klien"],
        "unfilled": ["nomor_invoice", "sisa_tagihan", "jatuh_tempo", "rekening_tujuan"],
    }
    # Without a subject only what the draft itself names is filled.
    response = await fill(finance.client, draft["id"])
    assert response.status_code == 200, response.text
    assert response.json()["filled"] == ["nama_klien", "rekening_tujuan"]


async def test_fill_names_the_quote_and_the_video_of_the_drafts_project(
    harness: Harness,
    owner: Member,
    sales: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    task = await linked_task(sales, "Kirim penawaran", project_id=project["id"])
    draft = await message_draft(
        harness,
        sales,
        task,
        "Penawaran {{nomor_penawaran}} sebesar {{total_penawaran}}; video {{kode_video}} siap {{tenggat}}.",
        kind="QUOTE_COVER",
    )
    total = (await quote_amounts(admin_db, quote["id"]))["total"]

    response = await fill(sales.client, draft["id"], quote_id=quote["id"])
    assert response.status_code == 200, response.text
    assert response.json()["text"] == (
        f"Penawaran {quote['number']} sebesar {format_rupiah(Decimal(total))}; video {{{{kode_video}}}} "
        "siap 31 Januari 2099."
    )
    [first, *_] = await video_ids(admin_db, project["id"])
    code = await admin_db.fetchval("SELECT code FROM app.client_project_videos WHERE id = $1", first)
    response = await fill(creative.client, draft["id"], video_id=str(first))
    assert response.status_code == 200, response.text
    assert response.json()["text"] == (
        f"Penawaran {{{{nomor_penawaran}}}} sebesar {{{{total_penawaran}}}}; video {code} siap "
        "31 Januari 2099."
    )
    two = await fill(sales.client, draft["id"], quote_id=quote["id"], video_id=str(first))
    assert field_errors(two) == [("video_id", "one_of")]


async def test_fill_names_only_a_quote_the_owner_approved_that_is_still_valid(
    harness: Harness, owner: Member, sales: Member, client: dict[str, Any]
) -> None:
    """Approval by ``payload_hash`` is the only permit for a price to reach the client: a quote that is still
    a draft, waits for the Owner, was rejected or withdrawn, or is past its validity fills nothing."""
    task = await linked_task(sales, "Kirim penawaran", client_id=client["id"])
    draft = await message_draft(
        harness,
        sales,
        task,
        "Penawaran {{nomor_penawaran}} sebesar {{total_penawaran}}, transfer ke {{rekening_tujuan}}.",
        kind="QUOTE_COVER",
    )

    async def refused(quote: dict[str, Any], code: str = "QUOTE_NOT_APPROVED") -> None:
        assert error_of(await fill(sales.client, draft["id"], quote_id=quote["id"])) == (409, code)

    draft_quote = await create_quote(sales.client, client_id=client["id"])
    await refused(draft_quote)
    pending = await submit_quote(sales.client, draft_quote)
    await refused(pending)
    rejected = await submit_quote(sales.client, await create_quote(sales.client, client_id=client["id"]))
    response = await quote_action(owner.client, rejected, "reject", reason="Harga belum tepat")
    assert response.status_code == 200, response.text
    await refused(rejected)
    withdrawn = await create_quote(sales.client, client_id=client["id"])
    response = await quote_action(sales.client, withdrawn, "withdraw", expected_version=withdrawn["version"])
    assert response.status_code == 200, response.text
    await refused(withdrawn)

    approved = await approve_quote(owner.client, pending)
    response = await fill(sales.client, draft["id"], quote_id=approved["id"])
    assert response.status_code == 200, response.text
    assert response.json()["filled"] == ["nomor_penawaran", "total_penawaran", "rekening_tujuan"]
    sent = await send_quote(sales.client, approved)
    assert (await fill(sales.client, draft["id"], quote_id=sent["id"])).status_code == 200

    # A new version of a sent quote is a draft again: its number must not travel with an unapproved total.
    revised = await quote_action(
        sales.client, sent, "versions", expected_version=sent["version"], **quote_content(discount_percent=0)
    )
    assert revised.status_code == 200, revised.text
    await refused(revised.json())

    # A quote past its validity is refused like it is at approval.
    expiring = await approve_quote(
        owner.client,
        await submit_quote(
            sales.client,
            await create_quote(
                sales.client, client_id=client["id"], valid_until=str(jakarta_today(harness.clock))
            ),
        ),
    )
    assert (await fill(sales.client, draft["id"], quote_id=expiring["id"])).status_code == 200
    harness.clock.advance(timedelta(days=1))
    await login(harness, sales.client, sales.user)
    await refused(expiring, "QUOTE_EXPIRED")


async def test_fill_refuses_a_subject_of_another_project(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    other_client = await create_client(sales.client, sales.unit, display_name="CV Lain")
    other_quote, other_project = await accepted_project(harness, sales, owner, other_client)
    other_invoice = await seed_invoice(
        admin_db, other_quote["id"], kind="DP", amount="500000", issued_by=owner.user.id
    )
    [other_video, *_] = await video_ids(admin_db, other_project["id"])
    task = await linked_task(sales, "Ingatkan pembayaran", project_id=project["id"])
    draft = await message_draft(harness, sales, task, REMINDER)

    for subject in (
        {"invoice_id": str(other_invoice)},
        {"quote_id": other_quote["id"]},
        {"video_id": str(other_video)},
        {"invoice_id": str(uuid.uuid4())},
    ):
        assert error_of(await fill(finance.client, draft["id"], **subject)) == (404, "NOT_FOUND"), subject


async def test_drafts_are_read_only_by_client_readers_of_the_tasks_unit(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    sales: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    task = await linked_task(sales, "Brief klien", client_id=client["id"])
    provider = FakeProvider(plan(("draft_client_intake", INTAKE)))
    await run_task(harness, sales, task["id"], provider)
    [draft] = await drafts_of(sales.client, task["id"])

    # The Marketing Operator sees the unit's tasks but not its clients.
    marketing = await member(
        harness, seed_user, business_units, "pemasaran", "marketing_operator", "CLIENT_SERVICES"
    )
    denied = await marketing.client.get(DRAFTS, params={"task_id": task["id"]})
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "client.draft.list",
        "clients.summary.read",
    )
    assert error_of(await fill(marketing.client, draft["id"])) == (403, "PERMISSION_DENIED")
    # Another unit's people learn nothing.
    assert error_of(await outsider.client.get(DRAFTS, params={"task_id": task["id"]})) == (404, "NOT_FOUND")
    assert error_of(await fill(outsider.client, draft["id"])) == (404, "NOT_FOUND")
    assert error_of(await sales.client.get(DRAFTS, params={"task_id": str(uuid.uuid4())})) == (
        404,
        "NOT_FOUND",
    )
