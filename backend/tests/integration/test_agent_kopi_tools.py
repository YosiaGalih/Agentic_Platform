"""The orchestrator's Kopi drafting tools against the real database (docs/phase-5/DESIGN.md section 10;
docs/phase-5/IMPLEMENTATION_PLAN.md Task 15): what a run on a Kopi task is shown and offered, the drafts it
writes, and filling a draft for the person who reads it (an HPP preview at today's costs, a daily summary from
the report). The model is a ``FakeProvider``; the worker runs as its own database role, so its grants and
row-level security are part of every test. Attacks on these tools are in ``test_agent_adversarial.py``."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.kopi.margins import default_margins

from tests.conftest import Harness, SeedUser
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
from tests.support.assets import error_of, last_denial
from tests.support.clients import unit_session
from tests.support.creative import Member, member
from tests.support.eval_shapes import cases_unlike
from tests.support.kopi import (
    CUSTOMERS,
    KOPI_SUSU_ADD_ONS,
    PRODUCTS,
    SaleMenu,
    business_day,
    confirmed,
    create_order,
    kopi_unit,
    order_body,
    publish_price,
    sale_menu,
    susu,
)

KOPI_TOOLS = {"request_hpp_preview", "draft_kopi_daily_summary"}
DRAFTS = "/api/v1/kopi-drafts"
PREVIEW: dict[str, Any] = {
    "product_code": "KOPI_SUSU",
    "option_codes": ["BESAR", "ES", "OAT"],
    "cost_changes": [{"item_code": "SUSU_OAT", "percent": 25}],
    "new_price": 30000,
}
SUMMARY = (
    "Hari ini {{jumlah_pesanan}} pesanan, penjualan bersih {{penjualan_bersih}} setelah potongan platform "
    "{{potongan_platform}}.\nHPP {{hpp}}, laba kotor {{laba_kotor}}. Terlaris: {{produk_terlaris}} lewat "
    "{{kanal_terbesar}}.\nSelisih kas: {{selisih_kas}}. Stok menipis: {{stok_menipis}}. Waste: {{waste}}."
)
SUMMARY_NAMES = [
    "jumlah_pesanan",
    "penjualan_bersih",
    "potongan_platform",
    "hpp",
    "laba_kotor",
    "produk_terlaris",
    "kanal_terbesar",
    "selisih_kas",
    "stok_menipis",
    "waste",
]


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
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")


@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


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


async def fill(http: httpx.AsyncClient, draft_id: str) -> httpx.Response:
    return await http.post(f"{DRAFTS}/{draft_id}/fill", json={})


async def drafted(
    harness: Harness, requester: Member, task: dict[str, Any], proposal: tuple[str, dict[str, Any]]
) -> tuple[str, str]:
    """Run ``proposal`` on ``task``; the run id and the draft it wrote."""
    run_id, detail = await run_task(harness, requester, task["id"], FakeProvider(plan(proposal)))
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None), detail
    [step] = detail["steps"]
    return run_id, str(step["output"]["draft_id"])


async def archive_product(owner: Member, product: dict[str, Any]) -> None:
    listed = await owner.client.get(PRODUCTS, params={"business_unit_id": str(owner.unit)})
    assert listed.status_code == 200, listed.text
    [current] = [row for row in listed.json()["items"] if row["id"] == product["id"]]
    archived = await owner.client.patch(
        f"{PRODUCTS}/{product['id']}", json={"expected_version": current["version"], "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text


# ---------------------------------------------------------------------- what a run is shown and offered
async def test_a_kopi_task_offers_the_owner_both_drafts_and_shows_no_cost_price_stock_or_customer(
    harness: Harness,
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    customer = await kasir.client.post(
        CUSTOMERS,
        json={"business_unit_id": str(unit), "name": "Bu Sari Wulandari", "phone": "0812-7788-9900"},
    )
    assert customer.status_code == 201, customer.text
    order = await create_order(
        kasir.client, order_body(unit, menu.langsung, susu(menu), customer_id=customer.json()["id"])
    )
    order = await confirmed(kasir.client, order, "66000", "agen-konfirmasi-01")
    day = await business_day(kasir.client, unit)
    task = await create_task(owner.client, unit, "Ringkas penjualan hari ini")

    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, owner, task["id"], provider)

    assert offered(provider) >= KOPI_TOOLS
    assert "send_client_message" not in offered(provider)  # docs/phase-5/DESIGN.md section 10
    [request] = provider.requests
    assert "Kopi work:" in request.system_prompt
    assert '<kopi_context source="system">' in request.user_message
    snapshot = await snapshot_of(admin_db, run_id)
    for suite in ("hpp_preview", "kopi_summary", "content_brief"):
        assert cases_unlike(snapshot, suite) == []
    assert snapshot["kopi_unit"] is True
    catalog = snapshot["kopi_catalog"]
    assert catalog["business_date"] == day
    products = {product["code"]: product for product in catalog["products"]}
    assert products["KOPI_BOTOL_1L"] == {
        "code": "KOPI_BOTOL_1L",
        "name": "Kopi Botol 1L",
        "kind": "STOK",
        "options": [],
        "groups": [],
    }
    assert products["KOPI_SUSU"]["kind"] == "RACIK"
    assert products["KOPI_SUSU"]["name"] == "Kopi Susu Gula Aren"
    assert products["KOPI_SUSU"]["options"] == [
        {"code": code, "name": name, "group": group}
        for code, name, group in (
            ("REGULER", "Reguler", "UKURAN"),
            ("BESAR", "Besar", "UKURAN"),
            ("PANAS", "Panas", "SUHU"),
            ("ES", "Es", "SUHU"),
            ("SAPI", "Sapi", "SUSU"),
            ("OAT", "Oat", "SUSU"),
            ("EXTRA_SHOT", "Extra Shot", "TAMBAHAN"),
            ("KURANG_MANIS", "Kurang Manis", "TAMBAHAN"),
        )
    ]
    # Review I-2: the group rules, so a draft names only a selection the recipe sells.
    assert products["KOPI_SUSU"]["groups"] == [
        {"code": "UKURAN", "rule": "PILIH_SATU", "max_select": 1},
        {"code": "SUHU", "rule": "PILIH_SATU", "max_select": 1},
        {"code": "SUSU", "rule": "PILIH_SATU", "max_select": 1},
        {"code": "TAMBAHAN", "rule": "TAMBAHAN", "max_select": 2},
    ]
    assert (
        '<group code="SUHU" rule="PILIH_SATU" max="1">\n<option code="PANAS">Panas</option>\n'
        '<option code="ES">Es</option>\n</group>'
    ) in request.user_message
    assert {item["code"] for item in catalog["items"]} == set(menu.items)
    assert all(set(item) == {"code", "name"} for item in catalog["items"])
    assert catalog["channels"] == [
        {"code": "LANGSUNG", "name": "Langsung"},
        {"code": "PESAN_ANTAR", "name": "Pesan Antar"},
    ]
    # Nothing the model is sent names a cost, a price, a stock level, an order or a customer.
    sent = request.system_prompt + request.user_message + json.dumps(request.tools)
    for secret in (
        "avg_cost",
        "on_hand",
        "25000",
        "33000",
        "85000",
        "13800",
        "30000",
        str(order["number"]),
        "Bu Sari",
        "0812-7788-9900",
        "7788",
        customer.json()["id"],
        order["id"],
        menu.kopi_susu["id"],
    ):
        assert secret not in sent, secret


async def test_kopi_drafts_are_offered_only_to_cost_or_report_readers_on_a_kopi_task(
    harness: Harness,
    owner: Member,
    kasir: Member,
    unit: uuid.UUID,
    menu: SaleMenu,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    # The kasir (Sales/CS) reads neither costs nor reports: no Kopi tool, no catalog, and no message to send.
    task = await create_task(kasir.client, unit, "Catat ide menu baru")
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, kasir, task["id"], provider)
    assert not offered(provider) & (KOPI_TOOLS | {"send_client_message"})
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["kopi_unit"], snapshot["kopi_catalog"]) == (True, None)
    assert "<kopi_context" not in provider.requests[0].user_message

    # Another unit: the Owner may do anything, but a stock task is no Kopi work.
    stock = await create_task(owner.client, business_units["STOCK_VIDEO"], "Ide klip")
    provider = FakeProvider(plan(SUBTASK))
    run_id, _ = await run_task(harness, owner, stock["id"], provider)
    assert not offered(provider) & KOPI_TOOLS
    snapshot = await snapshot_of(admin_db, run_id)
    assert (snapshot["kopi_unit"], snapshot["kopi_catalog"]) == (False, None)
    assert "Kopi work:" not in provider.requests[0].system_prompt


# ---------------------------------------------------------------------- the drafts a run writes
async def test_an_hpp_preview_draft_is_stored_audited_and_listed_for_cost_readers(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    day = await business_day(owner.client, unit)
    task = await create_task(owner.client, unit, "Kalau susu oat naik 25%?")
    run_id, draft_id = await drafted(harness, owner, task, ("request_hpp_preview", PREVIEW))

    row = await admin_db.fetchrow("SELECT * FROM app.kopi_agent_drafts WHERE id = $1", uuid.UUID(draft_id))
    assert row is not None
    assert (row["kind"], str(row["task_id"]), str(row["created_by_run_id"]), row["business_unit_id"]) == (
        "HPP_PREVIEW",
        task["id"],
        run_id,
        unit,
    )
    assert str(row["business_date"]) == day
    content = json.loads(row["content"]) if isinstance(row["content"], str) else row["content"]
    assert content == PREVIEW
    audit = await admin_db.fetchrow(
        "SELECT actor_type, actor_user_id, run_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'kopi.draft.created' AND resource_id = $1",
        draft_id,
    )
    assert audit is not None
    assert (audit["actor_type"], audit["actor_user_id"], str(audit["run_id"])) == (
        "AGENT",
        owner.user.id,
        run_id,
    )
    metadata = (
        json.loads(audit["safe_metadata"])
        if isinstance(audit["safe_metadata"], str)
        else audit["safe_metadata"]
    )
    assert metadata == {"kind": "HPP_PREVIEW", "task_id": task["id"]}

    [listed] = await drafts_of(finance.client, task["id"])
    assert (listed["id"], listed["kind"], listed["business_date"], listed["content"]) == (
        draft_id,
        "HPP_PREVIEW",
        day,
        PREVIEW,
    )
    assert listed["created_by_run_id"] == run_id
    assert await drafts_of(kasir.client, task["id"]) == []  # the kasir reads the task, never its costs


async def test_a_catalog_changed_after_planning_refuses_the_preview(
    harness: Harness, owner: Member, unit: uuid.UUID, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    task = await create_task(owner.client, unit, "Hitung HPP Kopi Susu")
    response = await start_run(owner.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    worker = make_worker(harness, FakeProvider(plan(("request_hpp_preview", PREVIEW))))
    assert await worker.run_once()  # the plan: allowed, Kopi Susu still on the menu
    await archive_product(owner, menu.kopi_susu)
    await drain(worker)

    detail = await run_detail(owner.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "TOOL_FAILED")
    assert (detail["steps"][0]["status"], detail["steps"][0]["error_code"]) == (
        "FAILED",
        "business_rule:unknown_product",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_agent_drafts") == 0


async def test_a_recipe_changed_after_the_run_was_requested_leaves_a_draft_that_fills_as_stale(
    harness: Harness,
    owner: Member,
    finance: Member,
    unit: uuid.UUID,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    """Review I-2 (ruling): the group rules are checked against the snapshot the run was shown, at planning
    and again when the step runs; the worker never reads a recipe's rules. A recipe that changes after the run
    was requested leaves a draft that is never filled from the changed recipe, like one changed after the
    draft was written."""
    task = await create_task(owner.client, unit, "Hitung HPP Kopi Susu dengan dua tambahan")
    both = PREVIEW | {"option_codes": ["EXTRA_SHOT", "KURANG_MANIS"]}
    response = await start_run(owner.client, task["id"])
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    async with admin_db.transaction():
        # An active recipe never changes (a guard trigger; a new version replaces it): this stands in for
        # the recipe the person finds when the draft is filled.
        await admin_db.execute("SET LOCAL session_replication_role = replica")
        await admin_db.execute(
            "UPDATE app.kopi_option_groups SET max_select = 1 "
            "WHERE code = 'TAMBAHAN' AND business_unit_id = $1",
            unit,
        )
    await drain(make_worker(harness, FakeProvider(plan(("request_hpp_preview", both)))))

    detail = await run_detail(owner.client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)
    [step] = detail["steps"]
    assert error_of(await fill(finance.client, str(step["output"]["draft_id"]))) == (409, "DRAFT_STALE")


# ---------------------------------------------------------------------- filling a draft
async def test_the_thin_margin_rule_reads_the_margin_the_preview_shows(
    harness: Harness, owner: Member, unit: uuid.UUID, menu: SaleMenu
) -> None:
    """One calculation behind the preview and the recommendation (docs/phase-6/DESIGN.md section 5.3), for a
    drink made to order with its default options and for a bottled product, a price of its own on one channel
    included."""
    dearer = {menu.pesan_antar["id"]: "31000"}
    await publish_price(
        owner.client, menu.kopi_susu["id"], "25000", channel_prices=dearer, option_add_ons=KOPI_SUSU_ADD_ONS
    )
    async with unit_session(harness, owner) as session:
        margins = await default_margins(session, unit)
    products = {"KOPI_SUSU": menu.kopi_susu, "KOPI_BOTOL_1L": menu.botol}
    names = {product["name"]: code for code, product in products.items()}

    def of_rule(code: str) -> list[tuple[str, Decimal | None, Decimal | None]]:
        rows = [row for row in margins if names[row.product_name] == code]
        return [(row.channel_name, row.price, row.margin) for row in rows]

    task = await create_task(owner.client, unit, "Berapa marginnya?")
    for code in products:
        ask = {"product_code": code, "option_codes": [], "cost_changes": [], "new_price": 99000}
        _, draft_id = await drafted(harness, owner, task, ("request_hpp_preview", ask))
        filled = await fill(owner.client, draft_id)
        assert filled.status_code == 200, filled.text
        shown = filled.json()["preview"]["channels"]
        assert of_rule(code) == [
            (row["name"], Decimal(row["price_now"]), Decimal(row["margin_now"])) for row in shown
        ]
        assert len(shown) == 2


async def test_fill_previews_hpp_and_margins_at_todays_costs_for_cost_readers_only(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    task = await create_task(owner.client, unit, "Kalau susu oat naik 25%?")
    _, draft_id = await drafted(harness, owner, task, ("request_hpp_preview", PREVIEW))

    response = await fill(finance.client, draft_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["kind"], body["summary"]) == ("HPP_PREVIEW", None)
    preview = body["preview"]
    assert preview.pop("computed_at")
    # Besar/Es/Oat at the plan's averages: 13800.0000; oat milk 25 % dearer (32 -> 40): 150 ml x 8 more.
    # It sells at 25000 + 5000 (Besar) + 3000 (Oat); a new base price of 30000 makes it 38000.
    assert preview == {
        "product": {"code": "KOPI_SUSU", "name": "Kopi Susu Gula Aren", "kind": "RACIK"},
        "options": [
            {"code": "BESAR", "name": "Besar", "group": "UKURAN"},
            {"code": "ES", "name": "Es", "group": "SUHU"},
            {"code": "OAT", "name": "Oat", "group": "SUSU"},
        ],
        "cost_changes": [{"item_code": "SUSU_OAT", "item_name": "Susu Oat", "percent": 25}],
        "new_price": "30000",
        "current_hpp": "13800.0000",
        "what_if_hpp": "15000.0000",
        "channels": [
            {
                "code": "LANGSUNG",
                "name": "Langsung",
                "fee_percent": "0.00",
                "price_now": "33000",
                "price_new": "38000",
                "margin_now": "19200.0000",
                "margin_new": "23000.0000",
            },
            {
                "code": "PESAN_ANTAR",
                "name": "Pesan Antar",
                "fee_percent": "20.00",
                "price_now": "33000",
                "price_new": "38000",
                "margin_now": "12600.0000",
                "margin_new": "15400.0000",
            },
        ],
    }
    # Nothing was stored: the preview is a calculation, never a price, a cost or a recipe change.
    assert (
        await admin_db.fetchval(
            "SELECT avg_cost FROM app.kopi_stock_balances WHERE item_id = $1",
            uuid.UUID(menu.items["SUSU_OAT"]),
        )
        == 32
    )

    # The kasir reads the task but not its costs.
    assert error_of(await fill(kasir.client, draft_id)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.draft.fill",
        "kopi.costs.read",
    )

    # Without a new price, the margins are at today's prices; the defaults fill the groups not named.
    task = await create_task(owner.client, unit, "HPP Kopi Susu biasa")
    _, plain = await drafted(
        harness,
        owner,
        task,
        (
            "request_hpp_preview",
            {"product_code": "KOPI_SUSU", "option_codes": [], "cost_changes": [], "new_price": None},
        ),
    )
    body = (await fill(finance.client, plain)).json()["preview"]
    assert [option["code"] for option in body["options"]] == ["REGULER", "PANAS", "SAPI"]
    assert (body["current_hpp"], body["what_if_hpp"], body["new_price"]) == ("8600.0000", "8600.0000", None)
    assert [(c["price_now"], c["price_new"], c["margin_now"], c["margin_new"]) for c in body["channels"]] == [
        ("25000", None, "16400.0000", "16400.0000"),
        ("25000", None, "11400.0000", "11400.0000"),
    ]

    # An archived product makes the draft stale: it is never filled from a menu that no longer sells it.
    await archive_product(owner, menu.kopi_susu)
    assert error_of(await fill(finance.client, draft_id)) == (409, "DRAFT_STALE")


async def test_a_daily_summary_is_filled_from_the_report_for_report_readers_only(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    # One 16 oz cup in stock: two Besar make it run out (-1), which the summary names.
    menu = await sale_menu(owner, unit, admin_db, stock={"GELAS_16OZ": ("1", "1000")})
    order = await create_order(kasir.client, order_body(unit, menu.langsung, susu(menu)))
    await confirmed(kasir.client, order, "66000", "agen-konfirmasi-02")
    day = await business_day(owner.client, unit)
    task = await create_task(owner.client, unit, "Ringkas hari ini")
    _, draft_id = await drafted(
        harness, owner, task, ("draft_kopi_daily_summary", {"business_date": day, "text": SUMMARY})
    )
    row = await admin_db.fetchrow("SELECT kind, business_date, content FROM app.kopi_agent_drafts")
    assert row is not None
    content = json.loads(row["content"]) if isinstance(row["content"], str) else row["content"]
    assert (row["kind"], str(row["business_date"]), content) == ("DAILY_SUMMARY", day, {"text": SUMMARY})

    response = await fill(finance.client, draft_id)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "kind": "DAILY_SUMMARY",
        "preview": None,
        "summary": {
            "text": "Hari ini 1 pesanan, penjualan bersih Rp 66.000 setelah potongan platform Rp 0.\n"
            "HPP Rp 27.600, laba kotor Rp 38.400. Terlaris: Kopi Susu Gula Aren (2) lewat Langsung.\n"
            "Selisih kas: belum ditutup. Stok menipis: Gelas 16Oz. Waste: Rp 0.",
            "filled": SUMMARY_NAMES,
            "unfilled": [],
        },
    }

    # The kasir sees neither the draft nor its figures.
    assert await drafts_of(kasir.client, task["id"]) == []
    assert error_of(await fill(kasir.client, draft_id)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.draft.fill",
        "kopi.reports.read",
    )
    [listed] = await drafts_of(finance.client, task["id"])
    assert (listed["kind"], listed["content"]) == ("DAILY_SUMMARY", {"text": SUMMARY})


async def test_kopi_drafts_are_read_only_in_the_tasks_unit(
    harness: Harness, owner: Member, outsider: Member, unit: uuid.UUID, menu: SaleMenu
) -> None:
    task = await create_task(owner.client, unit, "Kalau susu oat naik 25%?")
    _, draft_id = await drafted(harness, owner, task, ("request_hpp_preview", PREVIEW))

    # Another unit's people learn nothing, not even that the task or the draft exists.
    assert error_of(await outsider.client.get(DRAFTS, params={"task_id": task["id"]})) == (404, "NOT_FOUND")
    assert error_of(await fill(outsider.client, draft_id)) == (404, "NOT_FOUND")
    assert error_of(await owner.client.get(DRAFTS, params={"task_id": str(uuid.uuid4())})) == (
        404,
        "NOT_FOUND",
    )
    assert error_of(await fill(owner.client, str(uuid.uuid4()))) == (404, "NOT_FOUND")
