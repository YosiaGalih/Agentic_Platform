"""Helpers for the Stock Video Business tests (docs/phase-3)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

IDEAS = "/api/v1/stock/ideas"


def idea_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "title": "Uap kopi pagi",
        "concept": "Close-up uap naik dari cangkir kopi hitam di meja kayu, cahaya pagi dari samping.",
        "shot_notes": "Lensa makro, 50 fps, latar gelap.",
        "keywords_seed": ["kopi", "uap", "pagi"],
        "target_platforms": ["adobe_stock"],
        "priority": "HIGH",
    }
    body.update(overrides)
    return body


async def create_idea(client: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await client.post(IDEAS, json=idea_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def stock_events(
    admin_db: asyncpg.Connection, resource_type: str, resource_id: uuid.UUID | str, *actions: str
) -> list[Any]:
    """A stock record's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs WHERE resource_type = $1 "
        "AND resource_id = $2 AND action = ANY($3::text[]) ORDER BY seq",
        resource_type,
        str(resource_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]
