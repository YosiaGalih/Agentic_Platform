"""Alembic environment: runs migrations as the migrator role (schema owner).

The schema ``app`` and the database roles are provisioned beforehand by the platform
(see ``infra/postgres/roles.sh``); migrations only create objects inside the schema and grant the
runtime (API), media worker, agent worker and scheduler roles exactly the privileges each needs.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from alembic import context
from app.core.config import to_asyncpg_url
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config
_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _read_secret_file(name: str) -> str | None:
    secrets_dir = os.environ.get("KBT_SECRETS_DIR")
    if not secrets_dir:
        return None
    path = Path(secrets_dir) / name
    return path.read_text(encoding="utf-8").strip() if path.is_file() else None


def _migration_url() -> str:
    url = (
        config.attributes.get("migration_database_url")
        or os.environ.get("MIGRATION_DATABASE_URL")
        or _read_secret_file("migration_database_url")
    )
    if not url:
        raise RuntimeError("MIGRATION_DATABASE_URL (or secret file migration_database_url) is required")
    return to_asyncpg_url(url)


# Login roles the migrations grant privileges to (created beforehand by infra/postgres/roles.sh; the
# migrator has no CREATEROLE). Attribute name -> (environment variable, default role).
_ROLES = {
    "runtime_role": ("DB_RUNTIME_ROLE", "kbt_app"),
    "media_role": ("DB_MEDIA_ROLE", "kbt_media"),
    "agent_worker_role": ("DB_AGENT_WORKER_ROLE", "kbt_agent_worker"),
    "scheduler_role": ("DB_SCHEDULER_ROLE", "kbt_scheduler"),
}


def _resolve_roles() -> None:
    for attribute, (variable, default) in _ROLES.items():
        role = config.attributes.get(attribute) or os.environ.get(variable, default)
        if not _ROLE_RE.fullmatch(role):
            raise RuntimeError(f"{variable} must be a plain lower-case PostgreSQL identifier")
        config.attributes[attribute] = role
    if len({config.attributes[attribute] for attribute in _ROLES}) != len(_ROLES):
        raise RuntimeError(f"{', '.join(variable for variable, _ in _ROLES.values())} must be distinct roles")


def _do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=None,
        version_table_schema="app",
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    _resolve_roles()
    engine = create_async_engine(
        _migration_url(),
        poolclass=pool.NullPool,
        # Never queue behind long-running locks in production: fail fast and retry the deploy.
        connect_args={"server_settings": {"lock_timeout": "10000", "application_name": "kbt-migrate"}},
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_do_run_migrations)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Offline SQL generation is not supported; run migrations against a database.")

asyncio.run(_run_async_migrations())
