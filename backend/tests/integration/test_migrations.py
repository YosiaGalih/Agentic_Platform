"""Migrations: reversible on a fresh database, and the ORM mappings match the migrated schema."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.core.config import to_asyncpg_url
from app.infrastructure.models import Base
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import (
    ADMIN_URL,
    APP_ROLE,
    MIGRATOR_ROLE,
    TestDatabase,
    _admin_credentials,
    _drop,
    _provision,
    _with_credentials,
    run_migrations,
)


def _password(url: str) -> str:
    return urlsplit(url).password or ""


@pytest.fixture
async def scratch_database(test_database: TestDatabase) -> AsyncIterator[TestDatabase]:
    """A second, empty database owned by the same roles (their passwords are kept unchanged)."""
    name = f"kbt_mig_{secrets.token_hex(5)}"
    migrator_pw, app_pw = _password(test_database.migrator_url), _password(test_database.app_url)
    await _provision(name, migrator_pw, app_pw)
    try:
        yield TestDatabase(
            name=name,
            admin_url=_with_credentials(ADMIN_URL, *_admin_credentials(), name),
            migrator_url=_with_credentials(ADMIN_URL, MIGRATOR_ROLE, migrator_pw, name),
            app_url=_with_credentials(ADMIN_URL, APP_ROLE, app_pw, name),
        )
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
