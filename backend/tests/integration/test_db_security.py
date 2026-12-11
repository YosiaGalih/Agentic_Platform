"""Database-level defences: least-privilege runtime role, append-only audit log, row-level security.

These run as the real roles (``kbt_test_app`` = runtime, ``kbt_test_migrator`` = schema owner), so
they prove the guarantees hold even if application code is bypassed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest
from app.core.config import to_asyncpg_url
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.infrastructure.db import Database, RlsContext
from sqlalchemy import text

from tests.conftest import Harness, TestDatabase


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(test_database.app_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def migrator_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(test_database.migrator_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def seeded(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, uuid.UUID]:
    """One user and one task per business unit (inserted as superuser, which bypasses RLS)."""
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) "
        "VALUES ($1, 'db@kbt.test', 'Db', 'ACTIVE', 'https://idp', 'db', now(), now())",
        user_id,
    )
    tasks = {"user": user_id}
    for code, unit_id in business_units.items():
        task_id = uuid.uuid4()
        await admin_db.execute(
            "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
            "VALUES ($1, $2, $3, 'GENERAL', 'DRAFT', 3, $4)",
            task_id,
            unit_id,
            f"Task {code}",
            user_id,
        )
        tasks[code] = task_id
    return tasks


# ---------------------------------------------------------------------- runtime role privileges
async def test_runtime_role_is_not_privileged(app_db: asyncpg.Connection) -> None:
    role = await app_db.fetchrow(
        "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user"
    )
    assert dict(role) == {
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
    }
    owned = await app_db.fetchval(
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'app' AND tableowner = current_user"
    )
    assert owned == 0  # table owners bypass RLS; the runtime role owns nothing


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE app.evil (id int)",
        "CREATE TABLE public.evil (id int)",
        "CREATE FUNCTION app.evil() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "ALTER TABLE app.tasks DISABLE ROW LEVEL SECURITY",
        "DROP POLICY tasks_business_unit_isolation ON app.tasks",
        "ALTER TABLE app.audit_logs DISABLE TRIGGER trg_audit_logs_append_only",
        "UPDATE app.audit_logs SET action = 'forged'",
        "DELETE FROM app.audit_logs",
        "TRUNCATE app.audit_logs",
        "UPDATE app.users SET email = 'attacker@evil.test'",
        "UPDATE app.users SET identity_issuer = 'https://evil.test'",
        "DELETE FROM app.users",
        "UPDATE app.user_roles SET role_code = 'owner'",
        "INSERT INTO app.roles (code, name, description) VALUES ('god', 'God', 'x')",
        "UPDATE app.role_permissions SET permission_code = 'users.manage'",
        "INSERT INTO app.business_units (id, code, name) VALUES (gen_random_uuid(), 'STOCK_VIDEO', 'x')",
        "UPDATE app.user_sessions SET token_hash = '\\x00'",
        "UPDATE app.user_sessions SET user_id = gen_random_uuid()",
        "DELETE FROM app.user_sessions",
        "UPDATE app.tasks SET business_unit_id = gen_random_uuid()",
        "UPDATE app.tasks SET requested_by = gen_random_uuid()",
        "DELETE FROM app.tasks",
        "SET ROLE kbt_test_migrator",
    ],
)
async def test_runtime_role_cannot(app_db: asyncpg.Connection, statement: str) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute(statement)


async def test_schema_owner_cannot_rewrite_audit_history(
    harness: Harness, migrator_db: asyncpg.Connection
) -> None:
    # The owner holds the table privileges; the trigger still refuses. Only a superuser can disable
    # it - which is what hash-chain verification (test_audit_chain) detects.
    await harness.services.audit.record_independent(
        AuditEvent(
            action="test.db_security",
            resource_type="test",
            resource_id=None,
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.SYSTEM,
        )
    )
    for statement in (
        "UPDATE app.audit_logs SET action = 'forged'",
        "DELETE FROM app.audit_logs",
        "TRUNCATE app.audit_logs",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="append-only"):
            await migrator_db.execute(statement)


# ---------------------------------------------------------------------- integrity constraints
_GRANT = (
    "INSERT INTO app.user_roles (id, user_id, role_code, scope_type, business_unit_id, granted_at) "
    "VALUES ($1, $2, $3, $4, $5, now())"
)
_TASK = (
    "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by, "
    "parent_task_id) VALUES ($1, $2, 'child', 'GENERAL', 'DRAFT', 3, $3, $4)"
)


@pytest.mark.parametrize(
    ("scope_type", "unit"),
    [("GLOBAL", "KOPI_RETAIL"), ("BUSINESS_UNIT", None)],
    ids=["global-with-unit", "unit-without-unit"],
)
async def test_grant_scope_must_match_its_business_unit(
    admin_db: asyncpg.Connection,
    seeded: dict[str, uuid.UUID],
    business_units: dict[str, uuid.UUID],
    scope_type: str,
    unit: str | None,
) -> None:
    # NULL never means "all units": a GLOBAL grant is explicit, a unit grant names its unit.
    with pytest.raises(asyncpg.CheckViolationError, match="ck_user_roles_scope"):
        await admin_db.execute(
            _GRANT,
            uuid.uuid4(),
            seeded["user"],
            "viewer_auditor",
            scope_type,
            business_units[unit] if unit else None,
        )


async def test_duplicate_global_grant_is_rejected(
    admin_db: asyncpg.Connection, seeded: dict[str, uuid.UUID]
) -> None:
    await admin_db.execute(_GRANT, uuid.uuid4(), seeded["user"], "viewer_auditor", "GLOBAL", None)
    with pytest.raises(asyncpg.UniqueViolationError, match="uq_user_roles_grant"):  # NULLS NOT DISTINCT
        await admin_db.execute(_GRANT, uuid.uuid4(), seeded["user"], "viewer_auditor", "GLOBAL", None)


async def test_parent_task_must_live_in_the_same_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, uuid.UUID], business_units: dict[str, uuid.UUID]
) -> None:
    kopi_task = seeded["KOPI_RETAIL"]
    with pytest.raises(asyncpg.ForeignKeyViolationError, match="fk_tasks_parent_same_unit"):
        await admin_db.execute(_TASK, uuid.uuid4(), business_units["STOCK_VIDEO"], seeded["user"], kopi_task)
    # The same link inside the parent's own unit is accepted.
    await admin_db.execute(_TASK, uuid.uuid4(), business_units["KOPI_RETAIL"], seeded["user"], kopi_task)


# ---------------------------------------------------------------------- row-level security
def _ids(*units: uuid.UUID) -> str:
    """The PostgreSQL array literal the application writes into ``app.business_unit_ids``."""
    return "{" + ",".join(str(u) for u in units) + "}"


async def _visible(conn: asyncpg.Connection, setting: str | None) -> set[uuid.UUID]:
    async with conn.transaction():
        if setting is not None:
            await conn.execute("SELECT set_config('app.business_unit_ids', $1, true)", setting)
        return {row["id"] for row in await conn.fetch("SELECT id FROM app.tasks")}


async def test_rls_shows_only_the_units_in_context(
    app_db: asyncpg.Connection, seeded: dict[str, uuid.UUID], business_units: dict[str, uuid.UUID]
) -> None:
    stock, kopi = business_units["STOCK_VIDEO"], business_units["KOPI_RETAIL"]
    assert await _visible(app_db, _ids(stock)) == {seeded["STOCK_VIDEO"]}
    assert await _visible(app_db, _ids(stock, kopi)) == {seeded["STOCK_VIDEO"], seeded["KOPI_RETAIL"]}
    # Fail closed: no context, an empty context, or a unit that does not exist -> no rows.
    assert await _visible(app_db, None) == set()
    assert await _visible(app_db, "") == set()
    assert await _visible(app_db, "{}") == set()
    assert await _visible(app_db, "{NULL}") == set()
    assert await _visible(app_db, _ids(uuid.uuid4())) == set()


async def test_runtime_role_cannot_switch_row_security_off(
    app_db: asyncpg.Connection, seeded: dict[str, uuid.UUID]
) -> None:
    # row_security = off does not bypass RLS for a role without BYPASSRLS: the query fails instead.
    async with app_db.transaction():
        await app_db.execute("SET LOCAL row_security = off")
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await app_db.fetch("SELECT id FROM app.tasks")


async def test_rls_rejects_malformed_context(
    app_db: asyncpg.Connection, seeded: dict[str, uuid.UUID]
) -> None:
    for setting in ("not-a-uuid", "{not-a-uuid}", "*", "' OR 1=1 --"):
        with pytest.raises(asyncpg.InvalidTextRepresentationError):
            await _visible(app_db, setting)


async def test_rls_context_is_transaction_local(
    app_db: asyncpg.Connection, seeded: dict[str, uuid.UUID], business_units: dict[str, uuid.UUID]
) -> None:
    assert await _visible(app_db, _ids(business_units["STOCK_VIDEO"])) == {seeded["STOCK_VIDEO"]}
    # The next transaction on the same connection starts without the previous context.
    assert await _visible(app_db, None) == set()


async def test_rls_blocks_writes_outside_the_context(
    app_db: asyncpg.Connection, seeded: dict[str, uuid.UUID], business_units: dict[str, uuid.UUID]
) -> None:
    stock, kopi = business_units["STOCK_VIDEO"], business_units["KOPI_RETAIL"]
    async with app_db.transaction():
        await app_db.execute("SELECT set_config('app.business_unit_ids', $1, true)", _ids(stock))
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await app_db.execute(
                "INSERT INTO app.tasks "
                "(id, business_unit_id, title, task_type, status, priority, requested_by) "
                "VALUES (gen_random_uuid(), $1, 'Smuggled', 'GENERAL', 'DRAFT', 3, $2)",
                kopi,
                seeded["user"],
            )
    async with app_db.transaction():
        await app_db.execute("SELECT set_config('app.business_unit_ids', $1, true)", _ids(stock))
        updated = await app_db.execute(
            "UPDATE app.tasks SET status = 'CANCELLED' WHERE id = $1", seeded["KOPI_RETAIL"]
        )
        assert updated == "UPDATE 0"


async def test_pooled_connections_do_not_leak_context(
    test_database: TestDatabase, seeded: dict[str, uuid.UUID], business_units: dict[str, uuid.UUID]
) -> None:
    """One pooled connection, used for a unit-scoped session and then for an unscoped one."""
    database = Database(to_asyncpg_url(test_database.app_url), pool_size=1, max_overflow=0)
    try:
        scoped = RlsContext(user_id=None, business_unit_ids=frozenset({business_units["KOPI_RETAIL"]}))
        async with database.session(scoped) as session:
            ids = set((await session.execute(text("SELECT id FROM app.tasks"))).scalars())
            await session.commit()
        assert ids == {seeded["KOPI_RETAIL"]}
        async with database.session() as session:
            leaked = (await session.execute(text("SELECT count(*) FROM app.tasks"))).scalar_one()
            setting = (
                await session.execute(text("SELECT current_setting('app.business_unit_ids', true)"))
            ).scalar_one()
        assert leaked == 0
        assert setting == "{}"  # an unscoped session is explicitly reset to "no units"
    finally:
        await database.dispose()
