"""Review of a project's versions through the API (docs/phase-2/DESIGN.md sections 5.2 to 5.4;
docs/phase-2/IMPLEMENTATION_PLAN.md Task 14): comments at a moment of a version, a decision on the latest
version of a project in review (approval with a fresh MFA step-up), reopening an approved or delivered
project with a reason, and the delivery links an approval supersedes.

Versions are recorded by the media worker's own code without the sandbox (``tests/support/versions.py``);
delivery links are written straight to the database (Task 15 makes them through the API)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, TestDatabase, login
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.creative import (
    PROJECTS,
    Member,
    finalize,
    insert_asset,
    member,
    planned_project,
    project_events,
    released_together,
    request_render,
)
from tests.support.media import Factory
from tests.support.versions import record_version

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
NOTE = "Logo kurang besar di detik terakhir"
REASON = "Klien minta warna logo diganti"


# These tests run in KOPI_RETAIL, a unit without client projects: since Phase 4 a studio project of the
# Client Services unit delivers only through a paid client video (tests/integration/test_client_gates.py).
@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """Approves in its own unit only (creative.approve, unit scope)."""
    return await member(harness, seed_user, business_units, "admin", "administrator", "KOPI_RETAIL")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pengamat", "viewer_auditor", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """An administrator of another unit: approves there, sees nothing here."""
    return await member(harness, seed_user, business_units, "admin-stok", "administrator", "STOCK_VIDEO")


def _project(project_id: str) -> str:
    return f"{PROJECTS}/{project_id}"


def _comments(project_id: str, version_id: uuid.UUID | str) -> str:
    return f"{_project(project_id)}/versions/{version_id}/comments"


def _decisions(project_id: str, version_id: uuid.UUID | str) -> str:
    return f"{_project(project_id)}/versions/{version_id}/decisions"


async def _decide(
    client: httpx.AsyncClient,
    project_id: str,
    version_id: uuid.UUID | str,
    decision: str,
    note: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"decision": decision}
    if note is not None:
        body["note"] = note
    return await client.post(_decisions(project_id, version_id), json=body)


async def _reopen(client: httpx.AsyncClient, project_id: str, reason: str = REASON) -> httpx.Response:
    return await client.post(f"{_project(project_id)}/reopen", json={"reason": reason})


async def _get(client: httpx.AsyncClient, path: str, **params: Any) -> dict[str, Any]:
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _status(admin_db: asyncpg.Connection, project_id: str) -> tuple[str, int, uuid.UUID | None]:
    row = await admin_db.fetchrow(
        "SELECT status, revision_round, approved_version_id FROM app.creative_projects WHERE id = $1",
        uuid.UUID(project_id),
    )
    assert row is not None
    return row["status"], row["revision_round"], row["approved_version_id"]


async def _render(make_context: Factory, creative: Member, project_id: str, storyboard_id: str) -> uuid.UUID:
    """Request a render of the storyboard and let the worker record its version (the project then waits in
    REVIEW)."""
    response = await request_render(creative.client, project_id, storyboard_id)
    assert response.status_code == 202, response.text
    return await record_version(make_context(), uuid.UUID(response.json()["render"]["id"]))


async def _in_review(
    make_context: Factory, creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> tuple[dict[str, Any], dict[str, Any], uuid.UUID]:
    """A project of ``creative``'s unit in REVIEW with its first version (4 seconds long)."""
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    project, storyboard = await planned_project(creative, owner, clip)
    version = await _render(make_context, creative, project["id"], storyboard["id"])
    assert (await _status(admin_db, project["id"]))[0] == "REVIEW"
    return project, storyboard, version


async def _link(
    admin_db: asyncpg.Connection,
    creative: Member,
    project_id: str,
    version_id: uuid.UUID,
    *,
    revoked: bool = False,
    expired: bool = False,
) -> uuid.UUID:
    """A delivery link written straight to the database (Task 15 makes them through the API)."""
    link = uuid.uuid4()
    created = datetime.now(UTC) - timedelta(hours=100 if expired else 1)
    await admin_db.execute(
        "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
        "expires_at, max_downloads, revoked_at, revoked_by, revoke_reason, created_by, created_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, 5, $7, $8, $9, $10, $11)",
        link,
        creative.unit,
        uuid.UUID(project_id),
        version_id,
        uuid.uuid4().bytes * 2,
        created + timedelta(hours=72),
        created if revoked else None,
        creative.user.id if revoked else None,
        "MANUAL" if revoked else None,
        creative.user.id,
        created,
    )
    return link


async def _stale_owner(harness: Harness, owner: Member) -> httpx.AsyncClient:
    """The owner signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    client = harness.client()
    await login(harness, client, owner.user, auth_age_seconds=20 * 60)
    return client


# ---------------------------------------------------------------------- comments
async def test_a_comment_marks_a_moment_of_a_version(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    path = _comments(project["id"], version)

    response = await creative.client.post(
        path, json={"body": "  Potong lebih cepat di sini  ", "at_seconds": 1.259}
    )
    assert response.status_code == 201, response.text
    comment = response.json()
    assert comment["project_id"] == project["id"]
    assert comment["version_id"] == str(version)
    assert comment["at_seconds"] == 1.25  # two decimals, never past the moment the reviewer chose
    assert comment["body"] == "Potong lebih cepat di sini"
    assert comment["author"] == {"id": str(creative.user.id), "display_name": creative.user.display_name}
    whole = await owner.client.post(path, json={"body": "Secara umum sudah bagus"})
    assert whole.status_code == 201, whole.text
    assert whole.json()["at_seconds"] is None  # about the whole version

    listed = await _get(owner.client, path)
    assert [item["id"] for item in listed["items"]] == [comment["id"], whole.json()["id"]]  # oldest first
    assert listed["next_cursor"] is None
    # Comments are discussion, not a decision: the project stays in review.
    assert (await _status(admin_db, project["id"]))[:2] == ("REVIEW", 0)
    events = await project_events(admin_db, project["id"], "creative.review.comment")
    assert [(actor, metadata["comment_id"]) for _, actor, metadata in events] == [
        (creative.user.id, comment["id"]),
        (owner.user.id, whole.json()["id"]),
    ]
    assert events[0][2] == {
        "comment_id": comment["id"],
        "version_id": str(version),
        "version_number": 1,
        "at_seconds": "1.25",
    }
    assert events[1][2]["at_seconds"] is None
    assert "Potong lebih cepat" not in await all_audit_text(admin_db)  # what people write stays out


async def test_comments_are_listed_a_page_at_a_time(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    path = _comments(project["id"], version)
    made = []
    for number in range(3):
        response = await creative.client.post(path, json={"body": f"Catatan {number}", "at_seconds": number})
        assert response.status_code == 201, response.text
        made.append(response.json()["id"])

    first = await _get(creative.client, path, limit=2)
    assert [item["id"] for item in first["items"]] == made[:2]
    rest = await _get(creative.client, path, limit=2, cursor=first["next_cursor"])
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == (made[2:], None)
    assert field_errors(await creative.client.get(path, params={"cursor": "not-a-cursor"})) == [
        ("cursor", "invalid_cursor")
    ]


async def test_a_viewer_reads_comments_but_cannot_write_one(
    creative: Member, owner: Member, viewer: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    path = _comments(project["id"], version)
    assert (await creative.client.post(path, json={"body": "Dari tim kreatif"})).status_code == 201

    denied = await viewer.client.post(path, json={"body": "Saya juga mau komentar"})
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "creative.review.comment",
        "creative.edit",
    )
    assert [item["body"] for item in (await _get(viewer.client, path))["items"]] == ["Dari tim kreatif"]
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_comments") == 1


async def test_a_comment_stays_within_the_version(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    path = _comments(project["id"], version)

    late = await creative.client.post(path, json={"body": "Sesudah selesai", "at_seconds": 4.01})
    assert field_errors(late) == [("at_seconds", "beyond_duration")]  # the version is 4 seconds long
    end = await creative.client.post(path, json={"body": "Tepat di akhir", "at_seconds": 4})
    assert end.status_code == 201, end.text
    for moment in (-0.5, 601):
        assert [
            field
            for field, _ in field_errors(
                await creative.client.post(path, json={"body": "x", "at_seconds": moment})
            )
        ] == ["at_seconds"]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("   ", "too_short"),
        ("x" * 2001, "too_long"),
        (f"Lihat {BIDI}ini", "bidi_control_characters"),
    ],
)
async def test_comment_text_is_checked(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    body: str,
    code: str,
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    response = await creative.client.post(_comments(project["id"], version), json={"body": body})
    assert [error[0] for error in field_errors(response)] == ["body"]
    assert code in {error[1] for error in field_errors(response)}
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_comments") == 0


async def test_comments_need_a_version_of_the_project_itself(
    creative: Member,
    owner: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    other, _, other_version = await _in_review(make_context, creative, owner, admin_db)

    # Another project's version, and a version that does not exist, are both "not found".
    for path in (_comments(project["id"], other_version), _comments(project["id"], uuid.uuid4())):
        assert error_of(await creative.client.post(path, json={"body": "x"})) == (404, "NOT_FOUND")
        assert error_of(await creative.client.get(path)) == (404, "NOT_FOUND")
    # Another unit's administrator cannot tell the project exists.
    for request in (
        outsider.client.post(_comments(project["id"], version), json={"body": "x"}),
        outsider.client.get(_comments(project["id"], version)),
    ):
        assert error_of(await request) == (404, "NOT_FOUND")
    assert other["id"] != project["id"]


async def test_an_approved_version_can_still_be_discussed(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    await finalize(admin_db, project["id"], version)
    response = await creative.client.post(_comments(project["id"], version), json={"body": "Klien senang"})
    assert response.status_code == 201, response.text
    assert (await _status(admin_db, project["id"]))[0] == "APPROVED"


# ---------------------------------------------------------------------- decisions
async def test_approving_the_latest_version_needs_a_fresh_step_up(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    stale = await _stale_owner(harness, owner)

    refused = await _decide(stale, project["id"], version, "APPROVE")
    assert error_of(refused) == (401, "STEP_UP_REQUIRED")
    assert await _status(admin_db, project["id"]) == ("REVIEW", 0, None)
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_decisions") == 0

    approved = await _decide(owner.client, project["id"], version, "APPROVE", NOTE)
    assert approved.status_code == 201, approved.text
    result = approved.json()
    assert result["superseded_links"] == 0
    assert (result["project"]["status"], result["project"]["approved_version_id"]) == (
        "APPROVED",
        str(version),
    )
    assert result["project"]["revision_round"] == 0
    decision = result["decision"]
    assert (decision["version_id"], decision["version_number"], decision["decision"]) == (
        str(version),
        1,
        "APPROVE",
    )
    assert (decision["note"], decision["revision_round"]) == (NOTE, 0)
    assert decision["decided_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    assert await _status(admin_db, project["id"]) == ("APPROVED", 0, version)
    row = await admin_db.fetchrow(
        "SELECT decided_by, decision_session_id, decision_mfa_at, reason FROM app.review_decisions"
    )
    assert row is not None
    assert (row["decided_by"], row["reason"]) == (owner.user.id, NOTE)
    assert row["decision_session_id"] is not None
    assert row["decision_mfa_at"] is not None

    listed = (await _get(owner.client, f"{_project(project['id'])}/versions"))["items"]
    assert [(item["version_number"], item["approved"]) for item in listed] == [(1, True)]
    events = await project_events(admin_db, project["id"], "creative.review.decided")
    assert [(actor, metadata) for _, actor, metadata in events] == [
        (
            owner.user.id,
            {
                "decision": "APPROVE",
                "decision_id": decision["id"],
                "version_id": str(version),
                "version_number": 1,
                "revision_round": 0,
                "status_from": "REVIEW",
                "status_to": "APPROVED",
                "step_up": True,
                "superseded_links": 0,
                "client_requested": None,  # Phase 4: set on a round of a client video's studio project
                "override_id": None,
            },
        )
    ]
    assert NOTE not in await all_audit_text(admin_db)


async def test_an_administrator_approves_in_its_own_unit_only(
    creative: Member,
    owner: Member,
    admin: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert error_of(await _decide(outsider.client, project["id"], version, "APPROVE")) == (404, "NOT_FOUND")
    assert (await _decide(admin.client, project["id"], version, "APPROVE")).status_code == 201


@pytest.mark.parametrize("decision", ["APPROVE", "REQUEST_CHANGES"])
async def test_a_creative_operator_cannot_decide(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory, decision: str
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert error_of(await _decide(creative.client, project["id"], version, decision)) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "creative.review.decide",
        "creative.approve",
    )
    assert await _status(admin_db, project["id"]) == ("REVIEW", 0, None)


async def test_requesting_changes_opens_the_next_revision_round(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    # No step-up: sending work back changes nothing anyone outside sees.
    stale = await _stale_owner(harness, owner)
    response = await _decide(stale, project["id"], version, "REQUEST_CHANGES", NOTE)
    assert response.status_code == 201, response.text
    result = response.json()
    assert (result["project"]["status"], result["project"]["revision_round"]) == ("EDITING", 1)
    assert (result["decision"]["decision"], result["decision"]["revision_round"]) == ("REQUEST_CHANGES", 0)
    assert result["decision"]["note"] == NOTE
    assert await _status(admin_db, project["id"]) == ("EDITING", 1, None)
    assert await admin_db.fetchval(
        "SELECT decision_mfa_at IS NOT NULL FROM app.review_decisions"
    )  # MFA at sign-in
    events = await project_events(admin_db, project["id"], "creative.review.decided")
    assert [
        (metadata["decision"], metadata["status_to"], metadata["step_up"]) for _, _, metadata in events
    ] == [("REQUEST_CHANGES", "EDITING", False)]

    # Decided once: the same version is not decided again, whatever the decision.
    again = await _decide(owner.client, project["id"], version, "APPROVE")
    assert error_of(again) == (409, "PROJECT_NOT_IN_REVIEW")


async def test_only_the_latest_version_of_a_project_in_review_is_decided(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, storyboard, first = await _in_review(make_context, creative, owner, admin_db)
    # Rendering again from REVIEW takes the project back to EDITING: nothing is decided meanwhile.
    rendering = await request_render(creative.client, project["id"], storyboard["id"])
    assert rendering.status_code == 202, rendering.text
    assert error_of(await _decide(owner.client, project["id"], first, "APPROVE")) == (
        409,
        "PROJECT_NOT_IN_REVIEW",
    )
    second = await record_version(make_context(), uuid.UUID(rendering.json()["render"]["id"]))

    for decision in ("APPROVE", "REQUEST_CHANGES"):
        assert error_of(await _decide(owner.client, project["id"], first, decision)) == (
            409,
            "VERSION_NOT_LATEST",
        )
    assert error_of(await _decide(owner.client, project["id"], uuid.uuid4(), "APPROVE")) == (404, "NOT_FOUND")
    assert (await _decide(owner.client, project["id"], second, "APPROVE")).status_code == 201
    assert await _status(admin_db, project["id"]) == ("APPROVED", 0, second)


async def test_two_decisions_at_once_make_one_decision(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_database: TestDatabase,
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE",
        [uuid.UUID(project["id"])],
        [
            _decide(owner.client, project["id"], version, "APPROVE"),
            _decide(owner.client, project["id"], version, "REQUEST_CHANGES"),
        ],
    )

    assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
    assert {response.json()["code"] for response in responses if response.status_code == 409} == {
        "PROJECT_NOT_IN_REVIEW"
    }
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_decisions") == 1
    status, revision_round, approved = await _status(admin_db, project["id"])
    assert (status, revision_round, approved) in {("APPROVED", 0, version), ("EDITING", 1, None)}


@pytest.mark.parametrize(
    ("note", "code"),
    [("x" * 1001, "too_long"), (f"Ganti {BIDI}logo", "bidi_control_characters")],
)
async def test_a_decision_note_is_checked(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory, note: str, code: str
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    response = await _decide(owner.client, project["id"], version, "REQUEST_CHANGES", note)
    assert code in {error[1] for error in field_errors(response) if error[0] == "note"}
    unknown = await owner.client.post(_decisions(project["id"], version), json={"decision": "MAYBE"})
    assert [field for field, _ in field_errors(unknown)] == ["decision"]
    assert await _status(admin_db, project["id"]) == ("REVIEW", 0, None)


async def test_revision_rounds_have_a_ceiling(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    await admin_db.execute(
        "UPDATE app.creative_projects SET revision_round = 1000 WHERE id = $1", uuid.UUID(project["id"])
    )
    response = await _decide(owner.client, project["id"], version, "REQUEST_CHANGES")
    assert error_of(response) == (409, "REVISION_LIMIT")
    assert await _status(admin_db, project["id"]) == ("REVIEW", 1000, None)


# ---------------------------------------------------------------------- reopening
async def test_reopening_an_approved_project_records_why(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert (await _decide(owner.client, project["id"], version, "APPROVE")).status_code == 201
    clip = await insert_asset(admin_db, creative.unit, creative.user.id)
    frozen = await creative.client.post(f"{_project(project['id'])}/assets", json={"asset_id": str(clip.id)})
    assert error_of(frozen) == (409, "PROJECT_FINALIZED")

    response = await _reopen(owner.client, project["id"], f"  {REASON}  ")
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["project"]["status"], result["project"]["revision_round"]) == ("EDITING", 1)
    # The approved version stays named (its delivery links keep working) until another one is approved.
    assert result["project"]["approved_version_id"] == str(version)
    reopening = result["reopening"]
    assert (reopening["from_status"], reopening["revision_round"], reopening["reason"]) == (
        "APPROVED",
        1,
        REASON,
    )
    assert (reopening["approved_version_id"], reopening["approved_version_number"]) == (str(version), 1)
    assert reopening["reopened_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    assert await _status(admin_db, project["id"]) == ("EDITING", 1, version)

    listed = await _get(creative.client, f"{_project(project['id'])}/reopenings")
    assert ([item["id"] for item in listed["items"]], listed["next_cursor"]) == ([reopening["id"]], None)
    events = await project_events(admin_db, project["id"], "creative.project.reopened")
    assert [(actor, metadata) for _, actor, metadata in events] == [
        (
            owner.user.id,
            {
                "reopening_id": reopening["id"],
                "status_from": "APPROVED",
                "status_to": "EDITING",
                "revision_round": 1,
                "approved_version_id": str(version),
                "client_requested": None,  # Phase 4: set only for a studio project of a client video
                "override_id": None,
            },
        )
    ]
    assert REASON not in await all_audit_text(admin_db)
    # The work is open again.
    selected = await creative.client.post(
        f"{_project(project['id'])}/assets", json={"asset_id": str(clip.id)}
    )
    assert selected.status_code == 201, selected.text


async def test_a_delivered_project_is_reopened_too(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    await finalize(admin_db, project["id"], version)
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = 'DELIVERED' WHERE id = $1", uuid.UUID(project["id"])
    )
    response = await _reopen(owner.client, project["id"])
    assert response.status_code == 200, response.text
    assert response.json()["reopening"]["from_status"] == "DELIVERED"
    assert await _status(admin_db, project["id"]) == ("EDITING", 1, version)


async def test_only_an_approved_or_delivered_project_is_reopened(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert error_of(await _reopen(owner.client, project["id"])) == (409, "PROJECT_NOT_FINALIZED")
    assert (await _decide(owner.client, project["id"], version, "REQUEST_CHANGES")).status_code == 201
    assert error_of(await _reopen(owner.client, project["id"])) == (409, "PROJECT_NOT_FINALIZED")
    assert await _status(admin_db, project["id"]) == ("EDITING", 1, None)
    assert await admin_db.fetchval("SELECT count(*) FROM app.project_reopenings") == 0


async def test_reopening_needs_creative_approve_and_a_reason(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    await finalize(admin_db, project["id"], version)

    assert error_of(await _reopen(creative.client, project["id"])) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "creative.project.reopen",
        "creative.approve",
    )
    for body in ({}, {"reason": "   "}, {"reason": "x" * 501}, {"reason": f"Ganti {BIDI}logo"}):
        response = await owner.client.post(f"{_project(project['id'])}/reopen", json=body)
        assert [field for field, _ in field_errors(response)] == ["reason"], body
    assert await _status(admin_db, project["id"]) == ("APPROVED", 0, version)


# ---------------------------------------------------------------------- approval supersedes delivery links
async def test_approving_a_new_version_revokes_the_links_to_older_ones(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, storyboard, first = await _in_review(make_context, creative, owner, admin_db)
    assert (await _decide(owner.client, project["id"], first, "APPROVE")).status_code == 201
    active = [await _link(admin_db, creative, project["id"], first) for _ in range(2)]
    revoked = await _link(admin_db, creative, project["id"], first, revoked=True)
    expired = await _link(admin_db, creative, project["id"], first, expired=True)

    assert (await _reopen(owner.client, project["id"])).status_code == 200
    second = await _render(make_context, creative, project["id"], storyboard["id"])
    detail = await _get(owner.client, f"{_project(project['id'])}/versions/{second}")
    assert detail["active_links_to_supersede"] == 2  # what the approval dialog announces

    approved = await _decide(owner.client, project["id"], second, "APPROVE")
    assert approved.status_code == 201, approved.text
    assert approved.json()["superseded_links"] == 2
    assert approved.json()["decision"]["revision_round"] == 1
    rows = {
        row["id"]: (row["revoke_reason"], row["revoked_by"], row["version"])
        for row in await admin_db.fetch(
            "SELECT id, revoke_reason, revoked_by, version FROM app.delivery_links"
        )
    }
    assert {link: rows[link] for link in active} == dict.fromkeys(active, ("SUPERSEDED", owner.user.id, 2))
    assert rows[revoked] == ("MANUAL", creative.user.id, 1)  # already revoked: kept as it was
    assert rows[expired] == (None, None, 1)  # no longer active: nothing to revoke
    events = await admin_db.fetch(  # the audit log outlives each test: only this project's events
        "SELECT resource_id, actor_user_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'delivery.link.revoked' AND safe_metadata->>'project_id' = $1 ORDER BY seq",
        project["id"],
    )
    assert sorted(row["resource_id"] for row in events) == sorted(str(link) for link in active)
    assert {row["actor_user_id"] for row in events} == {owner.user.id}
    assert [row["safe_metadata"] for row in events] == [
        {
            "reason": "SUPERSEDED",
            "project_id": project["id"],
            "version_id": str(first),
            "approved_version_id": str(second),
        }
    ] * 2
    decided = await project_events(admin_db, project["id"], "creative.review.decided")
    assert decided[-1][2]["superseded_links"] == 2


async def test_decisions_are_listed_newest_first(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, storyboard, first = await _in_review(make_context, creative, owner, admin_db)
    path = f"{_project(project['id'])}/decisions"
    assert await _get(creative.client, path) == {"items": [], "next_cursor": None}
    assert (await _decide(owner.client, project["id"], first, "REQUEST_CHANGES", NOTE)).status_code == 201
    second = await _render(make_context, creative, project["id"], storyboard["id"])
    assert (await _decide(owner.client, project["id"], second, "APPROVE")).status_code == 201

    listed = await _get(creative.client, path)
    assert [
        (item["version_number"], item["decision"], item["note"], item["revision_round"])
        for item in listed["items"]
    ] == [(2, "APPROVE", None, 1), (1, "REQUEST_CHANGES", NOTE, 0)]
    page = await _get(creative.client, path, limit=1)
    rest = await _get(creative.client, path, limit=1, cursor=page["next_cursor"])
    assert [item["version_number"] for item in page["items"] + rest["items"]] == [2, 1]
    assert rest["next_cursor"] is None


async def test_reopenings_are_listed_newest_first(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, storyboard, first = await _in_review(make_context, creative, owner, admin_db)
    path = f"{_project(project['id'])}/reopenings"
    assert await _get(creative.client, path) == {"items": [], "next_cursor": None}
    assert (await _decide(owner.client, project["id"], first, "APPROVE")).status_code == 201
    assert (await _reopen(owner.client, project["id"], "Logo diganti")).status_code == 200
    second = await _render(make_context, creative, project["id"], storyboard["id"])
    assert (await _decide(owner.client, project["id"], second, "APPROVE")).status_code == 201
    assert (await _reopen(owner.client, project["id"], "Musik diganti")).status_code == 200

    listed = await _get(creative.client, path)
    assert [
        (item["reason"], item["revision_round"], item["approved_version_number"]) for item in listed["items"]
    ] == [("Musik diganti", 2, 2), ("Logo diganti", 1, 1)]
    page = await _get(creative.client, path, limit=1)
    rest = await _get(creative.client, path, limit=1, cursor=page["next_cursor"])
    assert [item["id"] for item in page["items"] + rest["items"]] == [item["id"] for item in listed["items"]]
    assert rest["next_cursor"] is None
    assert field_errors(await creative.client.get(path, params={"cursor": "not-a-cursor"})) == [
        ("cursor", "invalid_cursor")
    ]


async def test_another_unit_sees_no_review_history_and_reopens_nothing(
    creative: Member, owner: Member, outsider: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert (await _decide(owner.client, project["id"], version, "APPROVE")).status_code == 201
    for path in ("decisions", "reopenings"):
        assert error_of(await outsider.client.get(f"{_project(project['id'])}/{path}")) == (404, "NOT_FOUND")
    assert error_of(await _reopen(outsider.client, project["id"])) == (404, "NOT_FOUND")
    assert await _status(admin_db, project["id"]) == ("APPROVED", 0, version)


async def test_a_version_decided_once_is_never_decided_again(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    """Fail closed: should a decided version be back in review (the state machine never does this), the
    decision on it stands."""
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    assert (await _decide(owner.client, project["id"], version, "REQUEST_CHANGES")).status_code == 201
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = 'REVIEW' WHERE id = $1", uuid.UUID(project["id"])
    )
    response = await _decide(owner.client, project["id"], version, "APPROVE")
    assert error_of(response) == (409, "VERSION_ALREADY_DECIDED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_decisions") == 1


async def test_review_changes_need_the_csrf_token(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version = await _in_review(make_context, creative, owner, admin_db)
    token = owner.client.headers.pop("X-CSRF-Token")
    try:
        for response in (
            await owner.client.post(_comments(project["id"], version), json={"body": "x"}),
            await _decide(owner.client, project["id"], version, "REQUEST_CHANGES"),
            await _reopen(owner.client, project["id"]),
        ):
            assert response.status_code == 403, response.text
    finally:
        owner.client.headers["X-CSRF-Token"] = token
    assert await _status(admin_db, project["id"]) == ("REVIEW", 0, None)
    assert await admin_db.fetchval("SELECT count(*) FROM app.review_comments") == 0
