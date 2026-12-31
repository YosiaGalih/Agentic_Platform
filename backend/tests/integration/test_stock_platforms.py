"""``/api/v1/stock/platforms`` (docs/phase-3/DESIGN.md sections 6 and 9; IMPLEMENTATION_PLAN.md Task 4): which
marketplaces a STOCK_VIDEO unit offers clips to. Every marketplace starts disabled; Owner and Administrator
enable it, and a marketplace whose rules are not verified cannot be enabled."""

from __future__ import annotations

import uuid
from datetime import timedelta

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, last_denial
from tests.support.creative import Member, member
from tests.support.stock import PLATFORMS, stock_events


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "STOCK_VIDEO")


async def _list(member: Member, unit: uuid.UUID) -> dict[str, dict[str, object]]:
    response = await member.client.get(PLATFORMS, params={"business_unit_id": str(unit)})
    assert response.status_code == 200, response.text
    return {entry["platform_key"]: entry for entry in response.json()["items"]}


async def _set(member: Member, unit: uuid.UUID, key: str, *, enabled: bool) -> httpx.Response:
    return await member.client.put(
        f"{PLATFORMS}/{key}", json={"business_unit_id": str(unit), "enabled": enabled}
    )


async def test_every_marketplace_starts_disabled_with_its_rule_set(viewer: Member) -> None:
    platforms = await _list(viewer, viewer.unit)

    assert list(platforms) == ["adobe_stock", "shutterstock"]
    assert platforms["adobe_stock"] == {
        "platform_key": "adobe_stock",
        "enabled": False,
        "enableable": True,
        "rule_set_version": "adobe_stock.video.2026-12-19",
        "verified_at": "2026-12-19",
        "stale": False,
        "updated_by": None,
        "updated_at": None,
    }
    assert (platforms["shutterstock"]["enabled"], platforms["shutterstock"]["enableable"]) == (False, False)


async def test_rules_verified_more_than_180_days_ago_are_stale(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    harness.clock.advance(timedelta(days=200))
    viewer = await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")

    platforms = await _list(viewer, viewer.unit)

    assert platforms["adobe_stock"]["stale"] is True


async def test_the_owner_enables_and_disables_a_marketplace(
    owner: Member, admin_db: asyncpg.Connection
) -> None:
    stock_unit = owner.unit

    enabled = await _set(owner, stock_unit, "adobe_stock", enabled=True)
    again = await _set(owner, stock_unit, "adobe_stock", enabled=True)

    assert enabled.status_code == again.status_code == 200, enabled.text
    body = enabled.json()
    assert (body["platform_key"], body["enabled"]) == ("adobe_stock", True)
    assert body["updated_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    assert (await _list(owner, stock_unit))["adobe_stock"]["enabled"] is True

    disabled = await _set(owner, stock_unit, "adobe_stock", enabled=False)
    assert disabled.json()["enabled"] is False
    events = await stock_events(
        admin_db, "stock_platform", "adobe_stock", "stock.platform.enabled", "stock.platform.disabled"
    )
    assert [event for event in events if event[1] == owner.user.id] == [
        ("stock.platform.enabled", owner.user.id, {"rule_set_version": "adobe_stock.video.2026-12-19"}),
        ("stock.platform.disabled", owner.user.id, {"rule_set_version": "adobe_stock.video.2026-12-19"}),
    ]


async def test_an_administrator_of_the_unit_enables_a_marketplace(admin: Member) -> None:
    response = await _set(admin, admin.unit, "adobe_stock", enabled=True)

    assert response.status_code == 200, response.text


async def test_a_marketplace_with_unverified_rules_cannot_be_enabled(
    admin: Member, admin_db: asyncpg.Connection
) -> None:
    refused = await _set(admin, admin.unit, "shutterstock", enabled=True)
    disabled = await _set(admin, admin.unit, "shutterstock", enabled=False)

    assert error_of(refused) == (409, "PLATFORM_RULES_UNVERIFIED")
    assert disabled.status_code == 200
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.stock_platforms WHERE platform_key = 'shutterstock' AND is_enabled"
        )
        == 0
    )


async def test_an_operator_reads_marketplaces_but_cannot_enable_them(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    assert (await _list(operator, operator.unit))["adobe_stock"]["enabled"] is False

    response = await _set(operator, operator.unit, "adobe_stock", enabled=True)

    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, operator.user.id) == (
        "permission_denied",
        "stock.platform.set",
        "stock.platforms.manage",
    )


async def test_finance_does_not_read_marketplaces(finance: Member) -> None:
    response = await finance.client.get(PLATFORMS, params={"business_unit_id": str(finance.unit)})

    assert error_of(response) == (403, "PERMISSION_DENIED")


async def test_marketplaces_belong_to_stock_units_and_to_the_caller_s_scope(
    admin: Member, owner: Member, business_units: dict[str, uuid.UUID]
) -> None:
    other = business_units["CLIENT_SERVICES"]

    outside = await _set(admin, other, "adobe_stock", enabled=True)
    not_stock = await _set(owner, other, "adobe_stock", enabled=True)
    listed = await owner.client.get(PLATFORMS, params={"business_unit_id": str(other)})

    assert error_of(outside) == (403, "SCOPE_DENIED")
    assert error_of(not_stock) == error_of(listed) == (409, "NOT_A_STOCK_UNIT")


async def test_an_unknown_marketplace_is_refused(admin: Member) -> None:
    response = await _set(admin, admin.unit, "pond5", enabled=True)

    assert error_of(response) == (400, "VALIDATION_FAILED")
