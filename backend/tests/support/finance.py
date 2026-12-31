"""Costs, bills, their proofs and locked months for the tests, written straight into the database."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import asyncpg

from tests.support.campaigns import HASH
from tests.support.video import DAY, insert_row

LIMIT = 2_000_000  # rupiah; more waits for somebody else (docs/phase-9/DESIGN.md section 4)
SPENT = date(2026, 12, 5)
DECEMBER = date(2026, 12, 1)
NOVEMBER = date(2026, 11, 1)


async def insert_cost(
    conn: asyncpg.Connection, unit: uuid.UUID | None, person: uuid.UUID, **values: Any
) -> uuid.UUID:
    """A paid cost of a unit, or of the whole company (``unit`` is None)."""
    cost = uuid.uuid4()
    row = {
        "id": cost,
        "business_unit_id": unit,
        "kind": "SEWA",
        "spent_on": SPENT,
        "amount": 1_500_000,
        "payee": "Pemilik ruko",
        "paid_on": SPENT,
        "payment_method": "TRANSFER",
        "status": "BOOKED",
        "approval_required": False,
        "version": 1,
        "recorded_by": person,
        "recorded_at": DAY,
        "idempotency_key": str(cost),
        "request_fingerprint": HASH,
    }
    await insert_row(conn, "expenses", row | values)
    return cost


BILL: dict[str, Any] = {"paid_on": None, "payment_method": None, "due_on": date(2026, 12, 20)}
WAITING: dict[str, Any] = {"amount": LIMIT + 1, "status": "WAITING", "approval_required": True}


async def insert_event(
    conn: asyncpg.Connection,
    unit: uuid.UUID | None,
    person: uuid.UUID,
    cost: uuid.UUID,
    kind: str,
    **values: Any,
) -> None:
    decided = kind in ("APPROVED", "DECLINED")
    row = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "expense_id": cost,
        "kind": kind,
        "note": "Belum perlu" if kind in ("DECLINED", "WITHDRAWN") else None,
        "own_request": False if decided else None,
        "step_up_at": DAY if decided else None,
        "actor_id": person,
        "created_at": DAY,
    }
    await insert_row(conn, "expense_events", row | values)


async def insert_lock(conn: asyncpg.Connection, person: uuid.UUID, month: date, **values: Any) -> None:
    row = {"month": month, "locked_by": person, "locked_at": DAY, "step_up_at": DAY}
    await insert_row(conn, "finance_period_locks", row | values)


async def insert_proof(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    person: uuid.UUID,
    purpose: str = "EXPENSE_PROOF",
    **values: Any,
) -> uuid.UUID:
    file = uuid.uuid4()
    row = {
        "id": file,
        "business_unit_id": unit,
        "purpose": purpose,
        "storage_key": f"client-documents/{unit}/{file}",
        "mime_type": "image/png",
        "sha256": HASH,
        "size_bytes": 10,
        "scan_status": "SCANNING",
        "uploaded_by": person,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "client_document_files", row | values)
    return file


async def link_proof(
    conn: asyncpg.Connection, unit: uuid.UUID | None, person: uuid.UUID, cost: uuid.UUID, file: uuid.UUID
) -> None:
    row = {
        "file_id": file,
        "business_unit_id": unit,
        "expense_id": cost,
        "added_by": person,
        "added_at": DAY,
    }
    await insert_row(conn, "expense_files", row)


async def forget_costs(admin: asyncpg.Connection) -> None:
    """Costs and locked months are of the whole company, and the tests of one database share it. Nobody can
    take them away in the application."""
    async with admin.transaction():
        await admin.execute("SET LOCAL session_replication_role = replica")
        for table in ("expense_files", "expense_events", "finance_period_locks", "expenses"):
            await admin.execute(f"DELETE FROM app.{table}")
