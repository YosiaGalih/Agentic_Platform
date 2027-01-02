"""Test harness: a throw-away PostgreSQL database (real roles, migrations, RLS), real Redis,
an in-process OpenID Provider and helpers to log users in through the real login flow.

Requires the test services (``make test-services``):
  TEST_DATABASE_ADMIN_URL  default postgresql://postgres:postgres@127.0.0.1:55432/postgres
  TEST_REDIS_URL           default redis://127.0.0.1:56379/15
  TEST_S3_URL              default http://127.0.0.1:57070 (VersityGW; admin API TEST_S3_ADMIN_URL :57071)
  TEST_CLAMD_ADDR          default 127.0.0.1:53310
  TEST_MEDIA_SPOOL_DIR     default ${TMPDIR:-/tmp}/kbt-test-spool (shared with the media sandbox container)
  TEST_SANDBOX_CONTAINER   default kbt-test-sandbox
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config
from app.container import Services
from app.core.clock import OffsetClock
from app.core.config import Settings, to_asyncpg_url
from app.domains.agents import registry as agent_registry
from app.domains.clients.numbering import JAKARTA
from app.domains.identity import rbac_sync
from app.domains.kopi.business_day import DEFAULT_CUTOFF_HOUR, business_date
from app.main import create_app
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import tests.support.drawing  # noqa: F401 - first of all: it decides which drawing library every test gets
from tests.support import storage as test_s3
from tests.support.fake_oidc import FakeIdentityProvider, IdpUser

BACKEND_DIR = Path(__file__).resolve().parents[1]
ADMIN_URL = os.environ.get(
    "TEST_DATABASE_ADMIN_URL", "postgresql://postgres:postgres@127.0.0.1:55432/postgres"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:56379/15")
MIGRATOR_ROLE = "kbt_test_migrator"
APP_ROLE = "kbt_test_app"
MEDIA_ROLE = "kbt_test_media"
AGENT_WORKER_ROLE = "kbt_test_agent_worker"
SCHEDULER_ROLE = "kbt_test_scheduler"
APP_ORIGIN = "https://office.kbt.test"
ISSUER = "https://idp.kbt.test"
CLIENT_ID = "kbt-office-test"
CLIENT_SECRET = "test-client-secret-0123456789"
AUDIT_KEY = base64.b64encode(b"k" * 32).decode()
# Verification-only key for the rotation test: entries it signs stay in the shared append-only log,
# so every harness must be able to verify them (as after a real rotation).
NEXT_AUDIT_KEY = base64.b64encode(b"n" * 32).decode()


def _with_credentials(url: str, user: str, password: str, database: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    netloc = f"{user}:{password}@{host}:{parts.port or 5432}"
    return urlunsplit((parts.scheme, netloc, f"/{database}", "", ""))


@dataclass(frozen=True)
class TestDatabase:
    __test__ = False  # a fixture value, not a test class

    name: str
    admin_url: str  # superuser on the test database (setup, tamper simulation)
    migrator_url: str
    app_url: str  # the API's runtime role
    media_url: str  # the media worker's role
    agent_worker_url: str  # the agent worker's role
    scheduler_url: str  # the automations' scheduler


@dataclass(frozen=True)
class RolePasswords:
    migrator: str
    app: str
    media: str
    agent_worker: str
    scheduler: str

    @classmethod
    def generate(cls) -> RolePasswords:
        return cls(*(secrets.token_urlsafe(18) for _ in range(5)))

    def database(self, name: str) -> TestDatabase:
        return TestDatabase(
            name=name,
            admin_url=_with_credentials(ADMIN_URL, *_admin_credentials(), name),
            migrator_url=_with_credentials(ADMIN_URL, MIGRATOR_ROLE, self.migrator, name),
            app_url=_with_credentials(ADMIN_URL, APP_ROLE, self.app, name),
            media_url=_with_credentials(ADMIN_URL, MEDIA_ROLE, self.media, name),
            agent_worker_url=_with_credentials(ADMIN_URL, AGENT_WORKER_ROLE, self.agent_worker, name),
            scheduler_url=_with_credentials(ADMIN_URL, SCHEDULER_ROLE, self.scheduler, name),
        )


async def _provision(name: str, passwords: RolePasswords) -> None:
    restricted = " NOBYPASSRLS NOCREATEDB NOCREATEROLE"
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        for role, password, extra in (
            (MIGRATOR_ROLE, passwords.migrator, ""),
            (APP_ROLE, passwords.app, restricted),
            (MEDIA_ROLE, passwords.media, restricted),
            (AGENT_WORKER_ROLE, passwords.agent_worker, restricted),
            (SCHEDULER_ROLE, passwords.scheduler, restricted),
        ):
            exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            verb = "ALTER" if exists else "CREATE"
            await conn.execute(f"{verb} ROLE {role} LOGIN PASSWORD '{password}'{extra}")
        await conn.execute(f'CREATE DATABASE "{name}"')
        await conn.execute(f'REVOKE ALL ON DATABASE "{name}" FROM PUBLIC')
        roles = ", ".join((MIGRATOR_ROLE, APP_ROLE, MEDIA_ROLE, AGENT_WORKER_ROLE, SCHEDULER_ROLE))
        await conn.execute(f'GRANT CONNECT ON DATABASE "{name}" TO {roles}')
    finally:
        await conn.close()
    db = await asyncpg.connect(_with_credentials(ADMIN_URL, *_admin_credentials(), name))
    try:
        await db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        await db.execute(f"CREATE SCHEMA app AUTHORIZATION {MIGRATOR_ROLE}")
        await db.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    finally:
        await db.close()


def _admin_credentials() -> tuple[str, str]:
    parts = urlsplit(ADMIN_URL)
    return parts.username or "postgres", parts.password or ""


async def _drop(name: str) -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


def run_migrations(migrator_url: str, target: str = "head", *, downgrade: bool = False) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["migration_database_url"] = migrator_url
    cfg.attributes["runtime_role"] = APP_ROLE
    cfg.attributes["media_role"] = MEDIA_ROLE
    cfg.attributes["agent_worker_role"] = AGENT_WORKER_ROLE
    cfg.attributes["scheduler_role"] = SCHEDULER_ROLE
    if downgrade:
        command.downgrade(cfg, target)
    else:
        command.upgrade(cfg, target)


async def sync_rbac(migrator_url: str) -> None:
    engine = create_async_engine(to_asyncpg_url(migrator_url), poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await rbac_sync.sync(conn)
    finally:
        await engine.dispose()


async def sync_agents(migrator_url: str) -> None:
    engine = create_async_engine(to_asyncpg_url(migrator_url), poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await agent_registry.sync(conn)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
async def test_database() -> AsyncIterator[TestDatabase]:
    name = f"kbt_test_{secrets.token_hex(6)}"
    passwords = RolePasswords.generate()
    await _provision(name, passwords)
    database = passwords.database(name)
    try:
        await asyncio.to_thread(run_migrations, database.migrator_url)
        await sync_rbac(database.migrator_url)
        await sync_agents(database.migrator_url)
        yield database
    finally:
        await _drop(name)


@pytest.fixture
async def admin_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(test_database.admin_url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def _room_on_the_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the machine of the tests has left is no matter of theirs."""
    monkeypatch.setattr("app.domains.system.facts.free_disk", lambda: 50 * 10**9)


@pytest.fixture(autouse=True)
async def _clean_state(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Each integration test starts with no users/sessions/tasks/agent runs, agents enabled and not
    paused, and an empty Redis database.

    The audit log is append-only by design (TRUNCATE is blocked), so audit assertions filter by
    identifiers created in the test.
    """
    if "test_database" not in request.fixturenames:
        yield
        return
    database: TestDatabase = request.getfixturevalue("test_database")
    conn = await asyncpg.connect(database.admin_url)
    try:
        # CASCADE also empties every agent table that references tasks/users (runs, steps, approvals,
        # events, ledger, jobs, notifications).
        # media_jobs, the counters, the heartbeats, system_notices and system_records reference no user or
        # task: they are listed explicitly.
        await conn.execute(
            "TRUNCATE app.tasks, app.user_sessions, app.user_roles, app.users, app.worker_heartbeats, "
            "app.media_jobs, app.document_counters, app.kopi_order_counters, app.scheduler_heartbeats, "
            "app.service_heartbeats, app.system_notices, app.system_records CASCADE"
        )
        await conn.execute(
            "UPDATE app.agent_controls SET all_runs_paused = false, reason = NULL, updated_by = NULL"
        )
        await conn.execute("UPDATE app.agent_definitions SET is_enabled = true, updated_by = NULL")
    finally:
        await conn.close()
    redis = Redis.from_url(REDIS_URL)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()
    yield


@pytest.fixture
async def business_units(admin_db: asyncpg.Connection) -> dict[str, uuid.UUID]:
    rows = await admin_db.fetch("SELECT code, id FROM app.business_units")
    return {row["code"]: row["id"] for row in rows}


def cli_env(database: TestDatabase, **overrides: str) -> dict[str, str]:
    """Environment for ``python -m app.cli`` against the test database (runtime role)."""
    env = {
        "APP_ENV": "test",
        "APP_BASE_URL": APP_ORIGIN,
        "DATABASE_URL": database.app_url,
        "DB_RUNTIME_ROLE": APP_ROLE,
        "MIGRATION_DATABASE_URL": database.migrator_url,
        "REDIS_URL": REDIS_URL,
        "OIDC_ISSUER": ISSUER,
        "OIDC_CLIENT_ID": CLIENT_ID,
        "OIDC_CLIENT_SECRET": CLIENT_SECRET,
        "AUDIT_HMAC_KEYS": f"test2026:{AUDIT_KEY},next2027:{NEXT_AUDIT_KEY}",
    }
    env.update(overrides)
    return env


def make_settings(database: TestDatabase, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": APP_ORIGIN,
        "allowed_hosts": ["testserver"],
        "database_url": database.app_url,
        "db_runtime_role": APP_ROLE,
        "db_pool_size": 5,
        "redis_url": REDIS_URL,
        "oidc_issuer": ISSUER,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": CLIENT_SECRET,
        "audit_hmac_keys": f"test2026:{AUDIT_KEY},next2027:{NEXT_AUDIT_KEY}",
        "log_json": True,
        "log_level": "INFO",
        # The API only signs URLs (it never connects to storage), so API tests need no storage running.
        "storage_endpoint_url": test_s3.S3_URL,
        "storage_credentials": test_s3.API_CREDENTIALS,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(scope="session")
def test_storage() -> test_s3.TestStorage:
    """The test object storage with the api and media accounts, buckets and policies of production."""
    storage = test_s3.TestStorage.default()
    storage.provision()
    return storage


class _RateLimitClock:
    """Stands still at the start of the test and moves only when the test advances its clock. The limits count
    in fixed windows, so with real time a minute or an hour that ends during a test starts a new count."""

    def __init__(self, clock: OffsetClock) -> None:
        self._clock = clock
        self._started = clock.now() - clock.offset

    def now(self) -> datetime:
        return self._started + self._clock.offset


@dataclass
class Harness:
    settings: Settings
    services: Services
    idp: FakeIdentityProvider
    clock: OffsetClock
    app: Any
    database: TestDatabase
    _clients: list[httpx.AsyncClient]
    _closers: list[Callable[[], Awaitable[Any]]] = field(default_factory=list)

    def on_close(self, closer: Callable[[], Awaitable[Any]]) -> None:
        """Release a resource (e.g. a worker's own database engine) when the test ends."""
        self._closers.append(closer)

    def client(self, *, client_ip: str = "127.0.0.1", **headers: str) -> httpx.AsyncClient:
        """A browser-like client with its own cookie jar (same-origin requests by default), connecting from
        ``client_ip`` (what the API sees behind the edge)."""
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=(client_ip, 50_000)),
            base_url="https://testserver",
            headers={"Origin": APP_ORIGIN, "Sec-Fetch-Site": "same-origin"} | headers,
        )
        self._clients.append(client)
        return client


HarnessFactory = Callable[..., Awaitable[Harness]]


@pytest.fixture
def idp_directory() -> dict[str, IdpUser]:
    """Users known to the fake IdP, shared by every harness of a test."""
    return {}


@pytest.fixture
async def make_harness(
    test_database: TestDatabase, idp_directory: dict[str, IdpUser]
) -> AsyncIterator[HarnessFactory]:
    created: list[Harness] = []

    async def factory(*, http: httpx.AsyncClient | None = None, **overrides: Any) -> Harness:
        """``http``: how the API reaches the identity provider when that is not the fake one."""
        settings = make_settings(test_database, **overrides)
        clock = OffsetClock()
        idp = FakeIdentityProvider(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            redirect_uri=settings.oidc_redirect_uri,
            clock=clock,
            users=idp_directory,
        )
        http = http or httpx.AsyncClient(transport=httpx.MockTransport(idp.handler))
        services = Services.build(settings, clock=clock, http=http)
        services.limiter._clock = _RateLimitClock(clock)
        harness = Harness(
            settings=settings,
            services=services,
            idp=idp,
            clock=clock,
            app=create_app(settings, services=services),
            database=test_database,
            _clients=[],
        )
        created.append(harness)
        return harness

    yield factory
    for harness in created:
        for client in harness._clients:
            await client.aclose()
        for closer in harness._closers:
            await closer()
        await harness.services.aclose()


@pytest.fixture
async def harness(make_harness: HarnessFactory) -> Harness:
    return await make_harness()


@pytest.fixture
def midday(harness: Harness) -> None:
    """It is noon of the running day of the shop for the application. That day, and with it the month, turns
    at four in the morning: what a test sells "today" and reads in "this month" agrees only after that hour.
    For single tests: rows a test writes itself carry the real time."""
    now = datetime.now(UTC)
    day = business_date(now, DEFAULT_CUTOFF_HOUR)
    harness.clock.offset = datetime.combine(day, time(12), JAKARTA) - now


# ---------------------------------------------------------------------- users & login
@dataclass(frozen=True)
class SeededUser:
    id: uuid.UUID
    email: str
    sub: str
    display_name: str


SeedUser = Callable[..., Awaitable[SeededUser]]


@pytest.fixture
def seed_user(
    admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID], idp_directory: dict[str, IdpUser]
) -> SeedUser:
    async def create(
        name: str,
        *roles: tuple[str, str | None],
        status: str = "ACTIVE",
        bound: bool = True,
        issuer: str = ISSUER,
        email: str | None = None,
        idp_email_verified: bool = True,
        register_at_idp: bool = True,
    ) -> SeededUser:
        email = email or f"{name}@kbt.test"
        sub = f"sub-{name}-{secrets.token_hex(4)}"
        user_id = uuid.uuid4()
        await admin_db.execute(
            """
            INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject,
                                   created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, now(), now())
            """,
            user_id,
            email,
            name.title(),
            status,
            issuer,
            sub if bound else None,
        )
        for role, unit in roles:
            await admin_db.execute(
                """
                INSERT INTO app.user_roles (id, user_id, role_code, scope_type, business_unit_id, granted_at)
                VALUES ($1, $2, $3, $4, $5, now())
                """,
                uuid.uuid4(),
                user_id,
                role,
                "BUSINESS_UNIT" if unit else "GLOBAL",
                business_units[unit] if unit else None,
            )
        if register_at_idp:
            idp_directory[sub] = IdpUser(
                sub=sub, email=email, email_verified=idp_email_verified, name=name.title()
            )
        return SeededUser(id=user_id, email=email, sub=sub, display_name=name.title())

    return create


async def start_login(client: httpx.AsyncClient, *, return_to: str = "/", step_up: bool = False) -> str:
    params = {"return_to": return_to}
    if step_up:
        params["step_up"] = "1"
    response = await client.get("/api/v1/auth/login", params=params)
    assert response.status_code == 302, response.text
    return response.headers["location"]


async def finish_login(client: httpx.AsyncClient, callback_path: str) -> httpx.Response:
    return await client.get(callback_path)


async def login(
    harness: Harness,
    client: httpx.AsyncClient,
    user: SeededUser,
    *,
    mfa: bool = True,
    step_up: bool = False,
    auth_age_seconds: int = 0,
) -> dict[str, Any]:
    """Log in through the real flow and arm the client with the CSRF token; returns ``/me``."""
    location = await start_login(client, step_up=step_up)
    callback = harness.idp.authorize(location, user.sub, mfa=mfa, auth_age_seconds=auth_age_seconds)
    response = await finish_login(client, callback)
    assert response.status_code == 303, response.text
    assert "/login?error" not in response.headers["location"], response.headers["location"]
    me = await client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    client.headers["X-CSRF-Token"] = me.json()["csrf_token"]
    return dict(me.json())
