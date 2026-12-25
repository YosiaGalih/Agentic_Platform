"""The load test's own database (``kbt_loadtest`` in the ``kbt-loadtest-pg`` container): production roles, the
real migrations and row-level security, and the settings the API runs with. Nothing here can reach another
database: the name is fixed and the default address is the load test's own container (Makefile)."""

from __future__ import annotations

import asyncio
import base64
import os
import secrets
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from alembic import command
from alembic.config import Config
from app.core.config import to_asyncpg_url
from app.domains.agents import registry as agent_registry
from app.domains.identity import rbac_sync
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
ADMIN_URL = os.environ.get(
    "LOADTEST_DATABASE_ADMIN_URL", "postgresql://postgres:postgres@127.0.0.1:55442/postgres"
)
REDIS_URL = os.environ.get("LOADTEST_REDIS_URL", "redis://127.0.0.1:56389/0")
DATABASE = "kbt_loadtest"
APP_ORIGIN = "https://office.kbt.test"

_ROLES = {
    "migrator": "kbt_load_migrator",
    "app": "kbt_load_app",
    "media": "kbt_load_media",
    "agent_worker": "kbt_load_agent_worker",
    "scheduler": "kbt_load_scheduler",
}


@dataclass(frozen=True)
class LoadDatabase:
    admin_url: str  # superuser: the bulk copy
    migrator_url: str
    app_url: str  # what the API connects with


def _url(user: str, password: str, database: str = DATABASE) -> str:
    parts = urlsplit(ADMIN_URL)
    return f"postgresql://{user}:{password}@{parts.hostname}:{parts.port or 5432}/{database}"


def admin_url() -> str:
    parts = urlsplit(ADMIN_URL)
    return _url(parts.username or "postgres", parts.password or "")


async def _set_roles() -> dict[str, str]:
    """Create the roles, or give the existing ones new passwords, as ``infra/postgres/roles.sh`` does."""
    passwords = {role: secrets.token_urlsafe(18) for role in _ROLES}
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        for role, name in _ROLES.items():
            extra = "" if role == "migrator" else " NOBYPASSRLS NOCREATEDB NOCREATEROLE"
            exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", name)
            verb = "ALTER" if exists else "CREATE"
            await conn.execute(f"{verb} ROLE {name} LOGIN PASSWORD '{passwords[role]}'{extra}")
    finally:
        await conn.close()
    return passwords


async def _create_database() -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        await conn.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
        await conn.execute(f"CREATE DATABASE {DATABASE}")
        await conn.execute(f"REVOKE ALL ON DATABASE {DATABASE} FROM PUBLIC")
        await conn.execute(f"GRANT CONNECT ON DATABASE {DATABASE} TO {', '.join(_ROLES.values())}")
    finally:
        await conn.close()
    conn = await asyncpg.connect(admin_url())
    try:
        await conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        await conn.execute(f"CREATE SCHEMA app AUTHORIZATION {_ROLES['migrator']}")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    finally:
        await conn.close()


def _migrate(migrator_url: str) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["migration_database_url"] = migrator_url
    cfg.attributes["runtime_role"] = _ROLES["app"]
    for role in ("media", "agent_worker", "scheduler"):
        cfg.attributes[f"{role}_role"] = _ROLES[role]
    command.upgrade(cfg, "head")


async def _sync(migrator_url: str) -> None:
    engine = create_async_engine(to_asyncpg_url(migrator_url), poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await rbac_sync.sync(conn)
            await agent_registry.sync(conn)
    finally:
        await engine.dispose()


async def prepare(*, fresh: bool) -> LoadDatabase:
    """The database with the current schema: a new one, or (``fresh=False``) the one a run left behind."""
    passwords = await _set_roles()
    if fresh:
        await _create_database()
    found = LoadDatabase(
        admin_url=admin_url(),
        migrator_url=_url(_ROLES["migrator"], passwords["migrator"]),
        app_url=_url(_ROLES["app"], passwords["app"]),
    )
    await asyncio.to_thread(_migrate, found.migrator_url)
    await _sync(found.migrator_url)
    return found


def api_environment(database: LoadDatabase) -> dict[str, str]:
    """The API's settings. The identity provider and the storage are never contacted: the sessions are
    created directly and storage is only needed to sign URLs."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": tempfile.gettempdir(),
        "APP_ENV": "test",
        "APP_BASE_URL": APP_ORIGIN,
        "ALLOWED_HOSTS": "127.0.0.1",
        "DATABASE_URL": database.app_url,
        "DB_RUNTIME_ROLE": _ROLES["app"],
        "REDIS_URL": REDIS_URL,
        "OIDC_ISSUER": "https://idp.kbt.test",
        "OIDC_CLIENT_ID": "kbt-office-load",
        "OIDC_CLIENT_SECRET": secrets.token_urlsafe(24),
        "AUDIT_HMAC_KEYS": f"load2026:{base64.b64encode(b'l' * 32).decode()}",
        "STORAGE_ENDPOINT_URL": "http://127.0.0.1:1",
        "STORAGE_CREDENTIALS": f"load-api:{secrets.token_urlsafe(24)}",
    }
