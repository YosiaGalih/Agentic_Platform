"""Database-level defences of the Phase 5 Kopi tables (docs/phase-5/DESIGN.md section 8), proven as the real
roles: ``kbt_test_app`` (API), ``kbt_test_media`` and ``kbt_test_agent_worker``.

* Every Kopi table has row-level security by business unit, and composite foreign keys keep a row's references
  inside its unit (a recipe never names an item of another unit).
* Money is whole rupiah in IDR; quantities are never zero on a movement; fees and promos stay in bounds.
* Stock movements, goods received, waste, production batches and published versions are appended and never
  changed or deleted, by any role; a stock balance is never removed; an active recipe's content never changes;
  a cash entry keeps its amount and is reversed once; a stock count is decided once.
* The API inserts only the rows its commands start with; the media and agent workers read no Kopi table.
* Orders (Task 8): lines and their options change only while the order is a draft; an order is numbered and
  priced once, at confirmation, and moves only along its state machine; ``pay_later`` and the customer of a
  confirmed order change only when it is finished; transitions and discount decisions are appended.
* Money (Task 10): a payment keeps its amount, method, order and date, is reversed once and never removed;
  QRIS and transfer payments name a reference; a refund keeps its amount, is decided once and moves only along
  its state machine; a paid-out transfer refund names its reference; refund transitions are appended.
* Day close (Task 12): one per unit and business date, whole rupiah, a difference explained by a note, never
  changed or removed; once a day is closed, no role inserts or changes an order, payment, cash entry, stock
  movement, receipt, waste entry or production batch of that date, nor pays out a refund on it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "c" * 64
ACTIVATE = (
    "UPDATE app.kopi_recipes SET status = 'ACTIVE', activated_by = $2, activated_at = now() WHERE id = $1"
)
DAY = date(2026, 12, 23)
KOPI_TABLES = (
    "kopi_settings",
    "kopi_items",
    "kopi_stock_balances",
    "kopi_products",
    "kopi_suppliers",
    "kopi_channels",
    "kopi_channel_fees",
    "kopi_channel_promos",
    "kopi_discount_policies",
    "kopi_product_prices",
    "kopi_product_channel_prices",
    "kopi_option_prices",
    "kopi_recipes",
    "kopi_recipe_lines",
    "kopi_option_groups",
    "kopi_options",
    "kopi_option_recipe_lines",
    "kopi_stock_movements",
    "kopi_purchase_receipts",
    "kopi_purchase_receipt_lines",
    "kopi_receipt_voids",
    "kopi_waste_entries",
    "kopi_production_batches",
    "kopi_stock_counts",
    "kopi_stock_count_lines",
    "kopi_cash_movements",
    "kopi_customers",
    "kopi_orders",
    "kopi_order_lines",
    "kopi_order_line_options",
    "kopi_order_transitions",
    "kopi_discount_approvals",
    "kopi_order_counters",
    "kopi_payments",
    "kopi_refunds",
    "kopi_refund_transitions",
    "kopi_day_closes",
    "kopi_marketplace_payouts",
    "kopi_agent_drafts",
)
# What the agent worker reads (docs/phase-5/IMPLEMENTATION_PLAN.md Task 15): the codes, kinds and states the
# drafting tools re-check, and the cut-off hour for the business date. No name, cost, price, stock or person:
# the run's snapshot (made by the API) already holds the names the model was shown.
AGENT_COLUMNS = {
    "kopi_products": ("id", "business_unit_id", "code", "kind", "status"),
    "kopi_items": ("id", "business_unit_id", "code", "status"),
    "kopi_recipes": ("id", "business_unit_id", "product_id", "purpose", "status"),
    "kopi_options": ("id", "business_unit_id", "recipe_id", "code"),
    "kopi_settings": ("business_unit_id", "day_cutoff_hour"),
}
CLOSED = DAY - timedelta(days=1)  # the day every seeded unit has closed; the seeded rows of DAY stay open
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
Duplicate = asyncpg.exceptions.UniqueViolationError


async def _connect(url: str) -> asyncpg.Connection:
    conn = await asyncpg.connect(url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    return conn


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.app_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def agent_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.agent_worker_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def media_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.media_url)
    try:
        yield conn
    finally:
        await conn.close()


async def _in_unit(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    """Row-level security context of the current transaction (as ``RlsContext`` sets it)."""
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, true)", "{" + ",".join(str(u) for u in units) + "}"
    )


def _value(value: Any) -> Any:
    """``"now"`` stands for the current time."""
    return datetime.now(UTC) if value == "now" else value


async def _insert(conn: asyncpg.Connection, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(
        f"INSERT INTO app.{table} ({columns}) VALUES ({params})", *[_value(v) for v in row.values()]
    )


async def _user(admin_db: asyncpg.Connection, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp', $4, now(), now())",
        user_id,
        f"{name}-{user_id}@kbt.test",
        name.title(),
        f"sub-{name}-{user_id}",
    )
    return user_id


def _item(unit: uuid.UUID, user: uuid.UUID, code: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "code": code,
        "name": code.title(),
        "kind": "BAHAN",
        "base_unit": "GRAM",
        "status": "ACTIVE",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _movement(
    unit: uuid.UUID, user: uuid.UUID, item: uuid.UUID, source: uuid.UUID, **fields: Any
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "item_id": item,
        "business_date": DAY,
        "kind": "PENERIMAAN",
        "quantity": Decimal("1000"),
        "unit_cost": Decimal("0.25"),
        "value": Decimal("250"),
        "on_hand_after": Decimal("1000"),
        "avg_after": Decimal("0.25"),
        "source_type": "RECEIPT",
        "source_id": source,
        "recorded_by": user,
        "created_at": "now",
        **fields,
    }


def _receipt_void(unit: uuid.UUID, user: uuid.UUID, receipt: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "receipt_id": receipt,
        "business_date": DAY,
        "reason": "Kelebihan nol",
        "voided_by": user,
        "voided_at": "now",
        "step_up_at": "now",
        "own_request": False,
        **fields,
    }


def _recipe(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "purpose": "PENJUALAN",
        "version_number": 1,
        "status": "DRAFT",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _cash(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "business_date": DAY,
        "kind": "MODAL_AWAL",
        "amount": Decimal("200000"),
        "reason": "Modal awal",
        "status": "TERCATAT",
        "recorded_by": user,
        "recorded_at": "now",
        "idempotency_key": f"cash-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


def _payout(unit: uuid.UUID, channel: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "channel_id": channel,
        "period_start": DAY - timedelta(days=13),
        "period_end": DAY - timedelta(days=7),
        "amount": Decimal("1250000"),
        "bank_reference": "MUTASI-2026-12-16",
        "note": None,
        "recorded_by": user,
        "recorded_at": "now",
        "idempotency_key": f"payout-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        **fields,
    }


def _day_close(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "business_date": CLOSED,
        "expected_cash": Decimal("283000"),
        "expected_qris": Decimal("51000"),
        "expected_transfer": Decimal("0"),
        "counted_cash": Decimal("280000"),
        "counted_qris": Decimal("51000"),
        "counted_transfer": Decimal("0"),
        "note": "Kurang 3000",
        "closed_by": user,
        "closed_at": "now",
        "step_up_at": "now",
        "closed_by_recorder": False,
        "idempotency_key": f"close-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        **fields,
    }


async def _seed_unit(admin: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID) -> dict[str, uuid.UUID]:
    """One row in every Kopi table of ``unit`` (an active sales recipe, a draft production recipe)."""
    ids: dict[str, uuid.UUID] = {"unit": unit}
    await _insert(admin, "kopi_settings", {"business_unit_id": unit, "updated_by": user, "updated_at": "now"})
    kopi = _item(unit, user, "KOPI")
    finished = _item(unit, user, "PJ_KOPI_BOTOL", kind="PRODUK_JADI", base_unit="PCS")
    for name, row in (("item", kopi), ("finished", finished)):
        await _insert(admin, "kopi_items", row)
        await _insert(
            admin,
            "kopi_stock_balances",
            {"item_id": row["id"], "business_unit_id": unit, "updated_at": "now"},
        )
        ids[name] = row["id"]
    for name, code, kind, stock_item in (
        ("racik", "KOPI_SUSU", "RACIK", None),
        ("stok", "KOPI_BOTOL", "STOK", finished["id"]),
    ):
        ids[name] = uuid.uuid4()
        await _insert(
            admin,
            "kopi_products",
            {
                "id": ids[name],
                "business_unit_id": unit,
                "code": code,
                "name": code.title(),
                "kind": kind,
                "stock_item_id": stock_item,
                "status": "ACTIVE",
                "created_by": user,
                "created_at": "now",
                "updated_at": "now",
            },
        )
    ids["supplier"], ids["channel"] = uuid.uuid4(), uuid.uuid4()
    base = {
        "business_unit_id": unit,
        "status": "ACTIVE",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
    }
    await _insert(admin, "kopi_suppliers", {"id": ids["supplier"], "name": "Pemasok", **base})
    await _insert(
        admin,
        "kopi_channels",
        {"id": ids["channel"], "code": "LANGSUNG", "name": "Langsung", "kind": "LANGSUNG", **base},
    )
    ids["fee"], ids["promo"], ids["policy"], ids["price"] = (uuid.uuid4() for _ in range(4))
    await _insert(
        admin,
        "kopi_channel_fees",
        {
            "id": ids["fee"],
            "business_unit_id": unit,
            "channel_id": ids["channel"],
            "version_number": 1,
            "fee_percent": Decimal("0"),
            "created_by": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_channel_promos",
        {
            "id": ids["promo"],
            "business_unit_id": unit,
            "channel_id": ids["channel"],
            "promo_percent": 30,
            "starts_on": DAY,
            "ends_on": DAY + timedelta(days=7),
            "status": "ACTIVE",
            "created_by": user,
            "created_at": "now",
            "step_up_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_discount_policies",
        {
            "id": ids["policy"],
            "business_unit_id": unit,
            "version_number": 1,
            "max_manual_percent": 10,
            "created_by": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_product_prices",
        {
            "id": ids["price"],
            "business_unit_id": unit,
            "product_id": ids["racik"],
            "version_number": 1,
            "base_price": Decimal("22000"),
            "created_by": user,
            "created_at": "now",
        },
    )
    ids["channel_price"], ids["option_price"] = uuid.uuid4(), uuid.uuid4()
    await _insert(
        admin,
        "kopi_product_channel_prices",
        {
            "id": ids["channel_price"],
            "business_unit_id": unit,
            "price_id": ids["price"],
            "channel_id": ids["channel"],
            "price": Decimal("23000"),
        },
    )
    await _insert(
        admin,
        "kopi_option_prices",
        {
            "id": ids["option_price"],
            "business_unit_id": unit,
            "price_id": ids["price"],
            "option_code": "BESAR",
            "add_on": Decimal("5000"),
        },
    )
    # The sales recipe gets its content as a draft, then is activated; the production recipe stays a draft.
    sales = _recipe(unit, user, product_id=ids["racik"])
    production = _recipe(
        unit, user, purpose="PRODUKSI", output_item_id=finished["id"], standard_yield=Decimal("10")
    )
    await _insert(admin, "kopi_recipes", sales)
    await _insert(admin, "kopi_recipes", production)
    ids["recipe"], ids["production_recipe"] = sales["id"], production["id"]
    ids["line"], ids["draft_line"], ids["group"], ids["option"], ids["option_line"] = (
        uuid.uuid4() for _ in range(5)
    )
    for line_id, recipe_id, quantity in (
        (ids["line"], sales["id"], "18"),
        (ids["draft_line"], production["id"], "100"),
    ):
        await _insert(
            admin,
            "kopi_recipe_lines",
            {
                "id": line_id,
                "business_unit_id": unit,
                "recipe_id": recipe_id,
                "item_id": kopi["id"],
                "quantity": Decimal(quantity),
                "position": 1,
            },
        )
    await _insert(
        admin,
        "kopi_option_groups",
        {
            "id": ids["group"],
            "business_unit_id": unit,
            "recipe_id": sales["id"],
            "code": "UKURAN",
            "name": "Ukuran",
            "rule": "PILIH_SATU",
            "max_select": 1,
            "position": 1,
        },
    )
    await _insert(
        admin,
        "kopi_options",
        {
            "id": ids["option"],
            "business_unit_id": unit,
            "group_id": ids["group"],
            "recipe_id": sales["id"],
            "code": "BESAR",
            "name": "Besar",
            "is_default": True,
            "position": 1,
        },
    )
    await _insert(
        admin,
        "kopi_option_recipe_lines",
        {
            "id": ids["option_line"],
            "business_unit_id": unit,
            "option_id": ids["option"],
            "recipe_id": sales["id"],
            "item_id": kopi["id"],
            "delta": Decimal("8"),
        },
    )
    await admin.execute(
        ACTIVATE,
        sales["id"],
        user,
    )
    ids["receipt"], ids["receipt_line"] = uuid.uuid4(), uuid.uuid4()
    await _insert(
        admin,
        "kopi_purchase_receipts",
        {
            "id": ids["receipt"],
            "business_unit_id": unit,
            "supplier_id": ids["supplier"],
            "received_on": DAY,
            "business_date": DAY,
            "payment_source": "TRANSFER",
            "total": Decimal("250"),
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"receipt-{ids['receipt']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_purchase_receipt_lines",
        {
            "id": ids["receipt_line"],
            "business_unit_id": unit,
            "receipt_id": ids["receipt"],
            "line_no": 1,
            "item_id": kopi["id"],
            "entered_quantity": Decimal("1000"),
            "entered_in": "BASE",
            "base_quantity": Decimal("1000"),
            "total_cost": Decimal("250"),
            "unit_cost": Decimal("0.25"),
        },
    )
    movement = _movement(unit, user, kopi["id"], ids["receipt"])
    await _insert(admin, "kopi_stock_movements", movement)
    ids["movement"] = movement["id"]
    void = _receipt_void(unit, user, ids["receipt"])
    await _insert(admin, "kopi_receipt_voids", void)
    ids["void"] = void["id"]
    ids["waste"], ids["batch"], ids["count"], ids["count_line"] = (uuid.uuid4() for _ in range(4))
    await _insert(
        admin,
        "kopi_waste_entries",
        {
            "id": ids["waste"],
            "business_unit_id": unit,
            "item_id": kopi["id"],
            "quantity": Decimal("5"),
            "reason": "Tumpah",
            "value": Decimal("1.25"),
            "business_date": DAY,
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"waste-{ids['waste']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_production_batches",
        {
            "id": ids["batch"],
            "business_unit_id": unit,
            "recipe_id": production["id"],
            "output_item_id": finished["id"],
            "batch_count": Decimal("1"),
            "standard_yield_total": Decimal("10"),
            "actual_yield": Decimal("10"),
            "consumed_value": Decimal("25"),
            "unit_cost": Decimal("2.5"),
            "business_date": DAY,
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"batch-{ids['batch']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_stock_counts",
        {
            "id": ids["count"],
            "business_unit_id": unit,
            "status": "PENDING",
            "counted_at": "now",
            "business_date": DAY,
            "requested_by": user,
            "updated_at": "now",
            "idempotency_key": f"count-{ids['count']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_stock_count_lines",
        {
            "id": ids["count_line"],
            "business_unit_id": unit,
            "count_id": ids["count"],
            "item_id": kopi["id"],
            "counted_quantity": Decimal("990"),
            "system_quantity_at_count": Decimal("995"),
        },
    )
    cash = _cash(unit, user)
    await _insert(admin, "kopi_cash_movements", cash)
    ids["cash"] = cash["id"]
    await _seed_order(admin, ids, user)
    close = _day_close(unit, user)
    await _insert(admin, "kopi_day_closes", close)
    ids["day_close"] = close["id"]
    payout = _payout(unit, ids["channel"], user)
    await _insert(admin, "kopi_marketplace_payouts", payout)
    ids["payout"] = payout["id"]
    await _seed_agent_draft(admin, ids, user)
    return ids


async def _seed_agent_draft(admin: asyncpg.Connection, ids: dict[str, uuid.UUID], user: uuid.UUID) -> None:
    """A task, an agent run on it and the HPP preview draft the run wrote."""
    unit = ids["unit"]
    ids["task"], ids["run"], ids["agent_draft"] = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin.execute(
        "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
        "VALUES ($1, $2, 'Hitung HPP', 'GENERAL', 'ASSIGNED', 3, $3)",
        ids["task"],
        unit,
        user,
    )
    await admin.execute(
        "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, status, "
        "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
        "prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, 'orchestrator', 5, "
        "'PLAN_AND_EXECUTE', 'RUNNING', $4, false, $5, $6, 'planner', 'orchestrator.v5', $6, '{}'::jsonb, "
        "now(), now())",
        ids["run"],
        unit,
        ids["task"],
        user,
        f"key-{ids['run']}",
        HASH,
    )
    await _insert(admin, "kopi_agent_drafts", _agent_draft(ids, id=ids["agent_draft"]))


def _agent_draft(ids: dict[str, uuid.UUID], **overrides: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "kind": "HPP_PREVIEW",
        "task_id": ids["task"],
        "created_by_run_id": ids["run"],
        "content": {"product_code": "KOPI_SUSU", "option_codes": [], "cost_changes": [], "new_price": None},
        "business_date": DAY,
        "created_at": "now",
    } | overrides


async def _seed_order(admin: asyncpg.Connection, ids: dict[str, uuid.UUID], user: uuid.UUID) -> None:
    """A customer, a draft order of two Kopi Susu with one option, its creation, a discount decision and the
    day's order counter."""
    unit = ids["unit"]
    ids["customer"], ids["order"], ids["order_line"], ids["line_option"] = (uuid.uuid4() for _ in range(4))
    await _insert(
        admin,
        "kopi_customers",
        {
            "id": ids["customer"],
            "business_unit_id": unit,
            "name": "Pak Budi",
            "phone": "0812345678",
            "status": "ACTIVE",
            "created_by": user,
            "created_at": "now",
            "updated_at": "now",
        },
    )
    await _insert(admin, "kopi_orders", _order(ids, user, id=ids["order"], customer_id=ids["customer"]))
    await _insert(admin, "kopi_order_lines", _order_line(ids, id=ids["order_line"]))
    await _insert(
        admin,
        "kopi_order_line_options",
        {
            "id": ids["line_option"],
            "business_unit_id": unit,
            "line_id": ids["order_line"],
            "option_id": ids["option"],
        },
    )
    ids["transition"], ids["discount_approval"] = uuid.uuid4(), uuid.uuid4()
    await _insert(
        admin,
        "kopi_order_transitions",
        {
            "id": ids["transition"],
            "business_unit_id": unit,
            "order_id": ids["order"],
            "to_status": "DRAFT",
            "actor_id": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_discount_approvals",
        {
            "id": ids["discount_approval"],
            "business_unit_id": unit,
            "order_id": ids["order"],
            "payload_hash": HASH,
            "decision": "APPROVED",
            "decided_by": user,
            "decided_at": "now",
            "step_up_at": "now",
        },
    )
    await _insert(
        admin, "kopi_order_counters", {"business_unit_id": unit, "business_date": DAY, "last_value": 1}
    )
    payment, refund = _payment(ids, user), _refund(ids, user)
    ids["payment"], ids["refund"], ids["refund_transition"] = payment["id"], refund["id"], uuid.uuid4()
    await _insert(admin, "kopi_payments", payment)
    await _insert(admin, "kopi_refunds", refund)
    await _insert(
        admin,
        "kopi_refund_transitions",
        {
            "id": ids["refund_transition"],
            "business_unit_id": unit,
            "refund_id": refund["id"],
            "to_status": "REQUESTED",
            "actor_id": user,
            "created_at": "now",
        },
    )


def _payment(ids: dict[str, uuid.UUID], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "order_id": ids["order"],
        "business_date": DAY,
        "method": "TUNAI",
        "amount": Decimal("50000"),
        "status": "TERCATAT",
        "recorded_by": user,
        "recorded_at": "now",
        "idempotency_key": f"pay-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


def _refund(ids: dict[str, uuid.UUID], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "order_id": ids["order"],
        "amount": Decimal("10000"),
        "method": "TUNAI",
        "reason": "Kopi tumpah",
        "status": "REQUESTED",
        "requested_by": user,
        "requested_at": "now",
        "idempotency_key": f"refund-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


def _order(ids: dict[str, uuid.UUID], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "business_date": DAY,
        "channel_id": ids["channel"],
        "status": "DRAFT",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _order_line(ids: dict[str, uuid.UUID], **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "order_id": ids["order"],
        "line_no": 1,
        "product_id": ids["racik"],
        "quantity": 2,
        "option_key": str(ids["option"]),
        **fields,
    }


LINE_SNAPSHOT = (
    "UPDATE app.kopi_order_lines SET product_code = 'KOPI_SUSU', product_name = 'Kopi Susu', "
    "product_kind = 'RACIK', price_id = $2, unit_price = 33000, line_total = 66000, line_promo = 0, "
    "line_discount = 0, line_net = 66000, line_fee = 0, recipe_id = $3, hpp_unit = 13800, hpp_total = 27600 "
    "WHERE id = $1"
)
OPTION_SNAPSHOT = (
    "UPDATE app.kopi_order_line_options SET option_code = 'OAT', option_name = 'Susu Oat', "
    "group_name = 'Susu', add_on = 5000 WHERE id = $1"
)
CONFIRM = (
    "UPDATE app.kopi_orders SET status = 'DIKONFIRMASI', number = $2, subtotal = 66000, promo_amount = 0, "
    "discount_amount = 0, total = 66000, fee_percent = 0, platform_fee = 0, hpp_total = 27600, "
    "confirm_idempotency_key = $3, confirm_fingerprint = $4, confirmed_by = $5, confirmed_at = now(), "
    "version = version + 1 WHERE id = $1"
)


async def _confirm(conn: asyncpg.Connection, ids: dict[str, uuid.UUID], user: uuid.UUID) -> None:
    """What the confirmation does (Task 9): price the lines and their options, then number the order."""
    await conn.execute(LINE_SNAPSHOT, ids["order_line"], ids["price"], ids["recipe"])
    await conn.execute(OPTION_SNAPSHOT, ids["line_option"])
    await conn.execute(CONFIRM, ids["order"], "PSN/20261223/0001", f"confirm-{ids['order']}", HASH, user)


@pytest.fixture
async def seeded(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    user = await _user(admin_db, "owner")
    return {
        "user": user,
        "mine": await _seed_unit(admin_db, business_units["KOPI_RETAIL"], user),
        "other": await _seed_unit(admin_db, business_units["CLIENT_SERVICES"], user),
    }


# --- row-level security and unit-bound references


async def test_every_kopi_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relname = ANY($1::text[])",
        list(KOPI_TABLES),
    )
    assert {row["relname"]: row["relrowsecurity"] for row in rows} == dict.fromkeys(KOPI_TABLES, True)


async def test_kopi_rows_of_other_units_are_invisible(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        for table in KOPI_TABLES:
            units = {r[0] for r in await app_db.fetch(f"SELECT DISTINCT business_unit_id FROM app.{table}")}
            assert units == {mine["unit"]}, table
    async with app_db.transaction():
        await _in_unit(app_db, other["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.kopi_items WHERE id = $1", mine["item"]) == 0
        assert (
            await app_db.fetchval(
                "SELECT count(*) FROM app.kopi_stock_movements WHERE id = $1", mine["movement"]
            )
            == 0
        )
    async with app_db.transaction():  # no unit context at all: nothing
        for table in KOPI_TABLES:
            assert await app_db.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table


async def test_api_cannot_write_into_another_unit(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, seeded["mine"]["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, "kopi_items", _item(seeded["other"]["unit"], seeded["user"], "SUSU"))


async def test_a_recipe_never_names_an_item_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "kopi_recipe_lines",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "recipe_id": mine["production_recipe"],
                "item_id": other["finished"],
                "quantity": Decimal("1"),
                "position": 2,
            },
        )
    with pytest.raises(ForeignKeyFailed):  # nor does a movement, a price or a channel price
        await _insert(
            admin_db,
            "kopi_stock_movements",
            _movement(mine["unit"], seeded["user"], other["item"], uuid.uuid4()),
        )
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "kopi_product_channel_prices",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "price_id": mine["price"],
                "channel_id": other["channel"],
                "price": Decimal("1000"),
            },
        )


# --- values the checks hold


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("kopi_stock_movements", "quantity", Decimal("0")),
        ("kopi_stock_movements", "quantity", Decimal("-5")),  # a receipt adds stock
        ("kopi_stock_movements", "source_type", "ORDER"),  # a receipt comes from a receipt
        ("kopi_stock_movements", "avg_after", Decimal("-1")),
    ],
)
async def test_a_movement_is_signed_by_its_kind(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], table: str, column: str, value: Any
) -> None:
    mine = seeded["mine"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            table,
            _movement(mine["unit"], seeded["user"], mine["item"], uuid.uuid4(), **{column: value}),
        )


async def test_a_receipt_is_called_off_once_in_its_own_unit_and_with_a_reason(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, user = seeded["mine"], seeded["other"], seeded["user"]
    with pytest.raises(Duplicate):
        await _insert(admin_db, "kopi_receipt_voids", _receipt_void(mine["unit"], user, mine["receipt"]))
    second = await admin_db.fetchval(
        "INSERT INTO app.kopi_purchase_receipts (id, business_unit_id, received_on, business_date, "
        "payment_source, total, recorded_by, recorded_at, idempotency_key, request_fingerprint) "
        "VALUES (gen_random_uuid(), $1, $2, $2, 'TRANSFER', 250, $3, now(), 'terima-0002', $4) RETURNING id",
        mine["unit"],
        DAY,
        user,
        HASH,
    )
    with pytest.raises(ForeignKeyFailed):
        await _insert(admin_db, "kopi_receipt_voids", _receipt_void(other["unit"], user, second))
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db, "kopi_receipt_voids", _receipt_void(mine["unit"], user, uuid.uuid4(), reason=" ")
        )


@pytest.mark.parametrize(
    "wrong",
    [
        {"source_type": "RECEIPT"},  # only a void takes received goods out again
        {"quantity": Decimal("1000"), "value": Decimal("250")},  # and it takes them out
        {"kind": "WASTE"},
    ],
)
async def test_goods_of_a_receipt_called_off_leave_for_that_reason_only(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], wrong: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    out = {
        "kind": "PENERIMAAN_BATAL",
        "source_type": "RECEIPT_VOID",
        "quantity": Decimal("-1000"),
        "value": Decimal("-250"),
        "on_hand_after": Decimal("0"),
    }
    row = _movement(mine["unit"], seeded["user"], mine["item"], mine["void"], **out)
    await _insert(admin_db, "kopi_stock_movements", row)
    with pytest.raises(CheckFailed):
        await _insert(admin_db, "kopi_stock_movements", {**row, "id": uuid.uuid4(), **wrong})


@pytest.mark.parametrize(
    ("table", "values"),
    [
        ("kopi_product_prices", {"base_price": Decimal("1500.50")}),
        ("kopi_product_prices", {"base_price": Decimal("0")}),
        ("kopi_product_prices", {"base_price": Decimal("10000001")}),
        ("kopi_channel_fees", {"fee_percent": Decimal("50.01")}),
        ("kopi_discount_policies", {"max_manual_percent": 101}),
    ],
)
async def test_prices_and_percentages_stay_in_bounds(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], table: str, values: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    rows = {
        "kopi_product_prices": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "product_id": mine["stok"],
            "version_number": 1,
            "base_price": Decimal("85000"),
            "created_by": seeded["user"],
            "created_at": "now",
        },
        "kopi_channel_fees": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "channel_id": mine["channel"],
            "version_number": 2,
            "fee_percent": Decimal("20"),
            "created_by": seeded["user"],
            "created_at": "now",
        },
        "kopi_discount_policies": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "version_number": 2,
            "max_manual_percent": 10,
            "created_by": seeded["user"],
            "created_at": "now",
        },
    }
    await _insert(admin_db, table, rows[table])  # the row itself is valid
    with pytest.raises(CheckFailed):
        await _insert(admin_db, table, {**rows[table], "id": uuid.uuid4(), "version_number": 3, **values})


async def test_finished_goods_are_system_items(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    unit, user = seeded["mine"]["unit"], seeded["user"]
    with pytest.raises(CheckFailed):  # a PJ_ code is finished goods
        await _insert(admin_db, "kopi_items", _item(unit, user, "PJ_SUSU"))
    with pytest.raises(CheckFailed):  # finished goods are counted in pieces
        await _insert(
            admin_db, "kopi_items", _item(unit, user, "PJ_SUSU", kind="PRODUK_JADI", base_unit="ML")
        )


async def test_a_promo_lasts_at_most_92_days(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            "kopi_channel_promos",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "channel_id": mine["channel"],
                "promo_percent": 10,
                "starts_on": DAY,
                "ends_on": DAY + timedelta(days=93),
                "status": "ACTIVE",
                "created_by": seeded["user"],
                "created_at": "now",
                "step_up_at": "now",
            },
        )


# --- what never changes


@pytest.mark.parametrize(
    ("table", "column", "key"),
    [
        ("kopi_stock_movements", "quantity", "movement"),
        ("kopi_purchase_receipts", "total", "receipt"),
        ("kopi_purchase_receipt_lines", "total_cost", "receipt_line"),
        ("kopi_receipt_voids", "business_date", "void"),
        ("kopi_waste_entries", "quantity", "waste"),
        ("kopi_production_batches", "actual_yield", "batch"),
        ("kopi_product_prices", "base_price", "price"),
        ("kopi_product_channel_prices", "price", "channel_price"),
        ("kopi_option_prices", "add_on", "option_price"),
        ("kopi_channel_fees", "fee_percent", "fee"),
        ("kopi_discount_policies", "max_manual_percent", "policy"),
    ],
)
async def test_records_and_published_versions_never_change_for_any_role(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    seeded: dict[str, Any],
    table: str,
    column: str,
    key: str,
) -> None:
    mine = seeded["mine"]
    update = f"UPDATE app.{table} SET {column} = {column} + 1 WHERE id = $1"
    delete = f"DELETE FROM app.{table} WHERE id = $1"
    async with app_db.transaction():  # the API has no grant on it
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(update, mine[key])
    for statement in (update, delete):  # and the guard refuses even a superuser
        with pytest.raises(Denied, match="appended"):
            await admin_db.execute(statement, mine[key])


async def test_a_stock_balance_is_never_removed(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute("DELETE FROM app.kopi_stock_balances WHERE item_id = $1", mine["item"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(  # its quantity and average move with the movements
            "UPDATE app.kopi_stock_balances SET on_hand = 1000, avg_cost = 0.25 WHERE item_id = $1",
            mine["item"],
        )
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.kopi_stock_balances WHERE item_id = $1", mine["item"])


async def test_an_active_recipe_never_changes(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    # The API replaces a draft's content (delete and insert); it never updates a line in place.
    deletes = [
        ("DELETE FROM app.kopi_recipe_lines WHERE id = $1", mine["line"]),
        ("DELETE FROM app.kopi_options WHERE id = $1", mine["option"]),
        ("DELETE FROM app.kopi_option_recipe_lines WHERE id = $1", mine["option_line"]),
        ("DELETE FROM app.kopi_option_groups WHERE id = $1", mine["group"]),
    ]
    for statement, row in deletes:
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied, match="draft recipe"):
                await app_db.execute(statement, row)
    for statement, row in [
        *deletes,
        ("UPDATE app.kopi_recipe_lines SET quantity = 20 WHERE id = $1", mine["line"]),
    ]:
        with pytest.raises(Denied, match="draft recipe"):  # nor does a superuser change it
            await admin_db.execute(statement, row)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant to update a line
            await app_db.execute("UPDATE app.kopi_recipe_lines SET quantity = 20 WHERE id = $1", mine["line"])
    with pytest.raises(Denied, match="activated recipe"):
        await admin_db.execute("UPDATE app.kopi_recipes SET waste_percent = 5 WHERE id = $1", mine["recipe"])
    async with app_db.transaction():  # a draft's content still changes
        await _in_unit(app_db, mine["unit"])
        await app_db.execute("DELETE FROM app.kopi_recipe_lines WHERE id = $1", mine["draft_line"])


async def test_one_active_recipe_per_product(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    second = _recipe(mine["unit"], seeded["user"], product_id=mine["racik"], version_number=2)
    await _insert(admin_db, "kopi_recipes", second)
    with pytest.raises(Duplicate):
        await admin_db.execute(
            ACTIVATE,
            second["id"],
            seeded["user"],
        )


async def test_recipe_statuses_move_forward_only(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="does not move"):
            await app_db.execute(
                "UPDATE app.kopi_recipes SET status = 'DRAFT', activated_by = NULL, activated_at = NULL "
                "WHERE id = $1",
                mine["recipe"],
            )


async def test_a_cash_entry_keeps_its_amount_and_is_reversed_once(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    with pytest.raises(Denied, match="keeps its amount"):
        await admin_db.execute("UPDATE app.kopi_cash_movements SET amount = 1 WHERE id = $1", mine["cash"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on the amount
            await app_db.execute("UPDATE app.kopi_cash_movements SET amount = 1 WHERE id = $1", mine["cash"])
    reverse = (
        "UPDATE app.kopi_cash_movements SET status = 'DIBALIK', reversed_by = $2, reversed_at = now(), "
        "reverse_reason = 'Salah ketik' WHERE id = $1"
    )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(reverse, mine["cash"], seeded["user"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="reversed once"):
            await app_db.execute(
                "UPDATE app.kopi_cash_movements SET status = 'TERCATAT', reversed_by = NULL, "
                "reversed_at = NULL, reverse_reason = NULL WHERE id = $1",
                mine["cash"],
            )


async def test_a_stock_count_is_decided_once(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    decide = (
        "UPDATE app.kopi_stock_counts SET status = $2, decided_by = $3, decided_at = now(), "
        "step_up_at = now(), decision_business_date = $4, decision_reason = $5 WHERE id = $1"
    )
    recount = "UPDATE app.kopi_stock_count_lines SET counted_quantity = 1 WHERE id = $1"
    with pytest.raises(Denied, match="never changes"):
        await admin_db.execute(recount, mine["count_line"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on what was counted
            await app_db.execute(recount, mine["count_line"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_stock_count_lines SET difference_at_approval = -5, value_at_approval = -1.25 "
            "WHERE id = $1",
            mine["count_line"],
        )
        await app_db.execute(decide, mine["count"], "APPROVED", user, DAY, None)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="decided once"):
            await app_db.execute(decide, mine["count"], "REJECTED", user, DAY, "Ulang")
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="pending stock count"):
            await _insert(
                app_db,
                "kopi_stock_count_lines",
                {
                    "id": uuid.uuid4(),
                    "business_unit_id": mine["unit"],
                    "count_id": mine["count"],
                    "item_id": mine["finished"],
                    "counted_quantity": Decimal("1"),
                    "system_quantity_at_count": Decimal("0"),
                },
            )


async def test_a_promo_keeps_its_terms_and_ends_once(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on its terms
            await app_db.execute(
                "UPDATE app.kopi_channel_promos SET promo_percent = 50 WHERE id = $1", mine["promo"]
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_channel_promos SET status = 'ENDED', ended_by = $2, ended_at = now(), "
            "end_step_up_at = now() WHERE id = $1",
            mine["promo"],
            user,
        )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="ends once"):
            await app_db.execute(
                "UPDATE app.kopi_channel_promos SET status = 'ACTIVE', ended_by = NULL, ended_at = NULL, "
                "end_step_up_at = NULL WHERE id = $1",
                mine["promo"],
            )


async def test_items_products_and_channels_keep_their_code_and_kind(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    for statement, row in (
        ("UPDATE app.kopi_items SET code = 'KOPI2' WHERE id = $1", mine["item"]),
        ("UPDATE app.kopi_items SET base_unit = 'ML' WHERE id = $1", mine["item"]),
        ("UPDATE app.kopi_products SET kind = 'RACIK', stock_item_id = NULL WHERE id = $1", mine["stok"]),
        ("UPDATE app.kopi_channels SET kind = 'MARKETPLACE' WHERE id = $1", mine["channel"]),
    ):
        with pytest.raises(Denied, match="keeps its code and kind"):
            await admin_db.execute(statement, row)


# --- what each role does


async def test_api_inserts_only_what_a_command_starts_with(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    rejected = [
        (
            "kopi_recipes",
            _recipe(
                mine["unit"],
                user,
                product_id=mine["racik"],
                version_number=9,
                status="ACTIVE",
                activated_by=user,
                activated_at="now",
            ),
        ),
        (
            "kopi_cash_movements",
            _cash(
                mine["unit"], user, status="DIBALIK", reversed_by=user, reversed_at="now", reverse_reason="x"
            ),
        ),
        (
            "kopi_stock_counts",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "status": "APPROVED",
                "counted_at": "now",
                "business_date": DAY,
                "requested_by": user,
                "decided_by": user,
                "decided_at": "now",
                "decision_business_date": DAY,
                "step_up_at": "now",
                "updated_at": "now",
                "idempotency_key": f"count-{uuid.uuid4()}",
                "request_fingerprint": HASH,
            },
        ),
    ]
    for table, row in rejected:
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied):
                await _insert(app_db, table, row)
    item = _item(mine["unit"], user, "SUSU", base_unit="ML")
    async with app_db.transaction():  # a new item starts with an empty balance
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_items", item)
        with pytest.raises(Denied):
            await _insert(
                app_db,
                "kopi_stock_balances",
                {
                    "item_id": item["id"],
                    "business_unit_id": mine["unit"],
                    "on_hand": Decimal("5"),
                    "updated_at": "now",
                },
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_items", {**item, "id": uuid.uuid4(), "code": "SUSU_OAT"})
        await _insert(
            app_db, "kopi_recipes", _recipe(mine["unit"], user, product_id=mine["racik"], version_number=8)
        )
        await _insert(
            app_db,
            "kopi_cash_movements",
            _cash(mine["unit"], user, kind="KAS_KELUAR", amount=Decimal("1000")),
        )


async def test_the_media_worker_reads_no_kopi_table(
    media_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    for table in KOPI_TABLES:
        async with media_db.transaction():
            await _in_unit(media_db, seeded["mine"]["unit"])
            with pytest.raises(Denied):
                await media_db.fetch(f"SELECT 1 FROM app.{table} LIMIT 1")


async def test_the_agent_worker_reads_only_codes_names_and_states_of_its_unit(
    agent_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    for table, columns in AGENT_COLUMNS.items():
        async with agent_db.transaction():
            await _in_unit(agent_db, mine["unit"])
            rows = await agent_db.fetch(f"SELECT {', '.join(columns)} FROM app.{table}")
            assert rows, table
            assert {row["business_unit_id"] for row in rows} == {mine["unit"]}, table
        async with agent_db.transaction():  # any other column of the table: refused
            await _in_unit(agent_db, mine["unit"])
            with pytest.raises(Denied):
                await agent_db.fetch(f"SELECT * FROM app.{table} LIMIT 1")
    for table in KOPI_TABLES:
        if table in AGENT_COLUMNS:
            continue
        async with agent_db.transaction():
            await _in_unit(agent_db, mine["unit"])
            with pytest.raises(Denied):
                await agent_db.fetch(f"SELECT 1 FROM app.{table} LIMIT 1")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT avg_cost FROM app.kopi_stock_balances",
        "SELECT on_hand FROM app.kopi_stock_balances",
        "SELECT min_stock FROM app.kopi_items",
        "SELECT base_price FROM app.kopi_product_prices",
        "SELECT number, total FROM app.kopi_orders",
        "SELECT name, phone FROM app.kopi_customers",
        "SELECT waste_percent FROM app.kopi_recipes",
        "SELECT rule, max_select FROM app.kopi_option_groups",
        "SELECT name FROM app.kopi_products",
        "SELECT code, name FROM app.kopi_channels",
        "SELECT content FROM app.kopi_agent_drafts",
    ],
)
async def test_the_agent_worker_never_reads_a_cost_price_stock_order_or_customer(
    agent_db: asyncpg.Connection, seeded: dict[str, Any], query: str
) -> None:
    async with agent_db.transaction():
        await _in_unit(agent_db, seeded["mine"]["unit"])
        with pytest.raises(Denied):
            await agent_db.fetch(query)


async def test_the_agent_worker_only_appends_drafts_of_its_unit(
    agent_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    draft = _agent_draft(mine, kind="DAILY_SUMMARY", content={"text": "Hari ini {{jumlah_pesanan}} pesanan."})
    async with agent_db.transaction():
        await _in_unit(agent_db, mine["unit"])
        await _insert(agent_db, "kopi_agent_drafts", draft)
    assert await admin_db.fetchval("SELECT kind FROM app.kopi_agent_drafts WHERE id = $1", draft["id"]) == (
        "DAILY_SUMMARY"
    )
    async with agent_db.transaction():  # another unit's draft: refused by row-level security
        await _in_unit(agent_db, mine["unit"])
        with pytest.raises(Denied):
            await _insert(agent_db, "kopi_agent_drafts", _agent_draft(other))
    for statement in (
        "UPDATE app.kopi_agent_drafts SET kind = 'DAILY_SUMMARY' WHERE id = $1",
        "DELETE FROM app.kopi_agent_drafts WHERE id = $1",
    ):
        async with agent_db.transaction():
            await _in_unit(agent_db, mine["unit"])
            with pytest.raises(Denied):
                await agent_db.execute(statement, mine["agent_draft"])
    for write in (
        "INSERT INTO app.kopi_items (id) VALUES (gen_random_uuid())",
        "UPDATE app.kopi_products SET name = 'Gratis'",
        "UPDATE app.kopi_stock_balances SET avg_cost = 1",
    ):
        async with agent_db.transaction():
            await _in_unit(agent_db, mine["unit"])
            with pytest.raises(Denied):
                await agent_db.execute(write)


# --- orders (Task 8)


async def test_order_lines_change_only_while_the_order_is_a_draft(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():  # a draft's lines are replaced (delete and insert)
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_order_lines", _order_line(mine, line_no=2, product_id=mine["stok"]))
        await app_db.execute("DELETE FROM app.kopi_order_lines WHERE line_no = 2")
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _confirm(app_db, mine, user)
    extra_line = _order_line(mine, line_no=2, product_id=mine["stok"], option_key="")
    for conn in (app_db, admin_db):  # every role, superusers included
        for statement, arguments in (
            ("DELETE FROM app.kopi_order_lines WHERE id = $1", (mine["order_line"],)),
            (
                "UPDATE app.kopi_order_lines SET line_discount = 1, line_net = 65999 WHERE id = $1",
                (mine["order_line"],),
            ),
            ("DELETE FROM app.kopi_order_line_options WHERE id = $1", (mine["line_option"],)),
            ("UPDATE app.kopi_order_line_options SET add_on = 0 WHERE id = $1", (mine["line_option"],)),
        ):
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied, match="draft"):
                    await conn.execute(statement, *arguments)
        async with conn.transaction():
            await _in_unit(conn, mine["unit"])
            with pytest.raises(Denied, match="draft"):
                await _insert(conn, "kopi_order_lines", {**extra_line, "id": uuid.uuid4()})
        async with conn.transaction():
            await _in_unit(conn, mine["unit"])
            with pytest.raises(Denied, match="draft"):
                await _insert(
                    conn,
                    "kopi_order_line_options",
                    {
                        "id": uuid.uuid4(),
                        "business_unit_id": mine["unit"],
                        "line_id": mine["order_line"],
                        "option_id": mine["option"],
                    },
                )


async def test_a_line_is_priced_once_and_only_at_confirmation(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    priced = {
        "product_code": "KOPI_SUSU",
        "product_name": "Kopi Susu",
        "product_kind": "RACIK",
        "price_id": mine["price"],
        "unit_price": Decimal("33000"),
        "line_total": Decimal("66000"),
        "line_promo": Decimal("0"),
        "line_discount": Decimal("0"),
        "line_net": Decimal("66000"),
        "line_fee": Decimal("0"),
        "recipe_id": mine["recipe"],
        "hpp_unit": Decimal("13800"),
        "hpp_total": Decimal("27600"),
    }
    async with app_db.transaction():  # a new line has no price yet
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="priced"):
            await _insert(app_db, "kopi_order_lines", _order_line(mine, line_no=2, option_key="", **priced))
    async with app_db.transaction():  # the price is written once
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(LINE_SNAPSHOT, mine["order_line"], mine["price"], mine["recipe"])
        with pytest.raises(Denied, match="priced once"):
            await app_db.execute(LINE_SNAPSHOT, mine["order_line"], mine["price"], mine["recipe"])
    async with app_db.transaction():  # nothing but the price changes in place
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.kopi_order_lines SET quantity = 3 WHERE id = $1", mine["order_line"]
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(OPTION_SNAPSHOT, mine["line_option"])
        with pytest.raises(Denied, match="priced once"):
            await app_db.execute(OPTION_SNAPSHOT, mine["line_option"])


async def test_line_figures_add_up(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    for wrong in (
        LINE_SNAPSHOT.replace("line_total = 66000", "line_total = 66001"),  # not price x quantity
        LINE_SNAPSHOT.replace("line_net = 66000", "line_net = 65000"),  # not total - promo - discount
        LINE_SNAPSHOT.replace("hpp_total = 27600", "hpp_total = 27000"),  # not hpp_unit x quantity
        LINE_SNAPSHOT.replace("line_fee = 0", "line_fee = 70000"),  # a fee above the line
        LINE_SNAPSHOT.replace("unit_price = 33000", "unit_price = 33000.50")
        .replace("line_total = 66000", "line_total = 66001")
        .replace("line_net = 66000", "line_net = 66001"),  # adds up, but not in whole rupiah
        LINE_SNAPSHOT.replace("recipe_id = $3", "recipe_id = NULLIF($3::uuid, $3::uuid)"),  # RACIK, no recipe
    ):
        with pytest.raises((CheckFailed, asyncpg.exceptions.DataError)):
            await admin_db.execute(wrong, mine["order_line"], mine["price"], mine["recipe"])


async def test_an_order_is_numbered_and_priced_once_at_confirmation(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():  # a draft gets no number
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="confirmation"):
            await app_db.execute(
                "UPDATE app.kopi_orders SET number = 'PSN/20261223/0009' WHERE id = $1", mine["order"]
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _confirm(app_db, mine, user)
    for conn in (app_db, admin_db):
        for change in ("number = 'PSN/20261223/0002'", "total = 60000, subtotal = 60000", "hpp_total = 0"):
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied, match="confirmation"):
                    await conn.execute(f"UPDATE app.kopi_orders SET {change} WHERE id = $1", mine["order"])
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.kopi_orders WHERE id = $1", mine["order"])


async def test_order_totals_add_up_and_numbers_have_their_format(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    await admin_db.execute(LINE_SNAPSHOT, mine["order_line"], mine["price"], mine["recipe"])
    await admin_db.execute(OPTION_SNAPSHOT, mine["line_option"])
    for wrong, number in (
        (
            CONFIRM.replace(", total = 66000", ", total = 65000"),
            "PSN/20261223/0001",
        ),  # subtotal - promo - discount
        (CONFIRM.replace("platform_fee = 0", "platform_fee = 70000"), "PSN/20261223/0001"),  # fee above total
        (CONFIRM, "PSN/2026-12-23/1"),
        (CONFIRM, "INV/20261223/0001"),
        (CONFIRM.replace("hpp_total = 27600, ", ""), "PSN/20261223/0001"),  # a snapshot left out
    ):
        with pytest.raises(CheckFailed):
            await admin_db.execute(wrong, mine["order"], number, f"confirm-{mine['order']}", HASH, user)
    with pytest.raises(CheckFailed):  # a percent discount is 1-100, whole
        await admin_db.execute(
            "UPDATE app.kopi_orders SET discount_kind = 'PERSEN', discount_value = 101 WHERE id = $1",
            mine["order"],
        )
    with pytest.raises(CheckFailed):  # a discount kind needs its value, and NONE has none
        await admin_db.execute(
            "UPDATE app.kopi_orders SET discount_kind = 'RUPIAH' WHERE id = $1", mine["order"]
        )


async def test_order_statuses_move_only_along_the_machine(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="does not move"):
            await app_db.execute(
                "UPDATE app.kopi_orders SET status = 'SELESAI', fulfilled_by = $2, fulfilled_at = now() "
                "WHERE id = $1",
                mine["order"],
                user,
            )
    async with app_db.transaction():  # a draft waits for a discount decision and comes back
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_orders SET status = 'MENUNGGU_DISKON' WHERE id = $1", mine["order"]
        )
        await app_db.execute("UPDATE app.kopi_orders SET status = 'DRAFT' WHERE id = $1", mine["order"])
        await _confirm(app_db, mine, user)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="does not move"):
            await app_db.execute("UPDATE app.kopi_orders SET status = 'DRAFT' WHERE id = $1", mine["order"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_orders SET status = 'SELESAI', fulfilled_by = $2, fulfilled_at = now() "
            "WHERE id = $1",
            mine["order"],
            user,
        )
    async with app_db.transaction():  # a finished order is never cancelled (a refund corrects it)
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="does not move"):
            await app_db.execute(
                "UPDATE app.kopi_orders SET status = 'DIBATALKAN', cancelled_by = $2, cancelled_at = now(), "
                "cancel_reason = 'Salah', cancel_stock = 'SUDAH_DIBUAT' WHERE id = $1",
                mine["order"],
                user,
            )


async def test_a_cancelled_confirmed_order_says_what_happened_to_its_stock(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    await _confirm(admin_db, mine, user)
    cancel = (
        "UPDATE app.kopi_orders SET status = 'DIBATALKAN', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Pelanggan batal'{stock} WHERE id = $1"
    )
    with pytest.raises(CheckFailed):
        await admin_db.execute(cancel.format(stock=""), mine["order"], user)
    await admin_db.execute(cancel.format(stock=", cancel_stock = 'BELUM_DIBUAT'"), mine["order"], user)


async def test_pay_later_and_the_customer_change_only_when_a_confirmed_order_is_finished(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():  # a draft changes its customer freely
        await _in_unit(app_db, mine["unit"])
        await app_db.execute("UPDATE app.kopi_orders SET customer_id = NULL WHERE id = $1", mine["order"])
        await app_db.execute(
            "UPDATE app.kopi_orders SET customer_id = $2 WHERE id = $1", mine["order"], mine["customer"]
        )
        with pytest.raises(Denied, match="finished"):
            await app_db.execute("UPDATE app.kopi_orders SET pay_later = true WHERE id = $1", mine["order"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _confirm(app_db, mine, user)
    for change in (
        "customer_id = NULL",
        "pay_later = true",
        "note = 'Ubah'",
        "discount_kind = 'PERSEN', discount_value = 5",
    ):
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied):
                await app_db.execute(f"UPDATE app.kopi_orders SET {change} WHERE id = $1", mine["order"])
    with pytest.raises(CheckFailed):  # pay later needs a recorded customer
        await admin_db.execute(
            "UPDATE app.kopi_orders SET status = 'SELESAI', fulfilled_by = $2, fulfilled_at = now(), "
            "pay_later = true, customer_id = NULL WHERE id = $1",
            mine["order"],
            user,
        )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_orders SET status = 'SELESAI', fulfilled_by = $2, fulfilled_at = now(), "
            "pay_later = true WHERE id = $1",
            mine["order"],
            user,
        )


@pytest.mark.parametrize(
    ("table", "change", "key"),
    [
        ("kopi_order_transitions", "reason = 'x'", "transition"),
        ("kopi_discount_approvals", "decision = 'REJECTED', reason = 'x'", "discount_approval"),
        ("kopi_refund_transitions", "reason = 'x'", "refund_transition"),
    ],
)
async def test_order_transitions_and_discount_decisions_are_appended(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    seeded: dict[str, Any],
    table: str,
    change: str,
    key: str,
) -> None:
    mine = seeded["mine"]
    update = f"UPDATE app.{table} SET {change} WHERE id = $1"
    delete = f"DELETE FROM app.{table} WHERE id = $1"
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(update, mine[key])
    for statement in (update, delete):
        with pytest.raises(Denied, match="appended"):
            await admin_db.execute(statement, mine[key])


async def test_an_order_transition_is_a_legal_move(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            "kopi_order_transitions",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "order_id": mine["order"],
                "from_status": "SELESAI",
                "to_status": "DRAFT",
                "actor_id": user,
                "created_at": "now",
            },
        )


async def test_an_order_never_names_a_record_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, user = seeded["mine"], seeded["other"], seeded["user"]
    for row in (
        _order(mine, user, channel_id=other["channel"]),
        _order(mine, user, customer_id=other["customer"]),
    ):
        with pytest.raises(ForeignKeyFailed):
            await _insert(admin_db, "kopi_orders", row)
    with pytest.raises(ForeignKeyFailed):
        await _insert(admin_db, "kopi_order_lines", _order_line(mine, line_no=2, product_id=other["racik"]))


async def test_api_starts_orders_customers_and_counters_as_new(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    customer = {
        "id": uuid.uuid4(),
        "business_unit_id": mine["unit"],
        "name": "Bu Rina",
        "status": "ARCHIVED",
        "created_by": user,
        "created_at": "now",
        "archived_by": user,
        "archived_at": "now",
        "updated_at": "now",
    }
    for table, row in (
        ("kopi_customers", customer),
        (
            "kopi_orders",
            _order(mine, user, status="DIBATALKAN", cancelled_by=user, cancelled_at="now", cancel_reason="x"),
        ),
        (
            "kopi_order_counters",
            {"business_unit_id": mine["unit"], "business_date": DAY + timedelta(days=1), "last_value": 7},
        ),
    ):
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied):
                await _insert(app_db, table, row)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(
            app_db,
            "kopi_customers",
            {**customer, "status": "ACTIVE", "archived_by": None, "archived_at": None},
        )
        await _insert(app_db, "kopi_orders", _order(mine, user))
        await _insert(
            app_db,
            "kopi_orders",
            _order(
                mine, user, status="MENUNGGU_DISKON", discount_kind="PERSEN", discount_value=Decimal("15")
            ),
        )
        await _insert(
            app_db,
            "kopi_order_counters",
            {"business_unit_id": mine["unit"], "business_date": DAY + timedelta(days=1), "last_value": 1},
        )


# --- money (Task 10)

REVERSE_PAYMENT = (
    "UPDATE app.kopi_payments SET status = 'DIBALIK', reversed_by = $2, reversed_at = now(), "
    "reverse_reason = 'Salah catat', version = version + 1 WHERE id = $1"
)
APPROVE_REFUND = (
    "UPDATE app.kopi_refunds SET status = 'APPROVED', decided_by = $2, decided_at = now(), "
    "step_up_at = now(), version = version + 1 WHERE id = $1"
)


async def test_a_payment_keeps_its_amount_and_is_reversed_once(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    for change in ("amount = 1", "method = 'QRIS', reference = 'QR-1'", "business_date = business_date + 1"):
        with pytest.raises(Denied, match="keeps its amount"):
            await admin_db.execute(f"UPDATE app.kopi_payments SET {change} WHERE id = $1", mine["payment"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on the amount
            await app_db.execute("UPDATE app.kopi_payments SET amount = 1 WHERE id = $1", mine["payment"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(REVERSE_PAYMENT, mine["payment"], user)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="reversed once"):
            await app_db.execute(
                "UPDATE app.kopi_payments SET status = 'TERCATAT', reversed_by = NULL, reversed_at = NULL, "
                "reverse_reason = NULL WHERE id = $1",
                mine["payment"],
            )
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.kopi_payments WHERE id = $1", mine["payment"])


async def test_qris_and_transfer_payments_name_a_reference(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    for method in ("QRIS", "TRANSFER"):
        with pytest.raises(CheckFailed):
            await _insert(admin_db, "kopi_payments", _payment(mine, user, method=method))
        await _insert(admin_db, "kopi_payments", _payment(mine, user, method=method, reference="REF-1"))
    for amount in (Decimal("0"), Decimal("1.5")):
        with pytest.raises(CheckFailed):
            await _insert(admin_db, "kopi_payments", _payment(mine, user, amount=amount))


async def test_a_refund_keeps_its_amount_and_moves_along_its_machine(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    with pytest.raises(Denied, match="keeps its amount"):
        await admin_db.execute("UPDATE app.kopi_refunds SET amount = 1 WHERE id = $1", mine["refund"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="state machine"):  # the money never leaves unapproved
            await app_db.execute(
                "UPDATE app.kopi_refunds SET status = 'COMPLETED', completed_by = $2, completed_at = now(), "
                "completed_business_date = $3 WHERE id = $1",
                mine["refund"],
                user,
                DAY,
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(APPROVE_REFUND, mine["refund"], user)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="decided once"):
            await app_db.execute(
                "UPDATE app.kopi_refunds SET decided_by = $2 WHERE id = $1", mine["refund"], uuid.uuid4()
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="state machine"):
            await app_db.execute(
                "UPDATE app.kopi_refunds SET status = 'REQUESTED' WHERE id = $1", mine["refund"]
            )
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.kopi_refunds WHERE id = $1", mine["refund"])


async def test_a_paid_out_transfer_refund_names_its_reference(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    refund = _refund(mine, user, method="TRANSFER")
    await _insert(admin_db, "kopi_refunds", refund)
    await admin_db.execute(APPROVE_REFUND, refund["id"], user)
    complete = (
        "UPDATE app.kopi_refunds SET status = 'COMPLETED', completed_by = $2, completed_at = now(), "
        "completed_business_date = $3{reference} WHERE id = $1"
    )
    with pytest.raises(CheckFailed):
        await admin_db.execute(complete.format(reference=""), refund["id"], user, DAY)
    await admin_db.execute(complete.format(reference=", reference = 'TRF-9'"), refund["id"], user, DAY)
    with pytest.raises(CheckFailed):  # a rejection names its reason
        await _insert(
            admin_db,
            "kopi_refunds",
            _refund(mine, user, status="REJECTED", decided_by=user, decided_at="now", step_up_at="now"),
        )


async def test_money_never_names_an_order_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, user = seeded["mine"], seeded["other"], seeded["user"]
    with pytest.raises(ForeignKeyFailed):
        await _insert(admin_db, "kopi_payments", _payment(mine, user, order_id=other["order"]))
    with pytest.raises(ForeignKeyFailed):
        await _insert(admin_db, "kopi_refunds", _refund(mine, user, order_id=other["order"]))


async def test_api_starts_payments_and_refunds_as_new(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    for table, row in (
        (
            "kopi_payments",
            _payment(mine, user, status="DIBALIK", reversed_by=user, reversed_at="now", reverse_reason="x"),
        ),
        (
            "kopi_refunds",
            _refund(mine, user, status="APPROVED", decided_by=user, decided_at="now", step_up_at="now"),
        ),
    ):
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied):
                await _insert(app_db, table, row)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_payments", _payment(mine, user))
        await _insert(app_db, "kopi_refunds", _refund(mine, user))


# --- the cash drawer and day close (Task 12)

DAY_GUARDED = {
    "kopi_orders": "business_date",
    "kopi_payments": "business_date",
    "kopi_cash_movements": "business_date",
    "kopi_stock_movements": "business_date",
    "kopi_purchase_receipts": "business_date",
    "kopi_receipt_voids": "business_date",
    "kopi_waste_entries": "business_date",
    "kopi_production_batches": "business_date",
    "kopi_refunds": "completed_business_date",
}
COMPLETE_REFUND = (
    "UPDATE app.kopi_refunds SET status = 'COMPLETED', completed_by = $2, completed_at = now(), "
    "completed_business_date = $3, version = version + 1 WHERE id = $1"
)


async def test_every_dated_record_is_held_by_its_day_close(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        "SELECT c.relname, encode(t.tgargs, 'escape') AS args, t.tgtype FROM pg_trigger t "
        "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid "
        "WHERE p.proname = 'guard_kopi_day_open' AND NOT t.tgisinternal"
    )
    assert {row["relname"]: row["args"].removesuffix("\\000") for row in rows} == DAY_GUARDED
    for row in rows:  # BEFORE, row level, on INSERT and UPDATE
        assert row["tgtype"] & 0b10111 == 0b10111, row["relname"]


async def test_a_closed_day_takes_no_new_or_changed_rows_for_any_role(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    closing, still_open = DAY + timedelta(days=2), DAY + timedelta(days=3)
    order = _order(mine, user, business_date=closing)
    await _insert(admin_db, "kopi_orders", order)
    payment = _payment({**mine, "order": order["id"]}, user, business_date=closing)
    await _insert(admin_db, "kopi_payments", payment)
    await admin_db.execute(APPROVE_REFUND, mine["refund"], user)
    await _insert(admin_db, "kopi_day_closes", _day_close(mine["unit"], user, business_date=closing))
    # Another unit closing a later day freezes nothing of this unit.
    await _insert(
        admin_db, "kopi_day_closes", _day_close(seeded["other"]["unit"], user, business_date=still_open)
    )

    late_payment = _payment({**mine, "order": order["id"]}, user, business_date=closing)
    late_cash = _cash(mine["unit"], user, business_date=closing)
    attempts = (
        ("UPDATE app.kopi_orders SET note = 'Tambah gula' WHERE id = $1", (order["id"],)),
        (REVERSE_PAYMENT, (payment["id"], user)),
        (COMPLETE_REFUND, (mine["refund"], user, closing)),
    )
    for conn in (app_db, admin_db):
        for statement, arguments in attempts:
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied, match="is closed"):
                    await conn.execute(statement, *arguments)
        for table, row in (("kopi_payments", late_payment), ("kopi_cash_movements", late_cash)):
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied, match="is closed"):
                    await _insert(conn, table, {**row, "id": uuid.uuid4()})
    async with app_db.transaction():  # the next day is still open
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_payments", {**late_payment, "business_date": still_open})
        await _insert(app_db, "kopi_cash_movements", {**late_cash, "business_date": still_open})
        await app_db.execute(COMPLETE_REFUND, mine["refund"], user, still_open)
        await app_db.execute(REVERSE_PAYMENT, mine["payment"], user)  # dated DAY, which is open


async def test_a_day_is_closed_once_and_its_close_never_changes(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    with pytest.raises(Duplicate):
        await _insert(admin_db, "kopi_day_closes", _day_close(mine["unit"], user))
    update = "UPDATE app.kopi_day_closes SET note = 'Ubah' WHERE id = $1"
    async with app_db.transaction():  # the API has no grant on it
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(update, mine["day_close"])
    for statement in (update, "DELETE FROM app.kopi_day_closes WHERE id = $1"):
        with pytest.raises(Denied, match="appended"):
            await admin_db.execute(statement, mine["day_close"])


@pytest.mark.parametrize(
    "fields",
    [
        {"counted_cash": Decimal("-1")},
        {"counted_qris": Decimal("1.5")},
        {"expected_transfer": Decimal("0.5")},
        {"note": None},  # a difference is explained
        {"note": "   "},
        {"currency_code": "USD"},
    ],
)
async def test_a_day_close_counts_whole_rupiah_and_explains_a_difference(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], fields: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            "kopi_day_closes",
            _day_close(mine["unit"], user, business_date=DAY + timedelta(days=5), **fields),
        )


async def test_a_day_close_without_a_difference_needs_no_note(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(
            app_db,
            "kopi_day_closes",
            _day_close(
                mine["unit"],
                user,
                business_date=DAY + timedelta(days=6),
                counted_cash=Decimal("283000"),
                note=None,
            ),
        )
        # The drawer may be expected to hold less than nothing (more paid out than taken): counted is never.
        await _insert(
            app_db,
            "kopi_day_closes",
            _day_close(
                mine["unit"],
                user,
                business_date=DAY + timedelta(days=7),
                expected_cash=Decimal("-5000"),
                counted_cash=Decimal("0"),
            ),
        )


# --- marketplace payouts (Task 13)


async def test_a_payout_is_recorded_once_and_never_changed(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    for statement in (
        "UPDATE app.kopi_marketplace_payouts SET amount = 1 WHERE id = $1",
        "DELETE FROM app.kopi_marketplace_payouts WHERE id = $1",
    ):
        for conn in (app_db, admin_db):
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied):
                    await conn.execute(statement, mine["payout"])
    payout = _payout(mine["unit"], mine["channel"], seeded["user"], idempotency_key="payout-same")
    await _insert(admin_db, "kopi_marketplace_payouts", payout)
    with pytest.raises(Duplicate):
        await _insert(
            admin_db,
            "kopi_marketplace_payouts",
            _payout(mine["unit"], mine["channel"], seeded["user"], idempotency_key="payout-same"),
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"amount": Decimal("-1")},
        {"amount": Decimal("1000.50")},
        {"period_start": DAY, "period_end": DAY - timedelta(days=1)},
        {"period_start": DAY - timedelta(days=62), "period_end": DAY},
        {"bank_reference": "  "},
        {"note": " "},
        {"currency_code": "USD"},
    ],
)
async def test_a_payout_is_whole_rupiah_over_at_most_62_days(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], fields: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            "kopi_marketplace_payouts",
            _payout(mine["unit"], mine["channel"], seeded["user"], **fields),
        )


async def test_a_payout_names_a_channel_of_its_own_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "kopi_marketplace_payouts",
            _payout(seeded["mine"]["unit"], seeded["other"]["channel"], seeded["user"]),
        )
    sixty_two = _payout(
        seeded["mine"]["unit"],
        seeded["mine"]["channel"],
        seeded["user"],
        period_start=DAY - timedelta(days=61),
        period_end=DAY,
    )
    await _insert(admin_db, "kopi_marketplace_payouts", sixty_two)


# --- agent drafts (Task 15)


async def test_an_agent_draft_is_never_changed_or_removed_by_any_role(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    for statement in (
        "UPDATE app.kopi_agent_drafts SET content = '{}'::jsonb WHERE id = $1",
        "DELETE FROM app.kopi_agent_drafts WHERE id = $1",
    ):
        for conn in (app_db, admin_db):
            async with conn.transaction():
                await _in_unit(conn, mine["unit"])
                with pytest.raises(Denied):
                    await conn.execute(statement, mine["agent_draft"])
    async with app_db.transaction():  # the API reads drafts and never writes one
        await _in_unit(app_db, mine["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.kopi_agent_drafts") == 1
        with pytest.raises(Denied):
            await _insert(app_db, "kopi_agent_drafts", _agent_draft(mine))


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "PRICE_CHANGE"},
        {"content": ["KOPI_SUSU"]},
        {"content": {"text": "x" * 8200}},
    ],
)
async def test_an_agent_draft_is_one_of_two_kinds_and_a_small_object(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], fields: dict[str, Any]
) -> None:
    with pytest.raises(CheckFailed):
        await _insert(admin_db, "kopi_agent_drafts", _agent_draft(seeded["mine"], **fields))


async def test_an_agent_draft_names_a_task_and_a_run_of_its_own_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    for fields in ({"task_id": other["task"]}, {"created_by_run_id": other["run"]}):
        with pytest.raises(ForeignKeyFailed):
            await _insert(admin_db, "kopi_agent_drafts", _agent_draft(mine, **fields))
