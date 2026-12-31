"""Campaigns, what they cost and how posts did, for the tests, written straight into the database."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import asyncpg

from tests.support.video import DAY, insert_row

HASH = "c" * 64


async def insert_campaign(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, **values: Any
) -> uuid.UUID:
    campaign = uuid.uuid4()
    row = {
        "id": campaign,
        "business_unit_id": unit,
        "name": "Promo kemarau",
        "goal": "Es kopi susu lebih sering dipesan sore hari",
        "starts_on": date(2026, 12, 1),
        "ends_on": date(2026, 12, 31),
        "planned_cost": 500_000,
        "created_by": person,
        "updated_by": person,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await insert_row(conn, "campaigns", row | values)
    return campaign


async def insert_expense(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, campaign: uuid.UUID | None, **values: Any
) -> uuid.UUID:
    expense = uuid.uuid4()
    row = {
        "id": expense,
        "business_unit_id": unit,
        "campaign_id": campaign,
        "kind": "IKLAN",
        "spent_on": date(2026, 12, 5),
        "amount": 150_000,
        "note": None,
        "recorded_by": person,
        "recorded_at": DAY,
        "idempotency_key": str(expense),
        "request_fingerprint": HASH,
        "status": "BOOKED",
        "approval_required": False,
        "version": 1,
    }
    row["paid_on"] = values.get("spent_on", row["spent_on"])  # Phase 8 records what was paid already
    await insert_row(conn, "expenses", row | values)
    return expense


async def insert_metrics(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, post: uuid.UUID, **values: Any
) -> uuid.UUID:
    reading = uuid.uuid4()
    row = {
        "id": reading,
        "business_unit_id": unit,
        "post_id": post,
        "read_on": date(2026, 12, 30),
        "views": 1200,
        "recorded_by": person,
        "recorded_at": DAY,
    }
    await insert_row(conn, "post_metrics", row | values)
    return reading
