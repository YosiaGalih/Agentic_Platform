"""Submission helpers shared by the stock submission and package tests (docs/phase-3/DESIGN.md sections 5.6
and 5.7)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

from tests.support.creative import Member
from tests.support.stock import ITEMS, create_item, facts_body, insert_clip, metadata_body

SUBMISSIONS = "/api/v1/stock/submissions"
ADOBE_RULES = "adobe_stock.video.2026-12-19"
ADOBE_ATTESTATIONS = {"CATEGORY": True, "NOT_UPSCALED": True, "NO_UNRELEASED_MARKS": True}


async def enable(admin_db: asyncpg.Connection, member: Member, key: str = "adobe_stock") -> None:
    """The marketplace on, as an Owner leaves it (Shutterstock cannot be enabled through the API while its
    category list is unverified: a test that needs it enabled stands for a later, verified rule set)."""
    await admin_db.execute(
        "INSERT INTO app.stock_platforms "
        "(business_unit_id, platform_key, is_enabled, updated_by, updated_at) "
        "VALUES ($1, $2, true, $3, now()) ON CONFLICT (business_unit_id, platform_key) "
        "DO UPDATE SET is_enabled = true",
        member.unit,
        key,
        member.user.id,
    )


async def ready_item(
    member: Member,
    admin_db: asyncpg.Connection,
    *,
    clip: dict[str, Any] | None = None,
    facts: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """An item with attested facts and a person's metadata version: (item, metadata version id)."""
    stored = await insert_clip(admin_db, member.unit, member.user.id, **(clip or {}))
    item = await create_item(member.client, stored.version_id)
    attested = await member.client.patch(
        f"{ITEMS}/{item['id']}/facts", json=facts_body(item["version"], **(facts or {}))
    )
    assert attested.status_code == 200, attested.text
    written = await member.client.post(
        f"{ITEMS}/{item['id']}/metadata-versions", json=metadata_body(**(meta or {}))
    )
    assert written.status_code == 201, written.text
    return attested.json(), written.json()["id"]


def body_for(
    item: dict[str, Any],
    metadata_version_id: str,
    *,
    platform: str = "adobe_stock",
    rules: str = ADOBE_RULES,
    attestations: dict[str, bool] | None = None,
) -> dict[str, Any]:
    return {
        "item_id": item["id"],
        "platform_key": platform,
        "metadata_version_id": metadata_version_id,
        "rule_set_version": rules,
        "attestations": ADOBE_ATTESTATIONS if attestations is None else attestations,
    }


async def request(member: Member, body: dict[str, Any], key: str | None = None) -> httpx.Response:
    return await member.client.post(
        SUBMISSIONS, json=body, headers={"Idempotency-Key": key or f"sub-{uuid.uuid4().hex}"}
    )


async def requested(member: Member, admin_db: asyncpg.Connection, **ready: Any) -> dict[str, Any]:
    """A submission waiting for approval on an enabled Adobe Stock."""
    await enable(admin_db, member)
    item, version = await ready_item(member, admin_db, **ready)
    response = await request(member, body_for(item, version))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def approve(
    client: httpx.AsyncClient, submission: dict[str, Any], digest: str | None = None
) -> httpx.Response:
    return await client.post(
        f"{SUBMISSIONS}/{submission['id']}/approve",
        json={"payload_hash": digest or submission["payload_hash"]},
    )


async def approved(owner: Member, operator: Member, admin_db: asyncpg.Connection) -> dict[str, Any]:
    submission = await requested(operator, admin_db)
    response = await approve(owner.client, submission)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def mark(
    member: Member, submission: dict[str, Any], step: str, key: str | None = None, **body: Any
) -> httpx.Response:
    return await member.client.post(
        f"{SUBMISSIONS}/{submission['id']}/mark-{step}",
        json=body,
        headers={"Idempotency-Key": key or f"mark-{uuid.uuid4().hex}"},
    )
