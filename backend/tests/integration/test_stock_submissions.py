"""Stock submissions: request, step-up approval, decline, withdraw and the marketplace statuses a person
records (docs/phase-3/DESIGN.md sections 5.5 and 5.6; IMPLEMENTATION_PLAN.md Task 6)."""

from __future__ import annotations

import dataclasses
import re
import uuid
from datetime import timedelta
from types import MappingProxyType

import asyncpg
import httpx
import pytest
from app.domains.stock import submissions
from app.domains.stock.rules import PlatformKey

from tests.conftest import Harness, SeedUser, TestDatabase, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import Member, member, released_together
from tests.support.stock import (
    ITEMS,
    create_item,
    facts_body,
    insert_agent_metadata,
    insert_clip,
    metadata_body,
    stock_events,
)
from tests.support.stock_submissions import (
    ADOBE_ATTESTATIONS,
    ADOBE_RULES,
    SUBMISSIONS,
    approve,
    approved,
    body_for,
    enable,
    mark,
    ready_item,
    request,
    requested,
)

REQUESTED = "stock.submission.requested"
APPROVED = "stock.submission.approved"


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


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


# ---------------------------------------------------------------------- helpers
async def stale(harness: Harness, who: Member) -> httpx.AsyncClient:
    """``who`` signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    client = harness.client()
    await login(harness, client, who.user, auth_age_seconds=20 * 60)
    return client


async def status_of(admin_db: asyncpg.Connection, submission_id: str) -> str:
    return str(
        await admin_db.fetchval(
            "SELECT status FROM app.stock_submissions WHERE id = $1", uuid.UUID(submission_id)
        )
    )


# ---------------------------------------------------------------------- request
async def test_an_operator_requests_approval_for_a_ready_item(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)

    response = await request(operator, body_for(item, version), key="sub-request-0001")

    assert response.status_code == 201, response.text
    assert "Idempotent-Replayed" not in response.headers
    submission = response.json()
    assert (submission["status"], submission["platform_key"], submission["item_id"]) == (
        "READY_FOR_APPROVAL",
        "adobe_stock",
        item["id"],
    )
    assert (submission["metadata_version_id"], submission["rule_set_version"]) == (version, ADOBE_RULES)
    assert re.fullmatch(r"kbt_[a-z2-7]{12}\.mp4", submission["package_filename"])
    assert re.fullmatch(r"[0-9a-f]{64}", submission["payload_hash"])
    assert submission["attestations"] == ADOBE_ATTESTATIONS
    assert submission["checklist"]["passed"] is True
    assert {entry["code"] for entry in submission["checklist"]["items"]} >= {"TITLE", "NOT_UPSCALED"}
    assert submission["requested_by"] == {
        "id": str(operator.user.id),
        "display_name": operator.user.display_name,
    }
    assert submission["approved_by"] is None
    assert submission["needs_takedown"] is False
    assert submission["metadata"]["title"] == metadata_body()["title"]
    assert [(step["from_status"], step["to_status"]) for step in submission["transitions"]] == [
        (None, "READY_FOR_APPROVAL")
    ]
    events = await stock_events(admin_db, "stock_submission", submission["id"], REQUESTED)
    assert [(action, actor) for action, actor, _ in events] == [(REQUESTED, operator.user.id)]
    assert events[0][2]["payload_hash"] == submission["payload_hash"]
    assert "title" not in events[0][2]

    # A retry with the same key returns the same submission; the same key with another body is refused.
    replay = await request(operator, body_for(item, version), key="sub-request-0001")
    assert replay.status_code == 201
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert replay.json()["id"] == submission["id"]
    reused = await request(
        operator,
        body_for(item, version, attestations={**ADOBE_ATTESTATIONS}) | {"platform_key": "shutterstock"},
        key="sub-request-0001",
    )
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.stock_submissions") == 1


async def test_a_request_needs_an_enabled_marketplace(operator: Member, admin_db: asyncpg.Connection) -> None:
    item, version = await ready_item(operator, admin_db)

    assert error_of(await request(operator, body_for(item, version))) == (409, "PLATFORM_DISABLED")


async def test_licensed_material_is_refused_by_the_rights_gate(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db, clip={"source": "LICENSED"})

    response = await request(operator, body_for(item, version))

    assert error_of(response) == (409, "RIGHTS_BLOCKED")
    assert ("rights", "SOURCE_NOT_ALLOWED") in [
        (e["field"], e["code"]) for e in response.json()["field_errors"]
    ]


async def test_a_title_over_70_characters_fails_the_adobe_checklist(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db, meta={"title": "K" * 71})

    response = await request(operator, body_for(item, version))

    assert error_of(response) == (409, "CHECKLIST_FAILED")
    assert [(e["field"], e["code"]) for e in response.json()["field_errors"]] == [("checklist.TITLE", "FAIL")]


async def test_an_ai_clip_fails_the_shutterstock_checklist(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator, "shutterstock")
    item, version = await ready_item(operator, admin_db, facts={"ai_generated": True, "ai_tool": "Generator"})
    rules = (
        await operator.client.get(f"{ITEMS}/{item['id']}/checklist", params={"platform": "shutterstock"})
    ).json()["rule_set_version"]

    response = await request(
        operator, body_for(item, version, platform="shutterstock", rules=rules, attestations={})
    )

    assert error_of(response) == (409, "CHECKLIST_FAILED")
    assert ("checklist.AI_NOT_ACCEPTED", "FAIL") in [
        (e["field"], e["code"]) for e in response.json()["field_errors"]
    ]


async def test_every_attestation_must_be_checked(operator: Member, admin_db: asyncpg.Connection) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)

    missing = await request(
        operator, body_for(item, version, attestations={"CATEGORY": True, "NOT_UPSCALED": False})
    )
    assert error_of(missing) == (409, "ATTESTATION_MISSING")
    assert sorted((e["field"], e["code"]) for e in missing.json()["field_errors"]) == [
        ("attestations.NOT_UPSCALED", "REQUIRED"),
        ("attestations.NO_UNRELEASED_MARKS", "REQUIRED"),
    ]
    unknown = await request(
        operator, body_for(item, version, attestations={**ADOBE_ATTESTATIONS, "AI_QUALITY": True})
    )
    assert field_errors(unknown) == [("attestations.AI_QUALITY", "UNKNOWN_ATTESTATION")]
    assert await admin_db.fetchval("SELECT count(*) FROM app.stock_submissions") == 0


async def test_only_a_persons_current_metadata_is_submitted(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    clip = await insert_clip(admin_db, operator.unit, operator.user.id)
    item = await create_item(operator.client, clip.version_id)
    facts = await operator.client.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(item["version"]))
    assert facts.status_code == 200, facts.text

    none = await request(operator, body_for(item, str(uuid.uuid4())))
    assert error_of(none) == (409, "NO_METADATA")

    draft = await insert_agent_metadata(admin_db, item["id"], operator.unit, operator.user.id, 1)
    agent_only = await request(operator, body_for(item, str(draft)))
    assert error_of(agent_only) == (409, "METADATA_NOT_HUMAN")


async def test_the_request_binds_the_metadata_and_rules_the_operator_reviewed(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, reviewed = await ready_item(operator, admin_db)
    newer = await operator.client.post(
        f"{ITEMS}/{item['id']}/metadata-versions", json=metadata_body(title="Uap kopi pagi di kedai")
    )
    assert newer.status_code == 201, newer.text

    changed = await request(operator, body_for(item, reviewed))
    assert error_of(changed) == (409, "METADATA_CHANGED")
    old_rules = await request(
        operator, body_for(item, newer.json()["id"], rules="adobe_stock.video.2026-01-01")
    )
    assert error_of(old_rules) == (409, "RULES_CHANGED")
    current = await request(operator, body_for(item, newer.json()["id"]))
    assert current.status_code == 201, current.text


async def test_one_open_submission_per_item_and_marketplace(
    operator: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)
    first = await request(operator, body_for(item, version))
    assert first.status_code == 201, first.text

    assert error_of(await request(operator, body_for(item, version))) == (409, "SUBMISSION_OPEN_EXISTS")

    declined = await owner.client.post(
        f"{SUBMISSIONS}/{first.json()['id']}/decline", json={"reason": "Judul kurang jelas."}
    )
    assert declined.status_code == 200, declined.text
    revision = await request(operator, body_for(item, version))
    assert revision.status_code == 201, revision.text
    assert revision.json()["id"] != first.json()["id"]


async def test_an_archived_item_is_not_submitted_and_an_item_with_an_open_submission_is_not_archived(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await requested(operator, admin_db)
    item = (await operator.client.get(f"{ITEMS}/{submission['item_id']}")).json()

    refused = await operator.client.post(
        f"{ITEMS}/{item['id']}/archive", json={"expected_version": item["version"]}
    )
    assert error_of(refused) == (409, "SUBMISSION_OPEN")

    other, version = await ready_item(operator, admin_db)
    archived = await operator.client.post(
        f"{ITEMS}/{other['id']}/archive", json={"expected_version": other["version"]}
    )
    assert archived.status_code == 200, archived.text
    assert error_of(await request(operator, body_for(other, version))) == (409, "ITEM_ARCHIVED")


async def test_only_stock_editors_of_the_unit_request(
    operator: Member, viewer: Member, finance: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)

    assert error_of(await request(viewer, body_for(item, version))) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.submission.request",
        "stock.edit",
    )
    assert error_of(await request(finance, body_for(item, version))) == (403, "PERMISSION_DENIED")
    assert error_of(await request(outsider, body_for(item, version))) == (404, "NOT_FOUND")
    assert await admin_db.fetchval("SELECT count(*) FROM app.stock_submissions") == 0


# ---------------------------------------------------------------------- approval
async def test_the_owner_approves_with_a_fresh_step_up_and_the_shown_hash(
    harness: Harness, owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await requested(operator, admin_db)

    refused = await approve(await stale(harness, owner), submission)
    assert error_of(refused) == (401, "STEP_UP_REQUIRED")
    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"

    wrong = await approve(owner.client, submission, "0" * 64)
    assert error_of(wrong) == (409, "PAYLOAD_CHANGED")
    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"

    response = await approve(owner.client, submission)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "APPROVED_TO_SUBMIT"
    assert result["approved_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    assert result["approved_at"] is not None
    assert result["payload_hash"] == submission["payload_hash"]
    assert [step["to_status"] for step in result["transitions"]] == [
        "READY_FOR_APPROVAL",
        "APPROVED_TO_SUBMIT",
    ]
    row = await admin_db.fetchrow(
        "SELECT approved_by, step_up_at IS NOT NULL AS stepped FROM app.stock_submissions WHERE id = $1",
        uuid.UUID(submission["id"]),
    )
    assert (row["approved_by"], row["stepped"]) == (owner.user.id, True)
    events = await stock_events(admin_db, "stock_submission", submission["id"], APPROVED)
    assert [(action, actor, meta["step_up"]) for action, actor, meta in events] == [
        (APPROVED, owner.user.id, True)
    ]

    again = await approve(owner.client, submission)
    assert error_of(again) == (409, "INVALID_SUBMISSION_TRANSITION")
    # A decided submission is refused as such, without asking for a step-up first.
    assert error_of(await approve(await stale(harness, owner), submission)) == (
        409,
        "INVALID_SUBMISSION_TRANSITION",
    )


async def test_an_operator_cannot_approve(operator: Member, admin_db: asyncpg.Connection) -> None:
    submission = await requested(operator, admin_db)

    assert error_of(await approve(operator.client, submission)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, operator.user.id) == (
        "permission_denied",
        "stock.submission.approve",
        "stock.approve",
    )
    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"


async def test_an_administrator_cannot_approve_their_own_request_but_the_owner_can(
    harness: Harness, admin: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    own = await requested(admin, admin_db)
    # Refused before any step-up (no MFA re-login can change it) and audited as a denial.
    assert error_of(await approve(await stale(harness, admin), own)) == (409, "SELF_APPROVAL")
    assert await last_denial(admin_db, admin.user.id) == (
        "self_approval_forbidden",
        "stock.submission.approve",
        None,
    )
    assert error_of(await approve(admin.client, own)) == (409, "SELF_APPROVAL")
    assert await status_of(admin_db, own["id"]) == "READY_FOR_APPROVAL"

    owners = await requested(owner, admin_db)
    response = await approve(owner.client, owners)
    assert response.status_code == 200, response.text
    events = await stock_events(admin_db, "stock_submission", owners["id"], APPROVED)
    assert events[0][2]["own_request"] is True


async def test_rights_revoked_after_the_request_block_the_approval(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await requested(operator, admin_db)
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED' "
        "WHERE id = (SELECT asset_id FROM app.stock_items WHERE id = $1)",
        uuid.UUID(submission["item_id"]),
    )

    response = await approve(owner.client, submission)

    assert error_of(response) == (409, "RIGHTS_BLOCKED")
    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"


async def test_two_approvals_at_once_succeed_once(
    harness: Harness,
    test_database: TestDatabase,
    owner: Member,
    operator: Member,
    admin_db: asyncpg.Connection,
) -> None:
    submission = await requested(operator, admin_db)
    second = harness.client()
    await login(harness, second, owner.user)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.stock_submissions WHERE id = $1 FOR UPDATE",
        [uuid.UUID(submission["id"])],
        [approve(owner.client, submission), approve(second, submission)],
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.stock_submission_transitions "
            "WHERE submission_id = $1 AND to_status = 'APPROVED_TO_SUBMIT'",
            uuid.UUID(submission["id"]),
        )
        == 1
    )


async def test_metadata_written_after_the_request_does_not_change_what_is_approved(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await requested(operator, admin_db)
    newer = await operator.client.post(
        f"{ITEMS}/{submission['item_id']}/metadata-versions",
        json=metadata_body(title="Judul yang lebih baru"),
    )
    assert newer.status_code == 201, newer.text

    detail = (await operator.client.get(f"{SUBMISSIONS}/{submission['id']}")).json()
    assert (detail["payload_hash"], detail["metadata_version_id"]) == (
        submission["payload_hash"],
        submission["metadata_version_id"],
    )
    assert detail["metadata"]["title"] == metadata_body()["title"]
    assert (await approve(owner.client, submission)).status_code == 200


async def test_rules_deployed_after_the_request_are_refused_at_the_approval(
    owner: Member, operator: Member, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    submission = await requested(operator, admin_db)
    platform = PlatformKey(submission["platform_key"])
    current = submissions.RULE_SETS
    deployed = dataclasses.replace(current[platform], version=f"{platform.value}.video.2027-06-01")
    # A deploy ships a new rule set while the request waits: the operator attested the old checklist.
    monkeypatch.setattr(submissions, "RULE_SETS", MappingProxyType({**current, platform: deployed}))

    assert error_of(await approve(owner.client, submission)) == (409, "RULES_CHANGED")
    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"
    declined = await owner.client.post(
        f"{SUBMISSIONS}/{submission['id']}/decline", json={"reason": "Aturan baru: ajukan ulang"}
    )
    assert declined.status_code == 200, declined.text


async def test_the_approver_declines_with_a_reason(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await requested(operator, admin_db)
    path = f"{SUBMISSIONS}/{submission['id']}/decline"

    assert field_errors(await owner.client.post(path, json={"reason": "   "})) == [("reason", "EMPTY")]
    assert error_of(await operator.client.post(path, json={"reason": "Tidak"})) == (403, "PERMISSION_DENIED")

    response = await owner.client.post(path, json={"reason": "Kata kunci <b>terlalu</b> umum."})
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["decline_reason"]) == (
        "DECLINED",
        "Kata kunci <b>terlalu</b> umum.",
    )
    assert error_of(await approve(owner.client, submission)) == (409, "INVALID_SUBMISSION_TRANSITION")
    events = await stock_events(admin_db, "stock_submission", submission["id"], "stock.submission.declined")
    assert len(events) == 1
    assert "reason" not in events[0][2]


async def test_the_operator_withdraws_before_the_upload(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    path = f"{SUBMISSIONS}/{submission['id']}/withdraw"

    response = await operator.client.post(path, json={"reason": None})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "WITHDRAWN"

    other = await approved(owner, operator, admin_db)
    assert (await mark(operator, other, "submitted")).status_code == 200
    late = await operator.client.post(f"{SUBMISSIONS}/{other['id']}/withdraw", json={})
    assert error_of(late) == (409, "INVALID_SUBMISSION_TRANSITION")


async def test_the_releases_are_bound_at_request_and_the_facts_freeze_once_approved(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    releases = ["Rilis properti kedai"]
    facts = {"has_identifiable_property": True, "release_names": releases}
    submission = await requested(operator, admin_db, facts=facts)
    assert submission["release_names"] == releases
    item = (await operator.client.get(f"{ITEMS}/{submission['item_id']}")).json()
    path = f"{ITEMS}/{item['id']}/facts"

    # Facts may still change while the submission waits, but then the approver refuses what was asked.
    changed = await operator.client.patch(
        path, json=facts_body(item["version"], **facts | {"release_names": ["Rilis lain"]})
    )
    assert changed.status_code == 200, changed.text
    assert error_of(await approve(owner.client, submission)) == (409, "FACTS_CHANGED")
    restored = await operator.client.patch(path, json=facts_body(changed.json()["version"], **facts))
    assert restored.status_code == 200, restored.text
    response = await approve(owner.client, submission)
    assert response.status_code == 200, response.text
    assert response.json()["release_names"] == releases

    # Once approved, the facts stay as approved until the submission is withdrawn.
    edit = facts_body(restored.json()["version"], **facts | {"content_note": "Catatan yang diperbaiki."})
    assert error_of(await operator.client.patch(path, json=edit)) == (409, "SUBMISSION_APPROVED")
    withdrawn = await operator.client.post(f"{SUBMISSIONS}/{submission['id']}/withdraw", json={})
    assert withdrawn.status_code == 200, withdrawn.text
    assert (await operator.client.patch(path, json=edit)).status_code == 200


async def test_nobody_without_the_permission_or_outside_the_unit_changes_a_submission(
    operator: Member,
    viewer: Member,
    finance: Member,
    creative: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    submission = await requested(operator, admin_db)
    base = f"{SUBMISSIONS}/{submission['id']}"
    commands: list[tuple[str, str, dict[str, object]]] = [
        ("approve", "stock.submission.approve", {"payload_hash": submission["payload_hash"]}),
        ("decline", "stock.submission.decline", {"reason": "Tidak."}),
        ("withdraw", "stock.submission.withdraw", {}),
        ("mark-submitted", "stock.submission.record_status", {}),
        ("mark-under-review", "stock.submission.record_status", {}),
        ("mark-accepted", "stock.submission.record_status", {"external_asset_id": "AS-1"}),
        ("mark-rejected", "stock.submission.record_status", {"rejection_code": "OTHER"}),
        ("mark-removed", "stock.submission.record_status", {}),
    ]

    for who in (viewer, finance, creative):
        for path, action, body in commands:
            response = await who.client.post(
                f"{base}/{path}", json=body, headers={"Idempotency-Key": f"deny-{uuid.uuid4().hex}"}
            )
            assert error_of(response) == (403, "PERMISSION_DENIED"), (who.user.display_name, path)
            assert (await last_denial(admin_db, who.user.id))[:2] == ("permission_denied", action)
    for path, _, body in commands:
        response = await outsider.client.post(
            f"{base}/{path}", json=body, headers={"Idempotency-Key": f"deny-{uuid.uuid4().hex}"}
        )
        assert error_of(response) == (404, "NOT_FOUND"), path

    assert await status_of(admin_db, submission["id"]) == "READY_FOR_APPROVAL"
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.stock_submission_transitions WHERE submission_id = $1",
            uuid.UUID(submission["id"]),
        )
        == 1
    )


# ---------------------------------------------------------------------- marketplace statuses
async def test_the_upload_time_lies_between_the_approval_and_now(
    harness: Harness, owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    approved_at = submission["approved_at"]
    now = harness.clock.now()

    before = await mark(operator, submission, "submitted", submitted_at=(now - timedelta(days=1)).isoformat())
    assert error_of(before) == (409, "INVALID_SUBMITTED_AT")
    future = await mark(
        operator, submission, "submitted", submitted_at=(now + timedelta(minutes=5)).isoformat()
    )
    assert error_of(future) == (409, "INVALID_SUBMITTED_AT")

    once = f"mark-{uuid.uuid4().hex}"
    done = await mark(operator, submission, "submitted", key=once, submitted_at=approved_at)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "SUBMITTED"
    replay = await mark(operator, submission, "submitted", key=once, submitted_at=approved_at)
    assert (replay.status_code, replay.headers["Idempotent-Replayed"]) == (200, "true")
    reused = await mark(operator, submission, "under-review", key=once)
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.stock_submission_transitions WHERE submission_id = $1",
            uuid.UUID(submission["id"]),
        )
        == 3
    )


async def test_an_accepted_clip_carries_one_marketplace_id(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    first = await approved(owner, operator, admin_db)
    second = await approved(owner, operator, admin_db)
    for submission in (first, second):
        assert (await mark(operator, submission, "submitted")).status_code == 200
    assert (await mark(operator, first, "under-review")).status_code == 200

    assert field_errors(await mark(operator, first, "accepted"))[0][0] == "external_asset_id"
    assert (
        field_errors(await mark(operator, first, "accepted", external_asset_id="12 34"))[0][0]
        == "external_asset_id"
    )
    accepted = await mark(operator, first, "accepted", external_asset_id="AS-1234567")
    assert accepted.status_code == 200, accepted.text
    assert (accepted.json()["status"], accepted.json()["external_asset_id"]) == ("ACCEPTED", "AS-1234567")
    taken = await mark(operator, second, "accepted", external_asset_id="AS-1234567")
    assert error_of(taken) == (409, "EXTERNAL_ID_TAKEN")
    events = await stock_events(admin_db, "stock_submission", first["id"], "stock.submission.status_recorded")
    assert [meta["status_to"] for _, _, meta in events] == ["SUBMITTED", "UNDER_REVIEW", "ACCEPTED"]


async def test_a_rejection_keeps_the_note_as_written_and_lets_a_revision_start(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    assert (await mark(operator, submission, "submitted")).status_code == 200
    note = '<img src=x onerror="alert(1)"> Kualitas kurang tajam'

    assert field_errors(await mark(operator, submission, "rejected", note=note))[0][0] == "rejection_code"
    rejected = await mark(operator, submission, "rejected", rejection_code="TECHNICAL_QUALITY", note=note)
    assert rejected.status_code == 200, rejected.text
    assert (rejected.json()["status"], rejected.json()["rejection_code"], rejected.json()["status_note"]) == (
        "REJECTED",
        "TECHNICAL_QUALITY",
        note,
    )
    item = (await operator.client.get(f"{ITEMS}/{submission['item_id']}")).json()
    revision = await request(operator, body_for(item, item["current_metadata_version_id"]))
    assert revision.status_code == 201, revision.text


async def test_an_accepted_clip_whose_rights_are_revoked_needs_a_takedown(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    assert (await mark(operator, submission, "submitted")).status_code == 200
    assert (await mark(operator, submission, "accepted", external_asset_id="AS-77")).status_code == 200
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED' "
        "WHERE id = (SELECT asset_id FROM app.stock_items WHERE id = $1)",
        uuid.UUID(submission["item_id"]),
    )

    detail = (await operator.client.get(f"{SUBMISSIONS}/{submission['id']}")).json()
    assert (detail["needs_takedown"], detail["rights_blocks"]) == (True, ["RIGHTS_NOT_CONFIRMED"])
    listed = (await operator.client.get(SUBMISSIONS, params={"status": "ACCEPTED"})).json()["items"]
    assert [(entry["id"], entry["needs_takedown"]) for entry in listed] == [(submission["id"], True)]

    removed = await mark(operator, submission, "removed", note="Diturunkan dari portal.")
    assert removed.status_code == 200, removed.text
    assert (removed.json()["status"], removed.json()["needs_takedown"]) == ("REMOVED", False)


async def test_rights_revoked_while_the_marketplace_reviews_the_clip_flag_it_too(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    assert (await mark(operator, submission, "submitted")).status_code == 200
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED' "
        "WHERE id = (SELECT asset_id FROM app.stock_items WHERE id = $1)",
        uuid.UUID(submission["item_id"]),
    )

    detail = (await operator.client.get(f"{SUBMISSIONS}/{submission['id']}")).json()
    assert (detail["status"], detail["needs_takedown"]) == ("SUBMITTED", True)
    listed = (await operator.client.get(SUBMISSIONS, params={"status": "SUBMITTED"})).json()["items"]
    assert [(entry["id"], entry["needs_takedown"]) for entry in listed] == [(submission["id"], True)]
    reviewing = await mark(operator, submission, "under-review")
    assert reviewing.status_code == 200, reviewing.text
    assert reviewing.json()["needs_takedown"] is True
    rejected = await mark(operator, submission, "rejected", rejection_code="OTHER", note="Dibatalkan.")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["needs_takedown"] is False


async def test_a_viewer_reads_statuses_but_records_none(
    owner: Member, operator: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)

    assert error_of(await mark(viewer, submission, "submitted")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.submission.record_status",
        "stock.edit",
    )
    assert (await viewer.client.get(f"{SUBMISSIONS}/{submission['id']}")).status_code == 200


# ---------------------------------------------------------------------- reading
async def test_the_queue_filters_by_status_and_marketplace_within_the_readers_units(
    owner: Member,
    operator: Member,
    viewer: Member,
    finance: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    waiting = await requested(operator, admin_db)
    ready = await approved(owner, operator, admin_db)

    everything = (await viewer.client.get(SUBMISSIONS)).json()["items"]
    assert [entry["id"] for entry in everything] == [ready["id"], waiting["id"]]
    queue = (await viewer.client.get(SUBMISSIONS, params={"status": "READY_FOR_APPROVAL"})).json()["items"]
    assert [entry["id"] for entry in queue] == [waiting["id"]]
    assert (await viewer.client.get(SUBMISSIONS, params={"platform_key": "shutterstock"})).json()[
        "items"
    ] == []
    paged = (await viewer.client.get(SUBMISSIONS, params={"limit": 1})).json()
    rest = (await viewer.client.get(SUBMISSIONS, params={"limit": 1, "cursor": paged["next_cursor"]})).json()
    assert [entry["id"] for entry in paged["items"] + rest["items"]] == [ready["id"], waiting["id"]]

    assert (await outsider.client.get(SUBMISSIONS)).json()["items"] == []
    assert error_of(await outsider.client.get(f"{SUBMISSIONS}/{waiting['id']}")) == (404, "NOT_FOUND")
    theirs = await outsider.client.get(SUBMISSIONS, params={"item_id": waiting["item_id"]})
    assert theirs.json()["items"] == []
    assert error_of(await finance.client.get(SUBMISSIONS)) == (403, "PERMISSION_DENIED")


async def test_the_queue_lists_one_items_submissions(
    owner: Member, operator: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    waiting = await requested(operator, admin_db)
    ready = await approved(owner, operator, admin_db)
    assert waiting["item_id"] != ready["item_id"]

    mine = (await viewer.client.get(SUBMISSIONS, params={"item_id": waiting["item_id"]})).json()["items"]
    assert [entry["id"] for entry in mine] == [waiting["id"]]
    unknown = (await viewer.client.get(SUBMISSIONS, params={"item_id": str(uuid.uuid4())})).json()["items"]
    assert unknown == []
    assert error_of(await viewer.client.get(SUBMISSIONS, params={"item_id": "item-1"}))[0] == 400


async def test_the_item_timeline_shows_its_submissions(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)

    timeline = (await operator.client.get(f"{ITEMS}/{submission['item_id']}")).json()["timeline"]

    steps = [entry for entry in timeline if entry["event"] == "SUBMISSION_STATUS"]
    assert [(entry["params"]["platform_key"], entry["params"]["status"]) for entry in steps] == [
        ("adobe_stock", "READY_FOR_APPROVAL"),
        ("adobe_stock", "APPROVED_TO_SUBMIT"),
    ]
    assert steps[1]["by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    assert steps[1]["ref_id"] == submission["id"]
