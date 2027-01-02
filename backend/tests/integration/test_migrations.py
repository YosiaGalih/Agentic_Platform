"""Migrations: reversible on a fresh database, and the ORM mappings match the migrated schema."""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.core.config import to_asyncpg_url
from app.infrastructure.models import Base
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import (
    AGENT_WORKER_ROLE,
    MEDIA_ROLE,
    SCHEDULER_ROLE,
    RolePasswords,
    TestDatabase,
    _drop,
    _provision,
    run_migrations,
)
from tests.support.campaigns import insert_campaign
from tests.support.creative import insert_asset
from tests.support.finance import DAY, insert_cost, insert_lock, insert_proof
from tests.support.knowledge import insert_document
from tests.support.marketing import (
    insert_brand_voice,
    insert_copy,
    insert_post,
    insert_post_asset,
    insert_publication_file,
    insert_run,
)
from tests.support.publishing import insert_publication


def _password(url: str) -> str:
    return urlsplit(url).password or ""


@pytest.fixture
async def scratch_database(test_database: TestDatabase) -> AsyncIterator[TestDatabase]:
    """A second, empty database owned by the same roles (their passwords are kept unchanged)."""
    name = f"kbt_mig_{secrets.token_hex(5)}"
    passwords = RolePasswords(
        migrator=_password(test_database.migrator_url),
        app=_password(test_database.app_url),
        media=_password(test_database.media_url),
        agent_worker=_password(test_database.agent_worker_url),
        scheduler=_password(test_database.scheduler_url),
    )
    await _provision(name, passwords)
    try:
        yield passwords.database(name)
    finally:
        await _drop(name)


async def _app_objects(admin_url: str) -> set[str]:
    conn = await asyncpg.connect(admin_url)
    try:
        rows = await conn.fetch(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p', 'v', 'm', 'S') "
            "UNION SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'app'"
        )
    finally:
        await conn.close()
    return {row[0] for row in rows}


async def test_migrations_round_trip(scratch_database: TestDatabase) -> None:
    await asyncio.to_thread(run_migrations, scratch_database.migrator_url)
    migrated = await _app_objects(scratch_database.admin_url)
    assert {"users", "user_roles", "user_sessions", "audit_logs", "tasks", "business_units"} <= migrated

    await asyncio.to_thread(run_migrations, scratch_database.migrator_url, "base", downgrade=True)
    assert await _app_objects(scratch_database.admin_url) <= {"alembic_version"}

    await asyncio.to_thread(run_migrations, scratch_database.migrator_url)
    assert await _app_objects(scratch_database.admin_url) == migrated


async def _project_guard(admin_url: str) -> tuple[str, bool]:
    """The project guard's definition, and whether the media worker reads which versions were decided."""
    conn = await asyncpg.connect(admin_url)
    try:
        definition = await conn.fetchval(
            "SELECT pg_get_functiondef('app.guard_project_update()'::regprocedure)"
        )
        decided = await conn.fetchval(
            "SELECT has_column_privilege($1, 'app.review_decisions', 'version_id', 'SELECT')", MEDIA_ROLE
        )
    finally:
        await conn.close()
    return definition, decided


async def test_0004_rolls_back_to_the_0003_project_guard(scratch_database: TestDatabase) -> None:
    """0004 replaces the guard in place (the trigger keeps calling it); its downgrade restores 0003's
    exactly."""
    url = scratch_database.migrator_url
    await asyncio.to_thread(run_migrations, url, "0003_creative_studio")
    before = await _project_guard(scratch_database.admin_url)
    assert before[1] is False

    await asyncio.to_thread(run_migrations, url, "0004_review_after_failed_render")
    upgraded = await _project_guard(scratch_database.admin_url)
    assert upgraded[1] is True
    assert "app.review_decisions" in upgraded[0]
    assert "app.review_decisions" not in before[0]

    await asyncio.to_thread(run_migrations, url, "0003_creative_studio", downgrade=True)
    assert await _project_guard(scratch_database.admin_url) == before


def _diff(sync_conn: Connection) -> list[Any]:
    context = MigrationContext.configure(
        sync_conn,
        opts={
            "include_schemas": True,
            "include_name": lambda name, type_, _parent: type_ != "schema" or name == "app",
            "compare_type": True,
            "compare_server_default": False,  # defaults live in the migration DDL only
        },
    )
    # Constraints, foreign keys and indexes are owned by the migration DDL; the mappings must agree
    # on tables, columns, types and nullability - the things a wrong mapping silently breaks.
    relevant = {"add_table", "remove_table", "add_column", "remove_column", "modify_type", "modify_nullable"}
    found: list[Any] = []
    for difference in compare_metadata(context, Base.metadata):
        operations = difference if isinstance(difference, list) else [difference]
        found.extend(op for op in operations if op[0] in relevant and "alembic_version" not in str(op))
    return found


async def test_orm_mappings_match_the_migrated_schema(test_database: TestDatabase) -> None:
    engine = create_async_engine(to_asyncpg_url(test_database.admin_url), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            differences = await conn.run_sync(_diff)
    finally:
        await engine.dispose()
    assert differences == []


async def _schema_of(admin_url: str, tables: set[str] | None = None) -> dict[str, Any]:
    """Columns, constraints, indexes, policies and table privileges of the ``app`` tables (all, or
    ``tables``)."""
    conn = await asyncpg.connect(admin_url)
    try:
        names = tables or {
            r[0] for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'app'")
        }
        columns = await conn.fetch(
            "SELECT table_name, column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = ANY($1::text[]) ORDER BY 1, 2",
            sorted(names),
        )
        constraints = await conn.fetch(
            "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
            "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = 'app' "
            "AND c.conrelid::regclass::text = ANY($1::text[]) ORDER BY 1, 2",
            [f"app.{t}" for t in sorted(names)],
        )
        indexes = await conn.fetch(
            "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'app' "
            "AND tablename = ANY($1::text[]) ORDER BY 1, 2",
            sorted(names),
        )
        policies = await conn.fetch(
            "SELECT tablename, policyname, permissive, roles::text, cmd, qual, with_check FROM pg_policies "
            "WHERE schemaname = 'app' AND tablename = ANY($1::text[]) ORDER BY 1, 2",
            sorted(names),
        )
        privileges = await conn.fetch(
            "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges "
            "WHERE table_schema = 'app' AND table_name = ANY($1::text[]) AND grantee LIKE 'kbt_%' "
            "ORDER BY 1, 2, 3, 4",
            sorted(names),
        )
    finally:
        await conn.close()
    return {
        "tables": sorted(names),
        "columns": [tuple(r) for r in columns],
        "constraints": [tuple(r) for r in constraints],
        "indexes": [tuple(r) for r in indexes],
        "policies": [tuple(r) for r in policies],
        "privileges": [tuple(r) for r in privileges],
    }


async def test_0005_adds_only_stock_objects_and_rolls_back(scratch_database: TestDatabase) -> None:
    """The stock migration changes no Phase 0-2 table (columns, constraints, indexes, policies, grants), and
    its downgrade leaves the schema exactly as 0004 left it."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0004_review_after_failed_render")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)

    await asyncio.to_thread(run_migrations, url, "0005_stock_video")
    after = await _schema_of(admin, set(before["tables"]))
    assert after == before
    added = await _app_objects(admin) - before_objects
    assert added >= {
        "stock_platforms",
        "stock_ideas",
        "stock_items",
        "stock_metadata_versions",
        "stock_submissions",
        "stock_submission_transitions",
        "royalty_mappings",
        "royalty_imports",
        "royalty_lines",
        "guard_royalty_line_update",
    }
    assert all(name.startswith(("stock_", "royalty_", "guard_royalty_")) for name in added), added

    await asyncio.to_thread(run_migrations, url, "0004_review_after_failed_render", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before


PHASE2_TABLES_0006_EXTENDS = {"review_decisions", "project_reopenings", "delivery_links", "media_jobs"}


def _added(after: dict[str, Any], before: dict[str, Any], key: str) -> set[tuple[str, str]]:
    return {row[:2] for row in set(after[key]) - set(before[key])}


def _removed(after: dict[str, Any], before: dict[str, Any], key: str) -> set[tuple[str, str]]:
    return {row[:2] for row in set(before[key]) - set(after[key])}


async def test_0006_adds_client_objects_and_rolls_back(scratch_database: TestDatabase) -> None:
    """The client migration leaves every Phase 0-3 table as it was, except four Phase 2 tables that gain
    exactly the columns and constraints of section 8 (who asked for a revision, the override of a delivery
    link and its revoke reason PROJECT_CANCELLED, the new media job kinds), and its downgrade leaves the
    schema exactly as 0005 left it."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0005_stock_video")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)
    untouched = set(before["tables"]) - PHASE2_TABLES_0006_EXTENDS
    before_untouched = await _schema_of(admin, untouched)
    before_extended = await _schema_of(admin, PHASE2_TABLES_0006_EXTENDS)

    await asyncio.to_thread(run_migrations, url, "0006_client_services")
    assert await _schema_of(admin, untouched) == before_untouched
    extended = await _schema_of(admin, PHASE2_TABLES_0006_EXTENDS)
    assert _added(extended, before_extended, "columns") == {
        ("delivery_links", "client_override_id"),
        ("project_reopenings", "client_requested"),
        ("review_decisions", "client_requested"),
    }
    assert _removed(extended, before_extended, "columns") == set()
    assert _removed(extended, before_extended, "constraints") == {
        ("app.media_jobs", "media_jobs_kind_check"),
        ("app.delivery_links", "delivery_links_revoke_reason_check"),
    }
    assert _added(extended, before_extended, "constraints") == {
        ("app.media_jobs", "media_jobs_kind_check"),
        ("app.delivery_links", "delivery_links_revoke_reason_check"),  # + PROJECT_CANCELLED
        ("app.delivery_links", "uq_delivery_links_client_override"),
        ("app.delivery_links", "fk_delivery_links_client_override_same_unit"),
    }
    assert _removed(extended, before_extended, "indexes") == set()
    assert _added(extended, before_extended, "indexes") == {
        ("delivery_links", "uq_delivery_links_client_override")
    }
    assert extended["policies"] == before_extended["policies"]
    assert _removed(extended, before_extended, "privileges") == set()
    new_columns = {"client_override_id", "client_requested"}
    assert all(
        row[2] in new_columns for row in set(extended["privileges"]) - set(before_extended["privileges"])
    )

    added = await _app_objects(admin) - before_objects
    assert added >= {
        "clients",
        "client_quotes",
        "client_invoices",
        "client_payments",
        "client_refunds",
        "document_counters",
        "client_agent_drafts",
        "client_task_links",
        "client_changed_columns",
        "guard_client_invoice_update",
        "guard_document_counter_update",
    }
    assert all(
        name == "clients"
        or name.startswith(("client_", "document_counters", "guard_client_", "guard_document_"))
        for name in added
    ), added

    await asyncio.to_thread(run_migrations, url, "0005_stock_video", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before


async def test_0007_adds_only_kopi_objects_and_rolls_back(scratch_database: TestDatabase) -> None:
    """The first Kopi migration leaves every Phase 0-4 table exactly as it was (columns, constraints, indexes,
    policies, privileges), adds only Kopi tables and guard functions, and its downgrade leaves the schema
    exactly as 0006 left it."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0006_client_services")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)

    await asyncio.to_thread(run_migrations, url, "0007_kopi_retail")
    assert await _schema_of(admin, set(before["tables"])) == before
    added = await _app_objects(admin) - before_objects
    assert added >= {
        "kopi_items",
        "kopi_stock_balances",
        "kopi_recipes",
        "kopi_stock_movements",
        "kopi_cash_movements",
        "kopi_changed_columns",
        "guard_kopi_append_only",
        "guard_kopi_recipe_content_change",
    }
    assert all(name.startswith(("kopi_", "guard_kopi_")) for name in added), added

    await asyncio.to_thread(run_migrations, url, "0006_client_services", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before


TABLES_0008_EXTENDS = {"model_usage_ledger", "worker_heartbeats", "agent_runs", "tasks", "notifications"}


def _without_the_scheduler(schema: dict[str, Any]) -> dict[str, Any]:
    """The rights of the role that arrives with 0008 are held by ``test_scheduler_db_security.py``."""
    return schema | {"privileges": [row for row in schema["privileges"] if row[0] != SCHEDULER_ROLE]}


async def test_0008_adds_autonomy_objects_and_rolls_back(scratch_database: TestDatabase) -> None:
    """Phase 6 leaves every earlier table as it was, except the usage ledger (a call belongs to a run or to
    an evaluation), the worker heartbeats (the engine), the runs (which firing of an automation a run belongs
    to), the notifications (four kinds more) and what the scheduler and the API may do with tasks and runs;
    its downgrade leaves the schema exactly as 0007 left it, the daily total of the workspace included."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0007_kopi_retail")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)
    before_total = await _function_source(admin, "model_usage_total")
    untouched = set(before["tables"]) - TABLES_0008_EXTENDS
    before_untouched = await _schema_of(admin, untouched)
    before_extended = await _schema_of(admin, TABLES_0008_EXTENDS)

    await asyncio.to_thread(run_migrations, url, "0008_controlled_autonomy")
    assert _without_the_scheduler(await _schema_of(admin, untouched)) == before_untouched
    extended = _without_the_scheduler(await _schema_of(admin, TABLES_0008_EXTENDS))
    assert _added(extended, before_extended, "columns") == {
        ("model_usage_ledger", "run_id"),  # may be NULL now
        ("model_usage_ledger", "eval_run_id"),
        ("worker_heartbeats", "model_id"),
        ("worker_heartbeats", "effort"),
        ("agent_runs", "automation_firing_id"),
    }
    assert _removed(extended, before_extended, "columns") == {("model_usage_ledger", "run_id")}
    assert _removed(extended, before_extended, "constraints") == {
        ("app.model_usage_ledger", "model_usage_ledger_run_id_not_null"),
        ("app.notifications", "notifications_kind_check"),
    }
    assert _added(extended, before_extended, "constraints") == {
        ("app.model_usage_ledger", "ck_model_usage_one_source"),
        ("app.model_usage_ledger", "model_usage_ledger_eval_run_id_fkey"),
        ("app.worker_heartbeats", "worker_heartbeats_effort_check"),
        ("app.agent_runs", "fk_agent_runs_firing_same_unit"),
        ("app.notifications", "notifications_kind_check"),
    }
    assert _removed(extended, before_extended, "policies") == set()
    new_policies = set(extended["policies"]) - set(before_extended["policies"])
    assert {row[:2] for row in new_policies} == {
        ("agent_runs", "agent_runs_api_starts_no_automatic_run"),
        ("agent_runs", "agent_runs_scheduler_sees_automatic_runs"),
        ("agent_runs", "agent_runs_scheduler_starts_live_firings"),
        ("tasks", "tasks_scheduler_touches_its_own"),
        ("tasks", "tasks_scheduler_creates_for_live_firings"),
    }
    assert {row[2] for row in new_policies} == {"RESTRICTIVE"}
    assert _removed(extended, before_extended, "privileges") == set()
    new_columns = {"eval_run_id", "model_id", "effort", "automation_firing_id"}
    assert all(
        row[2] in new_columns for row in set(extended["privileges"]) - set(before_extended["privileges"])
    )
    added = await _app_objects(admin) - before_objects
    assert added == {
        "agent_eval_runs",
        "agent_eval_scores",
        "agent_eval_results",
        "agent_draft_feedback",
        "eval_usage_total",
        "eval_run_usage",
        "guard_agent_eval_run",
        "guard_agent_eval_score",
        "guard_agent_eval_result",
        "guard_agent_draft_feedback",
        "insight_rule_settings",
        "insight_dismissals",
        "automations",
        "automation_firings",
        "scheduler_heartbeats",
        "system_notices",
        "guard_automation",
        "guard_automation_firing",
        "task_exists",
        "task_has_active_run",
    }

    await asyncio.to_thread(run_migrations, url, "0007_kopi_retail", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before
    assert await _function_source(admin, "model_usage_total") == before_total


async def _function_source(admin_url: str, name: str) -> str:
    conn = await asyncpg.connect(admin_url)
    try:
        source = await conn.fetchval(
            "SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'app' AND p.proname = $1",
            name,
        )
    finally:
        await conn.close()
    return " ".join(str(source).split())


TABLES_0009_EXTENDS = {"model_usage_ledger", "media_jobs", "notifications"}


async def test_0009_adds_video_objects_and_rolls_back(scratch_database: TestDatabase) -> None:
    """Phase 7 M1 leaves every earlier table as it was, except the usage ledger (a call may belong to a
    video), the media jobs (two kinds more, and the agent worker adds them) and the notifications (two kinds
    more); its downgrade leaves the schema exactly as 0008 left it, the agents' daily total included."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0008_controlled_autonomy")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)
    before_total = await _function_source(admin, "model_usage_total")
    untouched = set(before["tables"]) - TABLES_0009_EXTENDS
    before_untouched = await _schema_of(admin, untouched)
    before_extended = await _schema_of(admin, TABLES_0009_EXTENDS)

    await asyncio.to_thread(run_migrations, url, "0009_video_generation")
    assert await _schema_of(admin, untouched) == before_untouched
    extended = await _schema_of(admin, TABLES_0009_EXTENDS)
    assert _added(extended, before_extended, "columns") == {("model_usage_ledger", "video_version_id")}
    assert _removed(extended, before_extended, "columns") == set()
    kinds = {
        ("app.media_jobs", "media_jobs_kind_check"),
        ("app.notifications", "notifications_kind_check"),
        ("app.model_usage_ledger", "ck_model_usage_one_source"),
    }
    assert _removed(extended, before_extended, "constraints") == kinds
    assert _added(extended, before_extended, "constraints") == kinds | {
        ("app.model_usage_ledger", "fk_model_usage_video_same_unit")
    }
    assert _removed(extended, before_extended, "policies") == set()
    new_policies = set(extended["policies"]) - set(before_extended["policies"])
    assert {row[:3] for row in new_policies} == {
        ("model_usage_ledger", "model_usage_api_books_no_video_insert", "RESTRICTIVE"),
        ("model_usage_ledger", "model_usage_api_books_no_video_update", "RESTRICTIVE"),
    }
    assert _removed(extended, before_extended, "privileges") == set()
    assert {
        (row[0], row[1])
        for row in set(extended["privileges"]) - set(before_extended["privileges"])
        if row[2] != "video_version_id"
    } == {(AGENT_WORKER_ROLE, "media_jobs")}
    assert await _app_objects(admin) - before_objects == {
        "video_projects",
        "video_versions",
        "video_scenes",
        "video_steps",
        "video_stills",
        "video_usage_total",
        "video_version_usage",
        "guard_video_project",
        "guard_video_version",
        "guard_video_scene",
        "guard_video_step",
        "guard_media_job_of_agent",
    }

    await asyncio.to_thread(run_migrations, url, "0008_controlled_autonomy", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before
    assert await _function_source(admin, "model_usage_total") == before_total


TABLES_0010_EXTENDS = {
    "video_projects",
    "video_versions",
    "video_stills",
    "asset_versions",
    "stock_items",
    "media_jobs",
}


async def test_0010_adds_finals_and_rolls_back(scratch_database: TestDatabase) -> None:
    """Final videos leave every other table as it was, and give the media worker and the API only what a final
    needs; the downgrade leaves the schema and the guards exactly as 0009 left them."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    guards = ("guard_video_project", "guard_video_version")
    await asyncio.to_thread(run_migrations, url, "0009_video_generation")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)
    before_guards = [await _function_source(admin, name) for name in guards]
    untouched = set(before["tables"]) - TABLES_0010_EXTENDS
    before_untouched = await _schema_of(admin, untouched)
    before_extended = await _schema_of(admin, TABLES_0010_EXTENDS)

    await asyncio.to_thread(run_migrations, url, "0010_video_finals")
    assert await _schema_of(admin, untouched) == before_untouched
    extended = await _schema_of(admin, TABLES_0010_EXTENDS)
    assert _added(extended, before_extended, "columns") == {
        ("video_versions", "files_removed_at"),
        ("asset_versions", "video_final_id"),
        ("video_stills", "image"),  # retention removes the picture and keeps what was found in it
    }
    assert _removed(extended, before_extended, "columns") == {("video_stills", "image")}
    assert _added(extended, before_extended, "policies") == set()
    assert _removed(extended, before_extended, "policies") == set()
    assert _removed(extended, before_extended, "privileges") == set()
    # Whoever reads or writes one of these tables whole does so with the new columns too; the media worker
    # says when a file was removed.
    added = set(extended["privileges"]) - set(before_extended["privileges"])
    assert {row[2] for row in added} == {"files_removed_at", "video_final_id"}
    assert (MEDIA_ROLE, "video_versions", "files_removed_at", "UPDATE") in added
    assert await _app_objects(admin) - before_objects == {
        "video_finals",
        "guard_video_final",
        "guard_video_still",
    }

    await asyncio.to_thread(run_migrations, url, "0009_video_generation", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before
    assert [await _function_source(admin, name) for name in guards] == before_guards


async def test_0011_adds_publications_and_rolls_back(scratch_database: TestDatabase) -> None:
    """Publications are three new tables and one more kind of notification; everything else stays."""
    url, admin = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0010_video_finals")
    before = await _schema_of(admin)
    before_objects = await _app_objects(admin)
    untouched = set(before["tables"]) - {"notifications"}
    before_untouched = await _schema_of(admin, untouched)

    await asyncio.to_thread(run_migrations, url, "0011_publications")
    assert await _schema_of(admin, untouched) == before_untouched
    assert await _app_objects(admin) - before_objects == {
        "publications",
        "publication_transitions",
        "video_captions",
        "guard_publication",
        "guard_publication_transition",
        "guard_video_caption",
    }

    await asyncio.to_thread(run_migrations, url, "0010_video_finals", downgrade=True)
    assert await _app_objects(admin) == before_objects
    assert await _schema_of(admin) == before


async def test_0011_keeps_the_record_of_what_was_published(scratch_database: TestDatabase) -> None:
    """The downgrade drops the tables only while nothing was ever approved."""
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0011_publications")
    admin = await asyncpg.connect(admin_url)
    try:
        unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'STOCK_VIDEO'")
        person = await admin.fetchval(
            "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
            "created_at, updated_at) VALUES (gen_random_uuid(), 'a@example.test', 'A', 'ACTIVE', 'i', 's', "
            "now(), now()) RETURNING id"
        )
        clip = await insert_asset(admin, unit, person, rights="CONFIRMED")
        await insert_publication(admin, unit, person, clip.version_id, with_file=False, status="APPROVED")
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0010_video_finals", downgrade=True)
        assert await admin.fetchval("SELECT count(*) FROM app.publications") == 1
    finally:
        await admin.close()


TABLES_0012_EXTENDS = {"publications", "video_captions", "media_jobs"}


async def test_0012_adds_posts_and_rolls_back(scratch_database: TestDatabase) -> None:
    """A calendar of posts and the files of a publication; the publications of before get their file row."""
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0011_publications")
    before = await _schema_of(admin_url)
    before_objects = await _app_objects(admin_url)
    before_guard = await _function_source(admin_url, "guard_publication")
    untouched = set(before["tables"]) - TABLES_0012_EXTENDS
    before_untouched = await _schema_of(admin_url, untouched)
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        clip = await insert_asset(admin, unit, person, rights="CONFIRMED")
        publication = await insert_publication(
            admin, unit, person, clip.version_id, with_file=False, status="PUBLISHED"
        )

        await asyncio.to_thread(run_migrations, url, "0012_marketing_posts")
        assert await _schema_of(admin_url, untouched) == before_untouched
        assert await _app_objects(admin_url) - before_objects == {
            "social_posts",
            "social_post_assets",
            "photo_copies",
            "publication_files",
            "guard_social_post",
            "guard_social_post_asset",
            "guard_photo_copy",
            "guard_publication_file",
            "post_is_frozen",
        }
        [row] = await admin.fetch("SELECT * FROM app.publication_files")
        assert (row["publication_id"], row["position"], row["asset_version_id"]) == (
            publication,
            1,
            clip.version_id,
        )
        assert row["photo_copy_id"] is None

        await asyncio.to_thread(run_migrations, url, "0011_publications", downgrade=True)
        assert await _app_objects(admin_url) == before_objects
        assert await _schema_of(admin_url) == before
        assert await _function_source(admin_url, "guard_publication") == before_guard

        await asyncio.to_thread(run_migrations, url, "0012_marketing_posts")
        await insert_post(admin, unit, person)
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0011_publications", downgrade=True)
    finally:
        await admin.close()


TABLES_0013_EXTENDS = {"social_posts", "publications"}


async def test_0013_adds_campaigns_and_rolls_back(scratch_database: TestDatabase) -> None:
    """Three new tables, a label on a post and what the scheduler may read; everything else stays."""
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0012_marketing_posts")
    before = await _schema_of(admin_url)
    before_objects = await _app_objects(admin_url)
    before_guard = await _function_source(admin_url, "guard_social_post")
    untouched = set(before["tables"]) - TABLES_0013_EXTENDS
    before_untouched = await _schema_of(admin_url, untouched)

    await asyncio.to_thread(run_migrations, url, "0013_marketing_campaigns")
    assert await _schema_of(admin_url, untouched) == before_untouched
    assert await _app_objects(admin_url) - before_objects == {
        "campaigns",
        "expenses",
        "post_metrics",
        "guard_campaign",
        "guard_expense",
        "guard_post_metrics",
    }

    await asyncio.to_thread(run_migrations, url, "0012_marketing_posts", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _function_source(admin_url, "guard_social_post") == before_guard
    assert await _schema_of(admin_url) == before


async def test_0013_keeps_what_campaigns_cost(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0013_marketing_campaigns")
    admin = await asyncpg.connect(admin_url)
    try:
        _, person = await _unit_and_person(admin)
        unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'KOPI_RETAIL'")
        await insert_campaign(admin, unit, person)
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0012_marketing_posts", downgrade=True)
    finally:
        await admin.close()


TABLES_0014_EXTENDS = {"social_posts", "campaigns"}


async def test_0014_adds_a_brand_voice_and_rolls_back(scratch_database: TestDatabase) -> None:
    """One table, who wrote a post, and the drafts of the agent worker; everything else stays."""
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0013_marketing_campaigns")
    admin = await asyncpg.connect(admin_url)
    try:
        _, person = await _unit_and_person(admin)
        unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'KOPI_RETAIL'")
        post = await insert_post(admin, unit, person)  # written before the agent could write any
    finally:
        await admin.close()
    before = await _schema_of(admin_url)
    before_objects = await _app_objects(admin_url)
    untouched = set(before["tables"]) - TABLES_0014_EXTENDS
    before_untouched = await _schema_of(admin_url, untouched)
    before_extended = await _schema_of(admin_url, TABLES_0014_EXTENDS)

    await asyncio.to_thread(run_migrations, url, "0014_marketing_ai")
    assert await _schema_of(admin_url, untouched) == before_untouched
    assert await _app_objects(admin_url) - before_objects == {"brand_voices", "guard_brand_voice"}
    extended = await _schema_of(admin_url, TABLES_0014_EXTENDS)
    assert _added(extended, before_extended, "columns") == {("social_posts", "created_by_run_id")}
    assert _added(extended, before_extended, "policies") == {
        ("social_posts", "social_posts_api_writes_for_people"),
        ("social_posts", "social_posts_agent_writes_its_drafts"),
    }
    assert await _authors_of_posts(admin_url) == [(post, None)]

    await asyncio.to_thread(run_migrations, url, "0013_marketing_campaigns", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


@pytest.mark.parametrize("kept", ["a brand voice", "a post an agent wrote"])
async def test_0014_keeps_what_was_written(scratch_database: TestDatabase, kept: str) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0014_marketing_ai")
    admin = await asyncpg.connect(admin_url)
    try:
        _, person = await _unit_and_person(admin)
        unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'KOPI_RETAIL'")
        if kept == "a brand voice":
            await insert_brand_voice(admin, unit, person)
        else:
            await _json_codecs(admin)
            await admin.execute(  # an empty database: ``sync-agents`` writes this row
                "INSERT INTO app.agent_definitions (key, name, description, version, model_alias, "
                "prompt_version, allowed_tools, max_turns, max_tool_calls, max_runtime_seconds) VALUES "
                "('orchestrator', 'O', 'O', 7, 'planner', 'orchestrator.v7', '{}', 1, 10, 300)"
            )
            await insert_post(admin, unit, person, created_by_run_id=await insert_run(admin, unit, person))
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0013_marketing_campaigns", downgrade=True)
    finally:
        await admin.close()


TABLES_0015_EXTENDS = {
    "expenses",
    "client_document_files",
    "insight_dismissals",  # also about the company as a whole
    # and what the scheduler reads to count the Owner's recommendations
    "kopi_orders",
    "kopi_stock_movements",
    "kopi_cash_movements",
    "client_refunds",
    "royalty_lines",
}


async def test_0015_widens_the_costs_and_rolls_back(scratch_database: TestDatabase) -> None:
    """The costs of Phase 8 stay as they were, paid on their day; everything else of the schema stays too."""
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0014_marketing_ai")
    before = await _schema_of(admin_url)
    before_objects = await _app_objects(admin_url)
    guards = ("guard_expense", "guard_client_document_upload_change")
    before_guards = [await _function_source(admin_url, name) for name in guards]
    untouched = set(before["tables"]) - TABLES_0015_EXTENDS
    before_untouched = await _schema_of(admin_url, untouched)
    admin = await asyncpg.connect(admin_url)
    try:
        _, person = await _unit_and_person(admin)
        unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'KOPI_RETAIL'")
        campaign = await insert_campaign(admin, unit, person)
        cost = uuid.uuid4()
        await admin.execute(  # as Phase 8 wrote it, above the limit that did not exist yet
            "INSERT INTO app.expenses (id, business_unit_id, campaign_id, kind, spent_on, amount, "
            "recorded_by, recorded_at, idempotency_key, request_fingerprint) "
            "VALUES ($1, $2, $3, 'IKLAN', '2026-12-05', "
            "3000000, $4, now(), 'biaya-0001', repeat('a', 64))",
            cost,
            unit,
            campaign,
            person,
        )
        kept = await admin.fetchrow("SELECT * FROM app.expenses")

        await asyncio.to_thread(run_migrations, url, "0015_finance")
        assert await _schema_of(admin_url, untouched) == before_untouched
        assert await _app_objects(admin_url) - before_objects == {
            "expense_events",
            "expense_files",
            "finance_period_locks",
            "guard_expense_event",
            "guard_expense_file",
            "guard_finance_period_lock",
            "finance_month_lock_key",
            "finance_month_is_locked",
            "finance_month_waits",
            "sees_every_unit",
        }
        row = dict(await admin.fetchrow("SELECT * FROM app.expenses"))
        assert row == dict(kept) | {
            "payee": None,
            "due_on": None,
            "paid_on": date(2026, 12, 5),
            "payment_method": None,  # nobody wrote it down
            "status": "BOOKED",
            "approval_required": False,
            "version": 1,
        }

        await asyncio.to_thread(run_migrations, url, "0014_marketing_ai", downgrade=True)
        assert await admin.fetchrow("SELECT * FROM app.expenses") == kept
    finally:
        await admin.close()
    assert await _app_objects(admin_url) == before_objects
    assert [await _function_source(admin_url, name) for name in guards] == before_guards
    assert await _schema_of(admin_url) == before


@pytest.mark.parametrize("kept", ["a cost of the company", "a locked month", "a proof"])
async def test_0015_keeps_what_was_recorded(scratch_database: TestDatabase, kept: str) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0015_finance")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        if kept == "a cost of the company":
            await insert_cost(admin, None, person)
        elif kept == "a locked month":
            await insert_lock(admin, person, date(2026, 11, 1))
        else:
            await insert_proof(admin, unit, person)
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0014_marketing_ai", downgrade=True)
    finally:
        await admin.close()


async def test_0016_adds_receipts_called_off_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0015_finance")
    before, before_objects = await _schema_of(admin_url), await _app_objects(admin_url)
    untouched = set(before["tables"]) - {"kopi_stock_movements"}
    before_untouched = await _schema_of(admin_url, untouched)

    await asyncio.to_thread(run_migrations, url, "0016_receipt_voids")
    assert await _schema_of(admin_url, untouched) == before_untouched
    assert await _app_objects(admin_url) - before_objects == {"kopi_receipt_voids"}

    await asyncio.to_thread(run_migrations, url, "0015_finance", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


async def test_0016_keeps_what_was_called_off(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0016_receipt_voids")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        receipt = uuid.uuid4()
        await admin.execute(
            "INSERT INTO app.kopi_purchase_receipts (id, business_unit_id, received_on, business_date, "
            "payment_source, total, recorded_by, recorded_at, idempotency_key, request_fingerprint) "
            "VALUES ($1, $2, '2026-12-05', '2026-12-05', 'TRANSFER', 40000, $3, now(), 'terima-0001', "
            "repeat('a', 64))",
            receipt,
            unit,
            person,
        )
        await admin.execute(
            "INSERT INTO app.kopi_receipt_voids (id, business_unit_id, receipt_id, business_date, reason, "
            "voided_by, voided_at, step_up_at, own_request) "
            "VALUES (gen_random_uuid(), $1, $2, '2026-12-05', 'Kelebihan nol', $3, now(), now(), false)",
            unit,
            receipt,
            person,
        )
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0015_finance", downgrade=True)
    finally:
        await admin.close()


async def test_0017_adds_the_documents_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0016_receipt_voids")
    before, before_objects = await _schema_of(admin_url), await _app_objects(admin_url)

    await asyncio.to_thread(run_migrations, url, "0017_knowledge")
    assert await _app_objects(admin_url) - before_objects == {
        "knowledge_documents",
        "knowledge_versions",
        "knowledge_sections",
        "guard_knowledge_document",
        "guard_knowledge_version",
        "guard_knowledge_section",
    }
    now = await _schema_of(admin_url, set(before["tables"]))
    changed = [("app.notifications", "notifications_kind_check")]  # one kind of notice more
    assert [c[:2] for c in now["constraints"] if c not in before["constraints"]] == changed
    assert {**now, "constraints": None} == {**before, "constraints": None}

    await asyncio.to_thread(run_migrations, url, "0016_receipt_voids", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


async def test_0017_keeps_what_was_written(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0017_knowledge")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        await insert_document(admin, unit, person)
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0016_receipt_voids", downgrade=True)
    finally:
        await admin.close()


PRIVACY = {
    "privacy_requests",
    "guard_privacy_request_change",
    "guard_erased_person",
    "client_run_ids",
    "only_empties_erased_note",
    "erase_client_traces",
    "retire_unused_proofs",
}


async def test_0018_adds_the_requests_of_people_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0017_knowledge")
    before, before_objects = await _schema_of(admin_url), await _app_objects(admin_url)

    await asyncio.to_thread(run_migrations, url, "0018_privacy")
    assert await _app_objects(admin_url) - before_objects == PRIVACY

    await asyncio.to_thread(run_migrations, url, "0017_knowledge", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


async def test_0018_keeps_what_was_answered(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0018_privacy")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        proof = await insert_proof(admin, unit, person, scan_status="CLEAN", scanned_at=DAY)
        await admin.execute(
            "UPDATE app.client_document_files SET scan_status = 'PURGED' WHERE id = $1", proof
        )
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0017_knowledge", downgrade=True)
    finally:
        await admin.close()


SYSTEM = {"system_records", "service_heartbeats", "system_queues", "most_refusals"}


async def test_0019_adds_the_health_of_the_system_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0018_privacy")
    before, before_objects = await _schema_of(admin_url), await _app_objects(admin_url)

    await asyncio.to_thread(run_migrations, url, "0019_system_health")
    assert await _app_objects(admin_url) - before_objects == SYSTEM

    await asyncio.to_thread(run_migrations, url, "0018_privacy", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


async def test_0019_keeps_what_people_were_told(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0019_system_health")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        await admin.execute(
            "INSERT INTO app.notifications (id, business_unit_id, recipient_user_id, kind, title, link_path, "
            "created_at) VALUES (gen_random_uuid(), $1, $2, 'SYSTEM_HEALTH', 'Gawat', '/system', now())",
            unit,
            person,
        )
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0018_privacy", downgrade=True)
    finally:
        await admin.close()


async def _photos_only_have_copies(admin_url: str) -> None:
    """The guards of before 0020 do again what they did."""
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        picture = (await insert_asset(admin, unit, person, kind="IMAGE", rights="CONFIRMED")).version_id
        clip = (await insert_asset(admin, unit, person, rights="CONFIRMED")).version_id
        copy = (
            "INSERT INTO app.photo_copies (id, business_unit_id, asset_version_id, status, created_at, "
            "updated_at) VALUES (gen_random_uuid(), $1, $2, 'QUEUED', now(), now())"
        )
        await admin.execute(copy, unit, picture)
        with pytest.raises(asyncpg.PostgresError, match="photo"):
            await admin.execute(copy, unit, clip)
        await insert_publication(admin, unit, person, clip)  # its one clean video, without a copy
        post = await insert_post(admin, unit, person)
        await insert_post_asset(admin, unit, post, picture)
        publication = await insert_publication(
            admin, unit, person, picture, social_post_id=post, platform_key="instagram", people_confirmed=True
        )
        with pytest.raises(asyncpg.PostgresError, match="photos with their copies"):
            await insert_publication_file(admin, unit, publication, picture)
    finally:
        await admin.execute("TRUNCATE app.assets, app.publications, app.photo_copies, app.users CASCADE")
        await admin.close()


async def test_0020_lets_videos_have_copies_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0019_system_health")
    before = await _schema_of(admin_url)
    guards = ("guard_photo_copy", "guard_publication_file")
    sources = [" ".join((await _function_source(admin_url, name)).split()) for name in guards]

    await asyncio.to_thread(run_migrations, url, "0020_video_copies")
    await asyncio.to_thread(run_migrations, url, "0019_system_health", downgrade=True)
    assert await _schema_of(admin_url) == before
    again = [" ".join((await _function_source(admin_url, name)).split()) for name in guards]
    assert len(again) == len(sources) == 2
    await _photos_only_have_copies(admin_url)

    await asyncio.to_thread(run_migrations, url, "0020_video_copies")
    admin = await asyncpg.connect(admin_url)
    try:
        unit, person = await _unit_and_person(admin)
        clip = await insert_asset(admin, unit, person, rights="CONFIRMED")
        await insert_copy(admin, unit, clip.version_id)
        with pytest.raises(DBAPIError, match="roll forward, or restore from backup"):
            await asyncio.to_thread(run_migrations, url, "0019_system_health", downgrade=True)
    finally:
        await admin.close()


async def test_0021_adds_limits_of_videos_and_rolls_back(scratch_database: TestDatabase) -> None:
    url, admin_url = scratch_database.migrator_url, scratch_database.admin_url
    await asyncio.to_thread(run_migrations, url, "0020_video_copies")
    before, before_objects = await _schema_of(admin_url), await _app_objects(admin_url)
    await asyncio.to_thread(run_migrations, url, "0021_video_limits")
    assert await _app_objects(admin_url) - before_objects == {
        "video_version_limits",
        "guard_video_version_limit",
    }
    await asyncio.to_thread(run_migrations, url, "0020_video_copies", downgrade=True)
    assert await _app_objects(admin_url) == before_objects
    assert await _schema_of(admin_url) == before


async def _authors_of_posts(admin_url: str) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    admin = await asyncpg.connect(admin_url)
    try:
        rows = await admin.fetch("SELECT id, created_by_run_id FROM app.social_posts")
        return [(row["id"], row["created_by_run_id"]) for row in rows]
    finally:
        await admin.close()


async def _json_codecs(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def _unit_and_person(admin: asyncpg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    unit = await admin.fetchval("SELECT id FROM app.business_units WHERE code = 'STOCK_VIDEO'")
    person = await admin.fetchval(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'a@example.test', 'A', 'ACTIVE', 'i', 's', "
        "now(), now()) RETURNING id"
    )
    return unit, person
