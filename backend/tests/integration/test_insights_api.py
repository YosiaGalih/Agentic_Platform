"""Recommendations over the API (docs/phase-6/DESIGN.md sections 5.3, 9, 11 and 13; IMPLEMENTATION_PLAN.md
Task 8): the Owner alone reads them, a snooze and a dismissal end by themselves and hold for every Owner, and
a changed threshold counts at once. Which rows raise which rule: ``test_insight_facts.py``."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.insights.catalog import RULES
from app.domains.insights.service import recommendations

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import last_denial
from tests.support.clients import unit_session
from tests.support.creative import Member, member

RECOMMENDATIONS = "/api/v1/insights/recommendations"
DISMISS = f"{RECOMMENDATIONS}/dismiss"
RULE_SETTINGS = "/api/v1/insights/rules"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


async def low_items(admin_db: asyncpg.Connection, owner: Member, count: int) -> list[str]:
    """``count`` materials with a minimum of 10 and nothing in stock, as ids in the order they are shown
    (by name)."""
    rows = await admin_db.fetch(
        "INSERT INTO app.kopi_items (id, business_unit_id, code, name, kind, base_unit, min_stock, status, "
        "created_by, created_at, updated_at) "
        "SELECT gen_random_uuid(), $1, 'BAHAN_' || n, 'Bahan ' || n, 'BAHAN', 'GRAM', 10, 'ACTIVE', $2, "
        "now(), now() FROM generate_series(1, $3::int) n RETURNING id, name",
        owner.unit,
        owner.user.id,
        count,
    )
    await admin_db.execute(
        "INSERT INTO app.kopi_stock_balances (item_id, business_unit_id, updated_at) "
        "SELECT id, business_unit_id, now() FROM app.kopi_items WHERE id = ANY($1::uuid[])",
        [row["id"] for row in rows],
    )
    return [str(row["id"]) for row in sorted(rows, key=lambda row: str(row["name"]))]


async def shown(http: httpx.AsyncClient) -> dict[str, Any]:
    response = await http.get(RECOMMENDATIONS)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def dismiss(http: httpx.AsyncClient, subject_id: str, **body: Any) -> httpx.Response:
    return await http.post(DISMISS, json={"rule": "KOPI_STOCK_LOW", "subject_id": subject_id} | body)


async def subjects_after(harness: Harness, who: Member, units: dict[str, uuid.UUID], days: float) -> set[str]:
    """What is shown ``days`` from now, without signing anyone in again."""
    async with unit_session(harness, who) as session:
        later = harness.clock.now() + timedelta(days=days)
        found = await recommendations(session, units=units, now=later)
        return {item.subject_id for item in found.items}


async def events(admin_db: asyncpg.Connection, who: Member, action: str) -> list[Any]:
    """(unit, resource, metadata) of every ``action`` of ``who``, oldest first."""
    rows = await admin_db.fetch(
        "SELECT business_unit_id, resource_id, safe_metadata FROM app.audit_logs "
        "WHERE action = $1 AND actor_user_id = $2 ORDER BY seq",
        action,
        who.user.id,
    )
    return [(row["business_unit_id"], row["resource_id"], row["safe_metadata"]) for row in rows]


# ---------------------------------------------------------------------- reading
async def test_the_owner_sees_what_needs_doing(
    owner: Member, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)

    body = await shown(owner.client)

    assert body["items"] == [
        {
            "rule": "KOPI_STOCK_LOW",
            "level": "PENTING",
            "business_unit_id": str(business_units["KOPI_RETAIL"]),
            "business_unit_code": "KOPI_RETAIL",
            "subject_id": item_id,
            "title": "Bahan 1 di bawah minimum",
            "detail": "Stok 0 gram, minimum 10 gram. Beli ± 10 gram.",
            "amount": None,
            "age_days": None,
            "link": f"/kopi/items/{item_id}",
        }
    ]
    assert body["truncated_unit_codes"] == []


async def test_more_than_fifty_of_a_unit_are_cut_with_a_note(
    owner: Member, admin_db: asyncpg.Connection
) -> None:
    ids = await low_items(admin_db, owner, 51)
    body = await shown(owner.client)
    assert [item["subject_id"] for item in body["items"]] == ids[:50]
    assert body["truncated_unit_codes"] == ["KOPI_RETAIL"]


async def test_open_days_and_low_stock_leave_room_for_the_rest(
    owner: Member, admin_db: asyncpg.Connection
) -> None:
    """A shop that uses the cashier but never closes a day has more open days than the list has places."""
    await low_items(admin_db, owner, 55)
    await admin_db.execute(
        "INSERT INTO app.kopi_cash_movements (id, business_unit_id, business_date, kind, amount, "
        "currency_code, reason, status, recorded_by, recorded_at, idempotency_key, request_fingerprint, "
        "updated_at) "
        "SELECT gen_random_uuid(), $1, current_date - 2 - n, 'KAS_KELUAR', 5000, 'IDR', 'Es batu', "
        "'TERCATAT', $2, now(), 'kas-lama-' || n, repeat('a', 64), now() FROM generate_series(1, 55) n",
        owner.unit,
        owner.user.id,
    )
    await admin_db.execute(
        "INSERT INTO app.kopi_day_closes (id, business_unit_id, business_date, expected_cash, expected_qris, "
        "expected_transfer, counted_cash, counted_qris, counted_transfer, currency_code, note, closed_by, "
        "closed_at, step_up_at, closed_by_recorder, idempotency_key, request_fingerprint) "
        "SELECT gen_random_uuid(), $1, current_date - 100 - n, 100000, 0, 0, 90000, 0, 0, 'IDR', 'Kurang', "
        "$2, now(), now(), false, 'tutup-lama-' || n, repeat('b', 64) FROM generate_series(1, 3) n",
        owner.unit,
        owner.user.id,
    )

    body = await shown(owner.client)

    rules = [item["rule"] for item in body["items"]]
    assert len(rules) == 50
    assert (rules.count("KOPI_DAY_NOT_CLOSED"), rules.count("KOPI_CASH_SHORT")) == (1, 1)
    # That shop took money from its drawer last month, sold nothing and wrote down no cost.
    assert (rules.count("FINANCE_LOSS"), rules.count("FINANCE_NO_COSTS")) == (1, 1)
    assert rules.count("KOPI_STOCK_LOW") == 46
    [days] = [item for item in body["items"] if item["rule"] == "KOPI_DAY_NOT_CLOSED"]
    assert days["title"] == "55 hari usaha belum ditutup"


@pytest.mark.parametrize(
    ("role", "unit"),
    [
        ("finance", "KOPI_RETAIL"),
        ("administrator", None),
        ("sales_cs", "CLIENT_SERVICES"),
        ("viewer_auditor", None),
    ],
)
async def test_only_the_owner_reads_or_manages_recommendations(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    admin_db: asyncpg.Connection,
    role: str,
    unit: str | None,
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)
    user, http = await signed_in(harness, seed_user, "orang-lain", (role, unit))

    change = {"rule": "KOPI_STOCK_LOW", "enabled": False, "threshold": 7, "version": 0}
    for action, permission, ask in (
        ("insights.recommendation.list", "insights.read", http.get(RECOMMENDATIONS)),
        ("insights.rule.list", "insights.read", http.get(RULE_SETTINGS)),
        ("insights.dismiss", "insights.manage", dismiss(http, item_id, kind="SNOOZE")),
        ("insights.rule.change", "insights.manage", http.put(RULE_SETTINGS, json=change)),
    ):
        response = await ask
        assert (response.status_code, response.json()["code"]) == (403, "PERMISSION_DENIED"), action
        assert await last_denial(admin_db, user.id) == ("permission_denied", action, permission)
    assert len((await shown(owner.client))["items"]) == 1


# ---------------------------------------------------------------------- snooze and dismiss
async def test_a_snooze_hides_it_for_seven_days_from_every_owner(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    first, second = await low_items(admin_db, owner, 2)
    partner = await member(harness, seed_user, business_units, "rekan", "owner", "KOPI_RETAIL")

    response = await dismiss(owner.client, first, kind="SNOOZE")

    assert response.status_code == 200, response.text
    body = await shown(partner.client)
    assert [item["subject_id"] for item in body["items"]] == [second]
    assert await subjects_after(harness, owner, business_units, 6.9) == {second}
    assert await subjects_after(harness, owner, business_units, 7.1) == {first, second}
    [(unit, _, metadata)] = await events(admin_db, owner, "insights.dismissed")
    assert unit == owner.unit
    assert metadata == {
        "rule": "KOPI_STOCK_LOW",
        "subject_id": first,
        "kind": "SNOOZE",
        "until": metadata["until"],
    }


async def test_a_dismissal_hides_it_for_ninety_days_and_says_why(
    harness: Harness, business_units: dict[str, uuid.UUID], owner: Member, admin_db: asyncpg.Connection
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)

    response = await dismiss(owner.client, item_id, kind="DISMISS", reason="  Bahan musiman  ")

    assert response.status_code == 200, response.text
    assert await subjects_after(harness, owner, business_units, 89.9) == set()
    assert await subjects_after(harness, owner, business_units, 90.1) == {item_id}
    row = await admin_db.fetchrow("SELECT reason, dismissed_by, until_at FROM app.insight_dismissals")
    assert row is not None
    assert (row["reason"], row["dismissed_by"]) == ("Bahan musiman", owner.user.id)
    assert response.json() == {"until": row["until_at"].isoformat().replace("+00:00", "Z")}
    [(*_, metadata)] = await events(admin_db, owner, "insights.dismissed")
    assert "Bahan musiman" not in json.dumps(metadata)  # the audit trail keeps no free text


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"kind": "DISMISS"}, "required"),
        ({"kind": "DISMISS", "reason": "   "}, "required"),
        ({"kind": "SNOOZE", "reason": "Nanti saja"}, "only_when_dismissed"),
    ],
    ids=["no-reason", "blank-reason", "snooze-with-reason"],
)
async def test_a_reason_belongs_to_a_dismissal(
    owner: Member, admin_db: asyncpg.Connection, body: dict[str, Any], code: str
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)
    response = await dismiss(owner.client, item_id, **body)
    assert response.status_code == 400, response.text
    assert [(e["field"], e["code"]) for e in response.json()["field_errors"]] == [("reason", code)]
    assert len((await shown(owner.client))["items"]) == 1


async def test_only_a_recommendation_that_is_shown_can_be_dismissed(
    owner: Member, admin_db: asyncpg.Connection
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)
    for body in (
        {"rule": "KOPI_STOCK_LOW", "subject_id": str(uuid.uuid4()), "kind": "SNOOZE"},
        {"rule": "KOPI_STOCK_NEGATIVE", "subject_id": item_id, "kind": "SNOOZE"},
        {"rule": "NOT_A_RULE", "subject_id": item_id, "kind": "SNOOZE"},
    ):
        response = await owner.client.post(DISMISS, json=body)
        assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND"), body
    assert (await dismiss(owner.client, item_id, kind="SNOOZE")).status_code == 200
    assert (await dismiss(owner.client, item_id, kind="SNOOZE")).status_code == 404  # already hidden
    assert await admin_db.fetchval("SELECT count(*) FROM app.insight_dismissals") == 1


# ---------------------------------------------------------------------- rules
async def rule_settings(http: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    response = await http.get(RULE_SETTINGS)
    assert response.status_code == 200, response.text
    return {row["rule"]: row for row in response.json()["items"]}


async def test_every_rule_is_on_with_its_default_until_someone_changes_it(owner: Member) -> None:
    listed = await rule_settings(owner.client)
    assert list(listed) == list(RULES)
    assert listed["KOPI_THIN_MARGIN"] == {
        "rule": "KOPI_THIN_MARGIN",
        "business_unit_code": "KOPI_RETAIL",
        "level": "PERIKSA",
        "enabled": True,
        "threshold": 30,
        "default": 30,
        "minimum": 0,
        "maximum": 90,
        "version": 0,
    }
    assert listed["KOPI_STOCK_NEGATIVE"]["threshold"] is None


async def test_a_changed_threshold_applies_at_once_and_is_audited(
    owner: Member, admin_db: asyncpg.Connection
) -> None:
    [item_id] = await low_items(admin_db, owner, 1)
    await admin_db.execute(
        "INSERT INTO app.kopi_stock_movements (id, business_unit_id, item_id, business_date, kind, quantity, "
        "unit_cost, value, on_hand_after, avg_after, source_type, source_id, recorded_by, created_at) "
        "SELECT gen_random_uuid(), $1, $2, current_date - used.ago, 'PEMAKAIAN_PESANAN', used.quantity, 0, "
        "0, 0, 0, 'ORDER', gen_random_uuid(), $3, now() "
        "FROM (VALUES (20, -9), (3, -1400)) used (ago, quantity)",
        owner.unit,
        uuid.UUID(item_id),
        owner.user.id,
    )
    [before] = (await shown(owner.client))["items"]
    assert before["detail"].endswith("Beli ± 700 gram.")  # 100 a day, for 7 days

    saved = await owner.client.put(
        RULE_SETTINGS, json={"rule": "KOPI_STOCK_LOW", "enabled": True, "threshold": 14, "version": 0}
    )

    assert saved.status_code == 200, saved.text
    assert (saved.json()["threshold"], saved.json()["version"]) == (14, 1)
    [after] = (await shown(owner.client))["items"]
    assert after["detail"].endswith("Beli ± 1.400 gram.")
    off = await owner.client.put(
        RULE_SETTINGS, json={"rule": "KOPI_STOCK_LOW", "enabled": False, "threshold": 14, "version": 1}
    )
    assert off.status_code == 200, off.text
    assert (await shown(owner.client))["items"] == []
    again = await owner.client.put(
        RULE_SETTINGS, json={"rule": "KOPI_STOCK_LOW", "enabled": False, "threshold": 14, "version": 2}
    )
    assert (again.status_code, again.json()["version"]) == (200, 2)  # nothing changed, nothing recorded
    changes = await events(admin_db, owner, "insights.rule.changed")
    assert [(resource, metadata) for _, resource, metadata in changes] == [
        (
            "KOPI_STOCK_LOW",
            {"from": {"enabled": True, "threshold": 7}, "to": {"enabled": True, "threshold": 14}},
        ),
        (
            "KOPI_STOCK_LOW",
            {"from": {"enabled": True, "threshold": 14}, "to": {"enabled": False, "threshold": 14}},
        ),
    ]


async def test_a_rule_changed_by_someone_else_is_not_overwritten(owner: Member) -> None:
    body = {"rule": "KOPI_THIN_MARGIN", "enabled": True, "threshold": 20, "version": 0}
    assert (await owner.client.put(RULE_SETTINGS, json=body)).status_code == 200
    stale = await owner.client.put(RULE_SETTINGS, json=body | {"threshold": 40})
    assert (stale.status_code, stale.json()["code"]) == (409, "VERSION_CONFLICT")
    assert (await rule_settings(owner.client))["KOPI_THIN_MARGIN"]["threshold"] == 20


async def test_two_owners_changing_a_rule_for_the_first_time_at_once(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], owner: Member
) -> None:
    partner = await member(harness, seed_user, business_units, "rekan", "owner", "KOPI_RETAIL")
    body = {"rule": "KOPI_THIN_MARGIN", "enabled": True, "threshold": 20, "version": 0}
    answers = await asyncio.gather(
        owner.client.put(RULE_SETTINGS, json=body),
        partner.client.put(RULE_SETTINGS, json=body | {"threshold": 40}),
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    [saved] = [answer.json() for answer in answers if answer.status_code == 200]
    assert (await rule_settings(owner.client))["KOPI_THIN_MARGIN"]["threshold"] == saved["threshold"]


@pytest.mark.parametrize(
    ("rule", "threshold", "code"),
    [
        ("KOPI_THIN_MARGIN", 91, "out_of_range"),
        ("STOCK_REVIEW_STALE", 6, "out_of_range"),
        ("KOPI_CASH_SHORT", None, "out_of_range"),
        ("KOPI_STOCK_NEGATIVE", 5, "not_applicable"),
    ],
)
async def test_a_threshold_stays_inside_the_bounds_in_code(
    owner: Member, rule: str, threshold: int | None, code: str
) -> None:
    response = await owner.client.put(
        RULE_SETTINGS, json={"rule": rule, "enabled": True, "threshold": threshold, "version": 0}
    )
    assert response.status_code == 400, response.text
    assert [(e["field"], e["code"]) for e in response.json()["field_errors"]] == [("threshold", code)]


async def test_there_is_no_rule_to_add(owner: Member) -> None:
    response = await owner.client.put(
        RULE_SETTINGS, json={"rule": "DELETE_EVERYTHING", "enabled": True, "threshold": 1, "version": 0}
    )
    assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND")
