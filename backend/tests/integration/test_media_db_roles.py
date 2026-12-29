"""Database-level defences of the Phase 2 tables, proven as the real roles: the API runtime role
(``kbt_test_app``), the media worker role (``kbt_test_media``) and the agent worker role
(``kbt_test_agent_worker``). Each role can do its own job and nothing the others are trusted with,
row-level security keeps business units apart, and constraints keep cross-unit links impossible.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.creative.drafts import DRAFTABLE
from app.domains.creative.status import TRANSITIONS, ProjectStatus
from app.domains.creative.storyboards import PLANNABLE

from tests.conftest import TestDatabase

HASH = "b" * 64
STATUSES = tuple(status.value for status in ProjectStatus)
# The only status changes each worker makes (docs/phase-2/DESIGN.md sections 5.2 and 9). The agent worker's
# first storyboard plans a project whose brief was approved (``add_storyboard_version``); the media worker
# starts QA, then passes or fails it (``RenderProcessor``). A failed render requested in review puts the
# project back in review (from QA or, failed before QA, from EDITING), and only while the version under review
# is undecided (``REVIEW_MOVES``). Everything else is a person's decision, made through the API.
AGENT_MOVES = frozenset({("BRIEF_APPROVED", "PLANNED")})
REVIEW_MOVES = frozenset({("QA", "REVIEW"), ("EDITING", "REVIEW")})
MEDIA_MOVES = frozenset({("EDITING", "QA"), ("QA", "EDITING")}) | REVIEW_MOVES
MOVE = "UPDATE app.creative_projects SET status = $2, updated_at = now(), version = version + 1 WHERE id = $1"
PHASE2_UNIT_TABLES = {
    "creative_projects",
    "assets",
    "upload_intents",
    "asset_versions",
    "project_assets",
    "creative_briefs",
    "storyboards",
    "render_jobs",
    "version_inputs",
    "review_comments",
    "review_decisions",
    "project_reopenings",
    "delivery_links",
    "delivery_downloads",
}
Denied = asyncpg.exceptions.InsufficientPrivilegeError


async def _connect(url: str) -> asyncpg.Connection:
    return await asyncpg.connect(url)


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.app_url)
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


@pytest.fixture
async def agent_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.agent_worker_url)
    try:
        yield conn
    finally:
        await conn.close()


async def _in_unit(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    """Row-level security context of the current transaction (as ``RlsContext`` sets it)."""
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, true)", "{" + ",".join(str(u) for u in units) + "}"
    )


@pytest.fixture
async def studio(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    """Per unit: a project, a clean uploaded asset with its intent and version, a storyboard, a delivery
    link and one download (inserted as superuser, which bypasses RLS)."""
    user = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, 'studio@kbt.test', 'Studio', 'ACTIVE', 'https://idp', $2, "
        "now(), now())",
        user,
        f"sub-{user}",
    )
    rows: dict[str, Any] = {"user": user, "units": {}}
    for code, unit in business_units.items():
        project, asset, intent, version = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        storyboard, link, download = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        await admin_db.execute(
            "INSERT INTO app.creative_projects (id, business_unit_id, title, status, created_by, created_at, "
            "updated_at) VALUES ($1, $2, $3, 'PLANNED', $4, now(), now())",
            project,
            unit,
            f"Project {code}",
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, "
            "created_at, "
            "updated_at) VALUES ($1, $2, 'VIDEO', $3, 'PROCESSING', 'OWN', $4, now(), now())",
            asset,
            unit,
            f"Clip {code}",
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.upload_intents (id, business_unit_id, kind, status, filename, extension, "
            "mime_type, "
            "size_bytes, sha256, title, source, idempotency_key, request_fingerprint, asset_id, created_by, "
            "created_at, expires_at, completed_at) VALUES ($1, $2, 'VIDEO', 'COMPLETED', 'clip.mp4', 'mp4', "
            "'video/mp4', 1000, $3, 'Clip', 'OWN', $4, $3, $5, $6, now(), now() + interval '1 day', now())",
            intent,
            unit,
            HASH,
            f"key-{intent}",
            asset,
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.asset_versions (id, business_unit_id, asset_id, version_number, provenance, "
            "upload_intent_id, sha256, size_bytes, mime_type, extension, scan_status, probe, storage_key, "
            "duration_seconds, display_width, display_height, has_audio, created_at, updated_at, "
            "processed_at) "
            "VALUES ($1, $2, $3, 1, 'UPLOAD', $4, $5, 1000, 'video/mp4', 'mp4', 'CLEAN', '{}'::jsonb, $6, "
            "4.5, "
            "1920, 1080, true, now(), now(), now())",
            version,
            unit,
            asset,
            intent,
            HASH,
            f"{unit}/{asset}/{version}/original.mp4",
        )
        await admin_db.execute(
            "UPDATE app.assets SET status = 'READY', current_version_id = $2 WHERE id = $1", asset, version
        )
        await admin_db.execute(
            "INSERT INTO app.storyboards (id, business_unit_id, project_id, version_number, spec, spec_hash, "
            "profile, total_duration_seconds, created_by, created_at) VALUES ($1, $2, $3, 1, '{}'::jsonb, "
            "$4, "
            "'landscape_1080p', 4.5, $5, now())",
            storyboard,
            unit,
            project,
            HASH,
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
            "expires_at, "
            "max_downloads, created_by, created_at) VALUES ($1, $2, $3, $4, $5, now() + interval '72 hours', "
            "5, "
            "$6, now())",
            link,
            unit,
            project,
            version,
            b"\x01" * 32,
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.delivery_downloads (id, business_unit_id, link_id, downloaded_at, "
            "client_network) "
            "VALUES ($1, $2, $3, now(), '203.0.113.0/24')",
            download,
            unit,
            link,
        )
        rows["units"][code] = {
            "unit": unit,
            "project": project,
            "asset": asset,
            "intent": intent,
            "version": version,
            "storyboard": storyboard,
            "link": link,
        }
    return rows


@pytest.fixture
async def runs(admin_db: asyncpg.Connection, studio: dict[str, Any]) -> dict[str, uuid.UUID]:
    """Per unit: an agent run working on a task (the drafts an agent writes record their run)."""
    runs: dict[str, uuid.UUID] = {}
    for code, unit in studio["units"].items():
        task, run = uuid.uuid4(), uuid.uuid4()
        await admin_db.execute(
            "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
            "VALUES ($1, $2, $3, 'GENERAL', 'ASSIGNED', 3, $4)",
            task,
            unit["unit"],
            f"Task {code}",
            studio["user"],
        )
        await admin_db.execute(
            "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, "
            "status, requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, "
            "prompt_version, prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, "
            "'orchestrator', 2, 'PLAN_AND_EXECUTE', 'RUNNING', $4, false, $5, $6, 'planner', "
            "'orchestrator.v2', $6, '{}'::jsonb, now(), now())",
            run,
            unit["unit"],
            task,
            studio["user"],
            f"key-{run}",
            HASH,
        )
        runs[code] = run
    return runs


async def _set_status(admin_db: asyncpg.Connection, unit: dict[str, Any], status: str) -> None:
    """Put the unit's project in ``status`` (as superuser). It keeps naming an approved version, as a
    reopened project does, so the approval check constraint never stops a change: only the guards do."""
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = $2, approved_version_id = $3 WHERE id = $1",
        unit["project"],
        status,
        unit["version"],
    )


def _brief(unit: dict[str, Any], user: uuid.UUID, run: uuid.UUID | None) -> dict[str, Any]:
    """The row ``add_brief_version`` writes: a DRAFT, with the run that wrote it when an agent did."""
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit["unit"],
        "project_id": unit["project"],
        "version_number": 1,
        "objective": "Tujuan",
        "audience": "Penonton",
        "key_messages": ["Pesan"],
        "target_duration_seconds": 30,
        "profile": "vertical_1080p",
        "status": "DRAFT",
        "created_by": user,
        "created_by_run_id": run,
        "created_at": datetime.now(UTC),
    }


def _storyboard(unit: dict[str, Any], user: uuid.UUID, run: uuid.UUID | None) -> dict[str, Any]:
    """The row ``add_storyboard_version`` writes after the fixture's version 1."""
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit["unit"],
        "project_id": unit["project"],
        "version_number": 2,
        "spec": "{}",
        "spec_hash": HASH,
        "profile": "landscape_1080p",
        "total_duration_seconds": Decimal("4.5"),
        "created_by": user,
        "created_by_run_id": run,
        "created_at": datetime.now(UTC),
    }


def _drafts(unit: dict[str, Any], user: uuid.UUID, run: uuid.UUID | None) -> dict[str, dict[str, Any]]:
    return {"creative_briefs": _brief(unit, user, run), "storyboards": _storyboard(unit, user, run)}


def test_worker_moves_are_project_transitions() -> None:
    """What the database lets a worker do is a subset of the state machine the API enforces."""
    for current, target in AGENT_MOVES | MEDIA_MOVES:
        assert ProjectStatus(target) in TRANSITIONS[ProjectStatus(current)]


# ---------------------------------------------------------------------- roles and row-level security
@pytest.mark.parametrize("role_url", ["media_url", "agent_worker_url"])
async def test_worker_roles_are_not_privileged_and_own_nothing(
    test_database: TestDatabase, role_url: str
) -> None:
    conn = await _connect(getattr(test_database, role_url))
    try:
        role = await conn.fetchrow(
            "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = "
            "current_user"
        )
        assert dict(role) == {
            "rolsuper": False,
            "rolbypassrls": False,
            "rolcreaterole": False,
            "rolcreatedb": False,
        }
        owned = await conn.fetchval(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND pg_get_userbyid(c.relowner) = current_user"
        )
        assert owned == 0
        with pytest.raises(Denied):
            await conn.execute("CREATE TABLE app.sneaky (id int)")
    finally:
        await conn.close()


async def test_every_phase2_business_unit_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        "SELECT c.relname, c.relrowsecurity, (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS "
        "policies "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relname = ANY($1::text[])",
        list(PHASE2_UNIT_TABLES | {"media_jobs"}),
    )
    protected = {row["relname"] for row in rows if row["relrowsecurity"] and row["policies"]}
    assert protected == PHASE2_UNIT_TABLES  # media_jobs is the documented routing-table exemption


@pytest.mark.parametrize("role_url", ["app_url", "media_url"])
async def test_assets_of_other_units_are_invisible(
    test_database: TestDatabase, studio: dict[str, Any], role_url: str
) -> None:
    stock, client = studio["units"]["STOCK_VIDEO"], studio["units"]["CLIENT_SERVICES"]
    conn = await _connect(getattr(test_database, role_url))
    try:
        async with conn.transaction():
            await _in_unit(conn, stock["unit"])
            assets = {row["id"] for row in await conn.fetch("SELECT id FROM app.assets")}
            versions = {row["id"] for row in await conn.fetch("SELECT id FROM app.asset_versions")}
            assert assets == {stock["asset"]}
            assert versions == {stock["version"]}
            # Writing into another unit is refused by the policy's WITH CHECK, not silently ignored.
            with pytest.raises(Denied, match="row-level security"):
                await conn.execute(
                    "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, "
                    "created_at, updated_at) VALUES ($1, $2, 'VIDEO', 'x', 'PROCESSING', 'OWN', $3, now(), "
                    "now())",
                    uuid.uuid4(),
                    client["unit"],
                    studio["user"],
                )
        async with conn.transaction():
            # No unit in the context: nothing is visible.
            assert await conn.fetchval("SELECT count(*) FROM app.creative_projects") == 0
    finally:
        await conn.close()


async def test_links_across_units_are_impossible(
    admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock, client = studio["units"]["STOCK_VIDEO"], studio["units"]["CLIENT_SERVICES"]
    # Even the superuser (no RLS) cannot select another unit's asset into a project: composite foreign key.
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):
        await admin_db.execute(
            "INSERT INTO app.project_assets (project_id, asset_id, business_unit_id, added_by, added_at) "
            "VALUES ($1, $2, $3, $4, now())",
            stock["project"],
            client["asset"],
            stock["unit"],
            studio["user"],
        )
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):
        await admin_db.execute(
            "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
            "expires_at, "
            "max_downloads, created_by, created_at) VALUES ($1, $2, $3, $4, $5, now() + interval '1 hour', "
            "1, $6, now())",
            uuid.uuid4(),
            stock["unit"],
            stock["project"],
            client["version"],
            b"\x02" * 32,
            studio["user"],
        )


async def test_client_material_must_be_bound_to_its_project(
    admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        await admin_db.execute(
            "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, "
            "created_at, "
            "updated_at) VALUES ($1, $2, 'VIDEO', 'Client clip', 'PROCESSING', 'CLIENT_PROVIDED', $3, now(), "
            "now())",
            uuid.uuid4(),
            stock["unit"],
            studio["user"],
        )
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        await admin_db.execute(
            "UPDATE app.assets SET bound_project_id = $2 WHERE id = $1", stock["asset"], stock["project"]
        )


async def test_one_decision_per_version_and_one_active_render_per_project(
    admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    decision = (
        "INSERT INTO app.review_decisions (id, business_unit_id, project_id, version_id, decision, "
        "revision_round, "
        "decided_by, decision_mfa_at, created_at) VALUES ($1, $2, $3, $4, $5, 0, $6, now(), now())"
    )
    args = (stock["unit"], stock["project"], stock["version"])
    await admin_db.execute(decision, uuid.uuid4(), *args, "APPROVE", studio["user"])
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await admin_db.execute(decision, uuid.uuid4(), *args, "REQUEST_CHANGES", studio["user"])

    await admin_db.execute(*_insert("render_jobs", _render(stock, studio["user"])))
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await admin_db.execute(*_insert("render_jobs", _render(stock, studio["user"])))
    # An idempotency key names one request of its user.
    first = _render(stock, studio["user"]) | {"status": "FAILED", "failure_code": "RENDER_FAILED"}
    await admin_db.execute(*_insert("render_jobs", first))
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await admin_db.execute(
            *_insert(
                "render_jobs",
                _render(stock, studio["user"])
                | {
                    "status": "FAILED",
                    "failure_code": "RENDER_FAILED",
                    "idempotency_key": first["idempotency_key"],
                },
            )
        )


def _reopening(unit: dict[str, Any], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    """The row ``ProjectService.reopen`` writes."""
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit["unit"],
        "project_id": unit["project"],
        "from_status": "APPROVED",
        "approved_version_id": unit["version"],
        "revision_round": 1,
        "reason": "Klien minta logo lebih besar",
        "reopened_by": user,
        "created_at": datetime.now(UTC),
    } | fields


async def test_a_reopening_stays_in_its_unit(app_db: asyncpg.Connection, studio: dict[str, Any]) -> None:
    stock, client = studio["units"]["STOCK_VIDEO"], studio["units"]["CLIENT_SERVICES"]
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        assert await app_db.execute(*_insert("project_reopenings", _reopening(stock, studio["user"]))) == (
            "INSERT 0 1"
        )
        # Another unit's reopening is refused by the policy's WITH CHECK, not silently ignored.
        with pytest.raises(Denied, match="row-level security"):
            await app_db.execute(*_insert("project_reopenings", _reopening(client, studio["user"])))
    async with app_db.transaction():
        await _in_unit(app_db, client["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.project_reopenings") == 0


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"from_status": "REVIEW"}, asyncpg.exceptions.CheckViolationError),
        ({"reason": "   "}, asyncpg.exceptions.CheckViolationError),
        ({"revision_round": 0}, asyncpg.exceptions.CheckViolationError),
        ({"approved_version_id": "CLIENT_SERVICES"}, asyncpg.exceptions.ForeignKeyViolationError),
    ],
)
async def test_a_reopening_names_a_finalized_project_and_its_own_version(
    admin_db: asyncpg.Connection, studio: dict[str, Any], fields: dict[str, Any], error: type[Exception]
) -> None:
    """Even the superuser cannot record a reopening of an open project, without a reason or with another
    unit's version."""
    if fields.get("approved_version_id") == "CLIENT_SERVICES":
        fields = {"approved_version_id": studio["units"]["CLIENT_SERVICES"]["version"]}
    with pytest.raises(error):
        await admin_db.execute(
            *_insert(
                "project_reopenings", _reopening(studio["units"]["STOCK_VIDEO"], studio["user"], **fields)
            )
        )


# ---------------------------------------------------------------------- media worker role
async def test_media_role_does_its_job(media_db: asyncpg.Connection, studio: dict[str, Any]) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    async with media_db.transaction():
        await _in_unit(media_db, stock["unit"])
        updated = await media_db.execute(
            "UPDATE app.asset_versions SET scan_status = 'QUARANTINED', reason_code = 'MALWARE_DETECTED', "
            "quarantine_key = 'q/key', updated_at = now() WHERE id = $1",
            stock["version"],
        )
        assert updated == "UPDATE 1"
        assert (
            await media_db.execute(
                "UPDATE app.assets SET status = 'QUARANTINED', updated_at = now() WHERE id = $1",
                stock["asset"],
            )
            == "UPDATE 1"
        )
        await media_db.execute(
            "INSERT INTO app.notifications (id, business_unit_id, recipient_user_id, kind, title, link_path, "
            "created_at) VALUES ($1, $2, $3, 'ASSET_QUARANTINED', 'Aset dikarantina', $4, now())",
            uuid.uuid4(),
            stock["unit"],
            studio["user"],
            f"/assets/{stock['asset']}",
        )
        # The audit writer reads the last entry hash (and nothing else of the log).
        await media_db.fetchval("SELECT entry_hash FROM app.audit_logs ORDER BY seq DESC LIMIT 1")
        await media_db.execute(
            "INSERT INTO app.media_jobs (id, kind, status, run_after, max_attempts, created_at, updated_at) "
            "VALUES ($1, 'PURGE', 'QUEUED', now(), 1, now(), now())",
            uuid.uuid4(),
        )
        assert (
            await media_db.execute(
                "DELETE FROM app.delivery_downloads WHERE downloaded_at < now() - interval '365 days'"
            )
            == "DELETE 0"
        )
        # The retention purge: an intent's upload removed from storage, an expired intent closed.
        assert (
            await media_db.execute(
                "UPDATE app.upload_intents SET incoming_purged_at = now() WHERE id = $1", stock["intent"]
            )
            == "UPDATE 1"
        )
        assert (
            await media_db.execute(
                "UPDATE app.upload_intents SET status = 'EXPIRED' "
                "WHERE status = 'PENDING' AND expires_at <= now()"
            )
            == "UPDATE 0"
        )


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT email FROM app.users",
        "SELECT id FROM app.users",
        "SELECT * FROM app.user_sessions",
        "SELECT action, safe_metadata FROM app.audit_logs",
        "UPDATE app.assets SET rights_status = 'CONFIRMED'",
        "UPDATE app.assets SET source = 'OWN', bound_project_id = NULL",
        "UPDATE app.asset_versions SET sha256 = repeat('c', 64)",
        "UPDATE app.upload_intents SET sha256 = repeat('c', 64)",
        "UPDATE app.upload_intents SET size_bytes = 1, asset_id = NULL",
        "DELETE FROM app.upload_intents",
        "UPDATE app.storyboards SET spec = '{}'::jsonb",
        "UPDATE app.creative_projects SET approved_version_id = NULL",
        "UPDATE app.creative_briefs SET status = 'APPROVED'",
        "SELECT * FROM app.delivery_links",
        "INSERT INTO app.delivery_links (id) VALUES (gen_random_uuid())",
        "INSERT INTO app.review_decisions (id) VALUES (gen_random_uuid())",
        "SELECT * FROM app.review_decisions",
        "SELECT decision, reason, decided_by FROM app.review_decisions",
        "SELECT * FROM app.project_reopenings",
        "INSERT INTO app.project_reopenings (id) VALUES (gen_random_uuid())",
        "SELECT * FROM app.agent_runs",
        "DELETE FROM app.assets",
        "DELETE FROM app.asset_versions",
        "SELECT app.delivery_link_unit(gen_random_uuid())",
    ],
)
async def test_media_role_cannot_touch_what_it_is_not_trusted_with(
    media_db: asyncpg.Connection, statement: str
) -> None:
    # "permission denied" (a missing grant), not a row-level security refusal, which shares the SQLSTATE.
    with pytest.raises(Denied, match="permission denied"):
        await media_db.execute(statement)


async def _name_output(admin_db: asyncpg.Connection, unit: dict[str, Any]) -> None:
    """The unit's clip stands in for the project's render output (as superuser, which the guard does not
    hold): the guard asks only whether the output's current version was decided."""
    await admin_db.execute(
        "UPDATE app.creative_projects SET output_asset_id = $2 WHERE id = $1", unit["project"], unit["asset"]
    )


async def _decide(admin_db: asyncpg.Connection, studio: dict[str, Any], unit: dict[str, Any]) -> None:
    """A reviewer's decision on the unit's version (as superuser)."""
    await admin_db.execute(
        "INSERT INTO app.review_decisions (id, business_unit_id, project_id, version_id, decision, reason, "
        "revision_round, decided_by, created_at) VALUES (gen_random_uuid(), $1, $2, $3, 'REQUEST_CHANGES', "
        "'Logo kurang besar', 0, $4, now())",
        unit["unit"],
        unit["project"],
        unit["version"],
        studio["user"],
    )


async def test_media_worker_moves_a_project_only_through_qa(
    media_db: asyncpg.Connection, admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    """A render starts QA, then passes it (REVIEW) or fails it (back to EDITING, or back to REVIEW when it was
    requested in review). The media worker's column grant cannot say which values it writes: a trigger holds
    its role to those moves, so no bug in the worker approves, delivers or reopens a project, starts a render
    or skips QA. A reopened project still names its approved version, so the approval check constraint alone
    would not stop it."""
    stock = studio["units"]["STOCK_VIDEO"]
    await _name_output(admin_db, stock)  # with a version still to review: REVIEW_MOVES are allowed
    for current in STATUSES:
        for target in STATUSES:
            await _set_status(admin_db, stock, current)
            async with media_db.transaction():
                await _in_unit(media_db, stock["unit"])
                if target == current or (current, target) in MEDIA_MOVES:
                    assert await media_db.execute(MOVE, stock["project"], target) == "UPDATE 1"
                    continue
                with pytest.raises(
                    Denied, match=f"media worker may not move a project from {current} to {target}"
                ):
                    async with media_db.transaction():
                        await media_db.execute(MOVE, stock["project"], target)


@pytest.mark.parametrize("output", ["none", "decided"])
async def test_media_worker_puts_a_project_in_review_only_with_a_version_to_review(
    media_db: asyncpg.Connection, admin_db: asyncpg.Connection, studio: dict[str, Any], output: str
) -> None:
    """Into REVIEW only while the output's current version is undecided: not before the first version, and
    not once a reviewer decided on it (changes requested, or approved and reopened), so no bug in the worker
    puts a decided version back in front of a reviewer."""
    stock = studio["units"]["STOCK_VIDEO"]
    if output == "decided":
        await _name_output(admin_db, stock)
        await _decide(admin_db, studio, stock)
    for current, target in sorted(REVIEW_MOVES):
        await _set_status(admin_db, stock, current)
        async with media_db.transaction():
            await _in_unit(media_db, stock["unit"])
            with pytest.raises(
                Denied, match=f"media worker may not move a project from {current} to {target}"
            ):
                await media_db.execute(MOVE, stock["project"], target)


async def test_media_role_reads_only_which_versions_were_decided(
    media_db: asyncpg.Connection, admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    """The guard reads decisions as the media worker: it sees which versions were decided in its unit
    (row-level security), never what was decided, why, or by whom."""
    stock, client = studio["units"]["STOCK_VIDEO"], studio["units"]["CLIENT_SERVICES"]
    for unit in (stock, client):
        await _decide(admin_db, studio, unit)
    async with media_db.transaction():
        await _in_unit(media_db, stock["unit"])
        rows = await media_db.fetch("SELECT id, business_unit_id, version_id FROM app.review_decisions")
        assert [(row["business_unit_id"], row["version_id"]) for row in rows] == [
            (stock["unit"], stock["version"])
        ]


async def test_media_worker_names_a_render_output_once(
    media_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    """The first successful render names the project's output asset; every later version is added to it."""
    stock = studio["units"]["STOCK_VIDEO"]
    output = uuid.uuid4()
    name = "UPDATE app.creative_projects SET output_asset_id = $2, updated_at = now() WHERE id = $1"
    async with media_db.transaction():
        await _in_unit(media_db, stock["unit"])
        await media_db.execute(
            "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_at, "
            "updated_at) VALUES ($1, $2, 'RENDER_OUTPUT', 'Project', 'READY', 'RENDERED', now(), now())",
            output,
            stock["unit"],
        )
        with pytest.raises(Denied, match="render output"):  # an uploaded clip is not a render output
            async with media_db.transaction():
                await media_db.execute(name, stock["project"], stock["asset"])
        assert await media_db.execute(name, stock["project"], output) == "UPDATE 1"
        assert await media_db.execute(name, stock["project"], output) == "UPDATE 1"  # unchanged
        for other in (stock["asset"], None):
            with pytest.raises(Denied, match="render output"):
                async with media_db.transaction():
                    await media_db.execute(name, stock["project"], other)


# ---------------------------------------------------------------------- agent worker role
async def test_agent_worker_reads_the_catalog_and_drafts(
    agent_db: asyncpg.Connection, studio: dict[str, Any], runs: dict[str, uuid.UUID]
) -> None:
    stock, client = studio["units"]["STOCK_VIDEO"], studio["units"]["CLIENT_SERVICES"]
    async with agent_db.transaction():
        await _in_unit(agent_db, stock["unit"])
        catalog = await agent_db.fetch(
            "SELECT a.id, a.kind, a.title, v.id AS version_id, v.duration_seconds, v.display_width, "
            "v.size_bytes FROM app.assets a JOIN app.asset_versions v ON v.id = a.current_version_id"
        )
        assert [(row["id"], row["size_bytes"]) for row in catalog] == [(stock["asset"], 1000)]
        users = await agent_db.fetch("SELECT id, display_name, status FROM app.users")
        assert [row["id"] for row in users] == [studio["user"]]
        for table, row in _drafts(stock, studio["user"], runs["STOCK_VIDEO"]).items():
            assert await agent_db.execute(*_insert(table, row)) == "INSERT 0 1"
        # A draft for another unit's project is refused by row-level security.
        with pytest.raises(Denied, match="row-level security"):
            await agent_db.execute(
                *_insert("creative_briefs", _brief(client, studio["user"], runs["CLIENT_SERVICES"]))
            )


DraftOverrides = Callable[[uuid.UUID, uuid.UUID, datetime], dict[str, Any]]  # (user, run, now) -> columns
APPROVALS: dict[str, tuple[str, DraftOverrides]] = {
    # Approving a brief is a person's decision: an update, through the route that checks the approver and
    # audits it. No role inserts one already approved.
    "an approved brief": (
        "creative_briefs",
        lambda user, run, now: {"status": "APPROVED", "approved_by": user, "approved_at": now},
    ),
    "a brief naming its approver": ("creative_briefs", lambda user, run, now: {"approved_by": user}),
}
AGENT_FORGERIES: dict[str, tuple[str, DraftOverrides]] = APPROVALS | {
    # What an agent writes says which run wrote it: it never passes for a person's version.
    "a brief without its run": ("creative_briefs", lambda user, run, now: {"created_by_run_id": None}),
    "a storyboard without its run": ("storyboards", lambda user, run, now: {"created_by_run_id": None}),
}


@pytest.mark.parametrize("case", list(AGENT_FORGERIES))
async def test_agent_worker_inserts_only_drafts_of_its_run(
    agent_db: asyncpg.Connection, studio: dict[str, Any], runs: dict[str, uuid.UUID], case: str
) -> None:
    """Grants cannot say which values an INSERT writes: restrictive policies hold the agent worker's role to
    DRAFT briefs and storyboards that record their run, whatever its code does."""
    table, overrides = AGENT_FORGERIES[case]
    stock = studio["units"]["STOCK_VIDEO"]
    run = runs["STOCK_VIDEO"]
    row = _drafts(stock, studio["user"], run)[table] | overrides(studio["user"], run, datetime.now(UTC))
    async with agent_db.transaction():
        await _in_unit(agent_db, stock["unit"])
        with pytest.raises(Denied, match="row-level security policy"):
            await agent_db.execute(*_insert(table, row))


async def test_agent_worker_drafts_only_into_projects_open_to_drafts(
    agent_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    studio: dict[str, Any],
    runs: dict[str, uuid.UUID],
) -> None:
    """No brief while generating or once final, no storyboard before a brief is approved either: the same
    statuses the drafting tools check (``DRAFTABLE``, ``PLANNABLE``), held in the database."""
    stock = studio["units"]["STOCK_VIDEO"]
    open_to = {
        "creative_briefs": {status.value for status in DRAFTABLE},
        "storyboards": {status.value for status in PLANNABLE},
    }
    for status in STATUSES:
        await _set_status(admin_db, stock, status)
        for table, row in _drafts(stock, studio["user"], runs["STOCK_VIDEO"]).items():
            transaction = agent_db.transaction()
            await transaction.start()
            try:
                await _in_unit(agent_db, stock["unit"])
                if status in open_to[table]:
                    assert await agent_db.execute(*_insert(table, row)) == "INSERT 0 1"
                else:
                    with pytest.raises(Denied, match="row-level security policy"):
                        await agent_db.execute(*_insert(table, row))
            finally:
                await transaction.rollback()  # the next status writes the same version numbers


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT email FROM app.users",
        "SELECT identity_subject FROM app.users",
        "SELECT * FROM app.user_sessions",
        "SELECT action, safe_metadata FROM app.audit_logs",
        "UPDATE app.users SET status = 'ACTIVE'",
        "INSERT INTO app.user_roles (id) VALUES (gen_random_uuid())",
        "UPDATE app.agent_definitions SET is_enabled = true",
        "UPDATE app.agent_controls SET all_runs_paused = false",
        "UPDATE app.approvals SET decided_by = NULL",
        "UPDATE app.approvals SET decision_reason = 'ok'",
        "INSERT INTO app.agent_runs (id) VALUES (gen_random_uuid())",
        "UPDATE app.tasks SET status = 'DONE'",
        "SELECT storage_key FROM app.asset_versions",
        "SELECT preview_key FROM app.asset_versions",
        "SELECT license_note FROM app.assets",
        "SELECT * FROM app.upload_intents",
        "INSERT INTO app.render_jobs (id) VALUES (gen_random_uuid())",
        "UPDATE app.creative_projects SET approved_version_id = NULL",
        "UPDATE app.creative_projects SET approved_brief_id = NULL",
        "UPDATE app.creative_projects SET title = 'x'",
        "UPDATE app.assets SET archived_at = now()",
        "SELECT * FROM app.assets",
        "UPDATE app.creative_briefs SET status = 'APPROVED'",
        "UPDATE app.storyboards SET spec = '{}'::jsonb",
        # It may queue drawings since Phase 7 (test_video_db_security.py) and do nothing else with it.
        "SELECT * FROM app.media_jobs",
        "UPDATE app.media_jobs SET status = 'DONE'",
        "DELETE FROM app.media_jobs",
        "SELECT * FROM app.delivery_links",
        "INSERT INTO app.review_decisions (id) VALUES (gen_random_uuid())",
        "SELECT * FROM app.project_reopenings",
        "INSERT INTO app.project_reopenings (id) VALUES (gen_random_uuid())",
        "SELECT app.delivery_link_unit(gen_random_uuid())",
    ],
)
async def test_agent_worker_cannot_touch_what_it_is_not_trusted_with(
    agent_db: asyncpg.Connection, statement: str
) -> None:
    # "permission denied" (a missing grant), not a row-level security refusal, which shares the SQLSTATE.
    with pytest.raises(Denied, match="permission denied"):
        await agent_db.execute(statement)


async def test_agent_worker_only_plans_a_project(
    agent_db: asyncpg.Connection, admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    """The drafting tools change a project's status in one way: the first storyboard plans a project whose
    brief was approved. The agent worker's column grant cannot say which values it writes: a trigger holds its
    role to that move, so no bug in the worker approves a brief, starts or ends QA, or leaves review."""
    stock = studio["units"]["STOCK_VIDEO"]
    for current in sorted(status.value for status in DRAFTABLE):
        for target in STATUSES:
            await _set_status(admin_db, stock, current)
            async with agent_db.transaction():
                await _in_unit(agent_db, stock["unit"])
                if target == current or (current, target) in AGENT_MOVES:
                    assert await agent_db.execute(MOVE, stock["project"], target) == "UPDATE 1"
                    continue
                with pytest.raises(
                    Denied, match=f"agent worker may not move a project from {current} to {target}"
                ):
                    async with agent_db.transaction():
                        await agent_db.execute(MOVE, stock["project"], target)


async def test_agent_worker_cannot_lock_projects_closed_to_drafts(
    agent_db: asyncpg.Connection, admin_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    """Row locks apply UPDATE policies: the agent worker reads a project being generated or already final but
    can neither lock nor change it, so it never holds up the people working on it."""
    stock = studio["units"]["STOCK_VIDEO"]
    project = stock["project"]
    lock = "SELECT id FROM app.creative_projects WHERE id = $1 FOR NO KEY UPDATE"
    read = "SELECT status FROM app.creative_projects WHERE id = $1"
    for status in STATUSES:
        await _set_status(admin_db, stock, status)
        async with agent_db.transaction():
            await _in_unit(agent_db, stock["unit"])
            assert await agent_db.fetchval(read, project) == status  # always readable
            if ProjectStatus(status) in DRAFTABLE:
                assert await agent_db.fetchval(lock, project) == project
            else:
                assert await agent_db.fetchval(lock, project) is None
                assert await agent_db.execute(MOVE, project, status) == "UPDATE 0"


# ---------------------------------------------------------------------- API runtime role
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.asset_versions SET sha256 = repeat('c', 64)",
        "UPDATE app.asset_versions SET scan_status = 'CLEAN'",
        "UPDATE app.asset_versions SET storage_key = 'x'",
        "UPDATE app.assets SET status = 'READY'",
        "UPDATE app.assets SET current_version_id = NULL",
        "UPDATE app.assets SET source = 'OWN'",
        "UPDATE app.assets SET kind = 'IMAGE'",
        "UPDATE app.storyboards SET spec = '{}'::jsonb",
        "UPDATE app.creative_briefs SET objective = 'x'",
        "UPDATE app.creative_projects SET output_asset_id = NULL",
        "UPDATE app.render_jobs SET status = 'SUCCEEDED'",
        "UPDATE app.delivery_links SET secret_hash = '\\x00'::bytea",
        "UPDATE app.delivery_links SET expires_at = now()",
        "UPDATE app.delivery_links SET max_downloads = 20",
        "DELETE FROM app.delivery_downloads",
        "DELETE FROM app.delivery_links",
        "DELETE FROM app.review_decisions",
        "UPDATE app.review_decisions SET decision = 'APPROVE'",
        "UPDATE app.review_comments SET body = 'x'",
        "DELETE FROM app.review_comments",
        "UPDATE app.project_reopenings SET reason = 'x'",
        "DELETE FROM app.project_reopenings",
        "DELETE FROM app.assets",
        "SELECT * FROM app.media_jobs",
        "UPDATE app.media_jobs SET status = 'DONE'",
        "INSERT INTO app.version_inputs (output_version_id) VALUES (gen_random_uuid())",
    ],
)
async def test_runtime_role_cannot_rewrite_media_history(app_db: asyncpg.Connection, statement: str) -> None:
    # "permission denied" (a missing grant), not a row-level security refusal, which shares the SQLSTATE.
    with pytest.raises(Denied, match="permission denied"):
        await app_db.execute(statement)


def _insert(table: str, row: dict[str, Any]) -> tuple[str, ...]:
    placeholders = ", ".join(f"${number}" for number in range(1, len(row) + 1))
    return (f"INSERT INTO app.{table} ({', '.join(row)}) VALUES ({placeholders})", *row.values())


def _upload(unit: uuid.UUID, user: uuid.UUID) -> dict[str, dict[str, Any]]:
    """The rows ``UploadService.complete`` writes for a new upload: its intent, a PROCESSING asset without a
    current version and a SCANNING version with nothing the media worker finds filled in."""
    intent, asset, version, now = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), datetime.now(UTC)
    return {
        "upload_intents": {
            "id": intent,
            "business_unit_id": unit,
            "kind": "VIDEO",
            "status": "PENDING",
            "filename": "clip.mp4",
            "extension": "mp4",
            "mime_type": "video/mp4",
            "size_bytes": 1000,
            "sha256": HASH,
            "title": "Clip",
            "source": "OWN",
            "idempotency_key": f"key-{intent}",
            "request_fingerprint": HASH,
            "created_by": user,
            "created_at": now,
            "expires_at": now + timedelta(days=1),
        },
        "assets": {
            "id": asset,
            "business_unit_id": unit,
            "kind": "VIDEO",
            "title": "Clip",
            "status": "PROCESSING",
            "source": "OWN",
            "created_by": user,
            "created_at": now,
            "updated_at": now,
        },
        "asset_versions": {
            "id": version,
            "business_unit_id": unit,
            "asset_id": asset,
            "version_number": 1,
            "provenance": "UPLOAD",
            "upload_intent_id": intent,
            "sha256": HASH,
            "size_bytes": 1000,
            "mime_type": "video/mp4",
            "extension": "mp4",
            "scan_status": "SCANNING",
            "created_at": now,
            "updated_at": now,
        },
    }


async def test_runtime_role_starts_an_upload(app_db: asyncpg.Connection, studio: dict[str, Any]) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    rows = _upload(stock["unit"], studio["user"])
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        for table, row in rows.items():
            await app_db.execute(*_insert(table, row))
    version = rows["asset_versions"]["id"]
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        assert await app_db.fetchval("SELECT scan_status FROM app.asset_versions WHERE id = $1", version) == (
            "SCANNING"
        )


Overrides = Callable[[dict[str, Any], datetime], dict[str, Any]]
WORKER_DECISIONS: dict[str, tuple[str, Overrides]] = {
    # What an asset shows: the media worker sets these once a version is clean.
    "a ready asset": ("assets", lambda unit, now: {"status": "READY"}),
    "an asset showing a version": ("assets", lambda unit, now: {"current_version_id": unit["version"]}),
    "a render output": ("assets", lambda unit, now: {"kind": "RENDER_OUTPUT", "source": "RENDERED"}),
    # Rights start undecided; deciding them is an update, audited by the rights route.
    "confirmed rights": (
        "assets",
        lambda unit, now: {
            "rights_status": "CONFIRMED",
            "rights_decided_by": unit["decider"],
            "rights_decided_at": now,
        },
    ),
    # What a version is: only the scan and the sandbox decide it.
    "a clean version": (
        "asset_versions",
        lambda unit, now: {
            "scan_status": "CLEAN",
            "storage_key": f"{unit['unit']}/{uuid.uuid4()}/{uuid.uuid4()}/original.mp4",
            "probe": "{}",
            "processed_at": now,
        },
    ),
    "a rejected version": (
        "asset_versions",
        lambda unit, now: {"scan_status": "REJECTED", "reason_code": "TOO_LONG", "processed_at": now},
    ),
    "a stored file": (
        "asset_versions",
        lambda unit, now: {"storage_key": f"{unit['unit']}/{uuid.uuid4()}/{uuid.uuid4()}/original.mp4"},
    ),
    "a thumbnail": (
        "asset_versions",
        lambda unit, now: {"thumbnail_key": f"{unit['unit']}/{uuid.uuid4()}/{uuid.uuid4()}/thumb.jpg"},
    ),
    "a probe": ("asset_versions", lambda unit, now: {"probe": "{}", "duration_seconds": 4.5}),
    "a rendered version": (
        "asset_versions",
        lambda unit, now: {"provenance": "RENDER", "upload_intent_id": None, "render_job_id": uuid.uuid4()},
    ),
}


@pytest.mark.parametrize("case", list(WORKER_DECISIONS))
async def test_runtime_role_cannot_insert_what_the_media_worker_decides(
    app_db: asyncpg.Connection, studio: dict[str, Any], case: str
) -> None:
    """Grants cannot say which values an INSERT writes: a restrictive row-level policy holds the API role
    to the rows an upload starts with, so no bug in the API can create a clean, shown or decided upload."""
    table, overrides = WORKER_DECISIONS[case]
    stock = studio["units"]["STOCK_VIDEO"]
    rows = _upload(stock["unit"], studio["user"])
    rows[table] |= overrides({**stock, "decider": studio["user"]}, datetime.now(UTC))
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        await app_db.execute(*_insert("upload_intents", rows["upload_intents"]))
        if table == "asset_versions":
            await app_db.execute(*_insert("assets", rows["assets"]))
        with pytest.raises(Denied, match="row-level security policy"):
            await app_db.execute(*_insert(table, rows[table]))


def _render(unit: dict[str, Any], user: uuid.UUID) -> dict[str, Any]:
    """The row ``RenderService.request`` writes: a QUEUED render with nothing the media worker finds out."""
    render, now = uuid.uuid4(), datetime.now(UTC)
    return {
        "id": render,
        "business_unit_id": unit["unit"],
        "project_id": unit["project"],
        "storyboard_id": unit["storyboard"],
        "profile": "landscape_1080p",
        "status": "QUEUED",
        "requested_by": user,
        "idempotency_key": f"render-{render}",
        "request_fingerprint": HASH,
        "created_at": now,
        "updated_at": now,
    }


async def test_runtime_role_requests_a_render_as_queued(
    app_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        assert await app_db.execute(*_insert("render_jobs", _render(stock, studio["user"]))) == "INSERT 0 1"


RenderOverrides = Callable[[dict[str, Any], datetime], dict[str, Any]]
RENDER_DECISIONS: dict[str, RenderOverrides] = {
    "rendering": lambda unit, now: {"status": "RENDERING", "started_at": now},
    "in QA": lambda unit, now: {"status": "QA"},
    "succeeded": lambda unit, now: {"status": "SUCCEEDED", "output_version_id": unit["version"]},
    "failed": lambda unit, now: {"status": "FAILED", "failure_code": "RENDER_FAILED", "finished_at": now},
    "failed QA": lambda unit, now: {"status": "QA_FAILED", "failure_code": "QA_TOO_MUCH_BLACK"},
    "a failure code": lambda unit, now: {"failure_code": "RENDER_FAILED"},
    "a QA report": lambda unit, now: {"qa_report": '{"failures": []}'},
    "tool versions": lambda unit, now: {"tool_versions": '{"ffmpeg": "9.1"}'},
    "a start": lambda unit, now: {"started_at": now},
    "an end": lambda unit, now: {"finished_at": now},
}


@pytest.mark.parametrize("case", list(RENDER_DECISIONS))
async def test_runtime_role_cannot_insert_how_a_render_ends(
    app_db: asyncpg.Connection, studio: dict[str, Any], case: str
) -> None:
    """How a render goes is the media worker's to say: the API role has no UPDATE on render jobs, and a
    restrictive policy holds its INSERT to a QUEUED render with nothing found out yet."""
    stock = studio["units"]["STOCK_VIDEO"]
    row = _render(stock, studio["user"]) | RENDER_DECISIONS[case](stock, datetime.now(UTC))
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        with pytest.raises(Denied, match="row-level security policy"):
            await app_db.execute(*_insert("render_jobs", row))


async def test_runtime_role_inserts_drafts_people_write(
    app_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        for table, row in _drafts(stock, studio["user"], None).items():
            assert await app_db.execute(*_insert(table, row)) == "INSERT 0 1"


API_FORGERIES: dict[str, tuple[str, DraftOverrides]] = APPROVALS | {
    # Only the agent worker writes what an agent run drafted.
    "a brief claiming a run": ("creative_briefs", lambda user, run, now: {"created_by_run_id": run}),
    "a storyboard claiming a run": ("storyboards", lambda user, run, now: {"created_by_run_id": run}),
}


@pytest.mark.parametrize("case", list(API_FORGERIES))
async def test_runtime_role_inserts_only_unapproved_drafts_of_people(
    app_db: asyncpg.Connection, studio: dict[str, Any], runs: dict[str, uuid.UUID], case: str
) -> None:
    """The API writes a person's brief as a DRAFT and approves it by an update (``approve``, audited): a
    restrictive policy holds its INSERT to that, and to versions no agent run claims."""
    table, overrides = API_FORGERIES[case]
    stock = studio["units"]["STOCK_VIDEO"]
    row = _drafts(stock, studio["user"], None)[table] | overrides(
        studio["user"], runs["STOCK_VIDEO"], datetime.now(UTC)
    )
    async with app_db.transaction():
        await _in_unit(app_db, stock["unit"])
        with pytest.raises(Denied, match="row-level security policy"):
            await app_db.execute(*_insert(table, row))


async def test_delivery_link_unit_reveals_only_the_unit(
    app_db: asyncpg.Connection, studio: dict[str, Any]
) -> None:
    stock = studio["units"]["STOCK_VIDEO"]
    async with app_db.transaction():
        # Without a unit in the context the link row itself stays invisible...
        assert await app_db.fetchval("SELECT count(*) FROM app.delivery_links") == 0
        # ...but the anonymous redeem can learn its unit, then scope the transaction to it.
        assert await app_db.fetchval("SELECT app.delivery_link_unit($1)", stock["link"]) == stock["unit"]
        assert await app_db.fetchval("SELECT app.delivery_link_unit($1)", uuid.uuid4()) is None
        await _in_unit(app_db, stock["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.delivery_links") == 1
    definer = await app_db.fetchval(
        "SELECT prosecdef FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'app' AND p.proname = 'delivery_link_unit'"
    )
    assert definer is True
