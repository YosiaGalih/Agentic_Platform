"""Database-level defences of the Phase 3 stock tables (docs/phase-3/DESIGN.md section 8), proven as the
real roles: ``kbt_test_app`` (API), ``kbt_test_agent_worker`` and ``kbt_test_media``.

* Every stock table has row-level security by business unit, and composite foreign keys keep a row's
  references inside its unit.
* The API role cannot rewrite history (metadata versions, submission transitions, royalty mappings, posted
  royalty lines) and inserts only the rows a person's command starts with.
* The agent worker reads a narrow catalogue and inserts only drafts of its run; the media worker sees nothing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "a" * 64
STOCK_TABLES = (
    "stock_platforms",
    "stock_ideas",
    "stock_items",
    "stock_metadata_versions",
    "stock_submissions",
    "stock_submission_transitions",
    "royalty_mappings",
    "royalty_imports",
    "royalty_lines",
)
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError


async def _connect(url: str) -> asyncpg.Connection:
    conn = await asyncpg.connect(url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    return conn


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.app_url)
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


@pytest.fixture
async def media_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.media_url)
    try:
        yield conn
    finally:
        await conn.close()


async def _in_unit(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    """Row-level security context of the current transaction (as ``RlsContext`` sets it)."""
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, true)", "{" + ",".join(str(u) for u in units) + "}"
    )


def _insert(table: str, row: dict[str, Any]) -> tuple[str, ...]:
    columns = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    return (f"INSERT INTO app.{table} ({columns}) VALUES ({params})", *row.values())


def _idea(unit: uuid.UUID, *, user: uuid.UUID | None, run: uuid.UUID | None, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "title": "Kopi tumpah slow motion",
        "concept": "Close-up kopi tumpah di meja kayu",
        "keywords_seed": ["kopi"],
        "target_platforms": ["adobe_stock"],
        "priority": "MEDIUM",
        "status": "PROPOSED" if run else "ACCEPTED",
        "source": "AGENT" if run else "HUMAN",
        "created_by": user,
        "created_by_run_id": run,
        **fields,
    }


def _metadata(
    unit: uuid.UUID, item: uuid.UUID, number: int, *, user: uuid.UUID | None, run: uuid.UUID | None
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "item_id": item,
        "version_number": number,
        "title": "Kopi tumpah di meja kayu",
        "description": "Kopi hitam tumpah perlahan di meja kayu",
        "keywords": ["kopi", "meja", "kayu"],
        "categories": {},
        "content_hash": HASH,
        "created_by": user,
        "created_by_run_id": run,
        "created_at": "now",
    }


async def _user(admin_db: asyncpg.Connection, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp', $4, now(), now())",
        user_id,
        f"{name}-{user_id}@kbt.test",
        name.title(),
        f"sub-{name}-{user_id}",
    )
    return user_id


async def _clean_video(
    admin_db: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    asset, intent, version = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'VIDEO', 'Clip', 'PROCESSING', 'AI_GENERATED', $3, now(), now())",
        asset,
        unit,
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.upload_intents (id, business_unit_id, kind, status, filename, extension, mime_type, "
        "size_bytes, sha256, title, source, idempotency_key, request_fingerprint, asset_id, created_by, "
        "created_at, expires_at, completed_at) VALUES ($1, $2, 'VIDEO', 'COMPLETED', 'clip.mp4', 'mp4', "
        "'video/mp4', 1000, $3, 'Clip', 'AI_GENERATED', $4, $3, $5, $6, now(), "
        "now() + interval '1 day', now())",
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
        "duration_seconds, display_width, display_height, has_audio, created_at, updated_at, processed_at) "
        "VALUES ($1, $2, $3, 1, 'UPLOAD', $4, $5, 1000, 'video/mp4', 'mp4', 'CLEAN', '{}'::jsonb, $6, 10, "
        "1920, 1080, false, now(), now(), now())",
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
    return asset, version


@pytest.fixture
async def stock(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    """Per unit, one row in every stock table (inserted as superuser, which bypasses RLS), and an agent
    run to draft with."""
    user = await _user(admin_db, "stock")
    rows: dict[str, Any] = {"user": user, "units": {}}
    for code, unit in business_units.items():
        asset, version = await _clean_video(admin_db, unit, user)
        task, run = uuid.uuid4(), uuid.uuid4()
        await admin_db.execute(
            "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
            "VALUES ($1, $2, $3, 'GENERAL', 'ASSIGNED', 3, $4)",
            task,
            unit,
            f"Task {code}",
            user,
        )
        await admin_db.execute(
            "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, "
            "status, "
            "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
            "prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, 'orchestrator', 3, "
            "'PLAN_AND_EXECUTE', 'RUNNING', $4, false, $5, $6, 'planner', 'orchestrator.v3', $6, "
            "'{}'::jsonb, "
            "now(), now())",
            run,
            unit,
            task,
            user,
            f"key-{run}",
            HASH,
        )
        idea = _idea(unit, user=user, run=None, task_id=task, created_at="now", updated_at="now")
        item, mapping, imported, line, submission = (uuid.uuid4() for _ in range(5))
        metadata = _metadata(unit, item, 1, user=user, run=None)
        statements = [
            _insert(
                "stock_platforms",
                {
                    "business_unit_id": unit,
                    "platform_key": "adobe_stock",
                    "is_enabled": True,
                    "updated_by": user,
                    "updated_at": "now",
                },
            ),
            _insert("stock_ideas", idea),
            _insert(
                "stock_items",
                {
                    "id": item,
                    "business_unit_id": unit,
                    "asset_id": asset,
                    "asset_version_id": version,
                    "origin": "UPLOAD",
                    "idea_id": idea["id"],
                    "task_id": task,
                    "ai_generated": True,
                    "ai_generated_derived": True,
                    "status": "ACTIVE",
                    "created_by": user,
                    "created_at": "now",
                    "updated_at": "now",
                },
            ),
            _insert("stock_metadata_versions", metadata),
            _insert(
                "stock_submissions",
                {
                    "id": submission,
                    "business_unit_id": unit,
                    "item_id": item,
                    "platform_key": "adobe_stock",
                    "metadata_version_id": metadata["id"],
                    "rule_set_version": "adobe_stock.video.2026-12-19",
                    "checklist": {"items": [], "passed": True},
                    "attestations": {},
                    "package_filename": "kbt_abcdefghijkl.mp4",
                    "file_sha256": HASH,
                    "payload_hash": HASH,
                    "status": "READY_FOR_APPROVAL",
                    "requested_by": user,
                    "requested_at": "now",
                    "idempotency_key": f"key-{submission}",
                    "request_fingerprint": HASH,
                    "created_at": "now",
                    "updated_at": "now",
                },
            ),
            _insert(
                "stock_submission_transitions",
                {
                    "id": uuid.uuid4(),
                    "business_unit_id": unit,
                    "submission_id": submission,
                    "to_status": "READY_FOR_APPROVAL",
                    "actor_id": user,
                    "created_at": "now",
                },
            ),
            _insert(
                "royalty_mappings",
                {
                    "id": mapping,
                    "business_unit_id": unit,
                    "platform_key": "adobe_stock",
                    "name": "Adobe bulanan",
                    "version_number": 1,
                    "columns": {"PERIOD_DATE": "Date", "EXTERNAL_ASSET_ID": "ID", "NET_AMOUNT": "Earnings"},
                    "fixed_currency": "USD",
                    "date_format": "YYYY-MM-DD",
                    "decimal_separator": ".",
                    "delimiter": ",",
                    "created_by": user,
                    "created_at": "now",
                },
            ),
            _insert(
                "royalty_imports",
                {
                    "id": imported,
                    "business_unit_id": unit,
                    "platform_key": "adobe_stock",
                    "kind": "CSV",
                    "mapping_id": mapping,
                    "file_sha256": HASH,
                    "file_bytes": b"Date,ID,Earnings\r\n2026-11-01,123,1.50\r\n",
                    "original_filename": "report.csv",
                    "status": "PREVIEW",
                    "line_counts": {"OK": 1},
                    "created_by": user,
                    "idempotency_key": f"key-{imported}",
                    "request_fingerprint": HASH,
                    "created_at": "now",
                    "updated_at": "now",
                },
            ),
            _insert(
                "royalty_lines",
                {
                    "id": line,
                    "business_unit_id": unit,
                    "import_id": imported,
                    "row_number": 1,
                    "period_date": date(2026, 11, 1),
                    "external_asset_id": "123",
                    "net_amount": Decimal("1.50"),
                    "currency": "USD",
                    "parse_status": "OK",
                    "line_hash": HASH,
                },
            ),
        ]
        for statement, *args in statements:
            await admin_db.execute(statement, *[_value(a) for a in args])
        rows["units"][code] = {
            "unit": unit,
            "asset": asset,
            "version": version,
            "task": task,
            "run": run,
            "idea": idea["id"],
            "item": item,
            "metadata": metadata["id"],
            "submission": submission,
            "mapping": mapping,
            "import": imported,
            "line": line,
        }
    return rows


def _value(value: Any) -> Any:
    """``"now"`` stands for the current time."""
    return datetime.now(UTC) if value == "now" else value


async def _execute(conn: asyncpg.Connection, statement: tuple[str, ...]) -> None:
    sql, *args = statement
    await conn.execute(sql, *[_value(a) for a in args])


# --- row-level security and unit-bound references


async def test_every_stock_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relname = ANY($1::text[])",
        list(STOCK_TABLES),
    )
    assert {row["relname"]: row["relrowsecurity"] for row in rows} == dict.fromkeys(STOCK_TABLES, True)


async def test_stock_rows_of_other_units_are_invisible(
    app_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    mine, other = stock["units"]["STOCK_VIDEO"], stock["units"]["CLIENT_SERVICES"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        for table in STOCK_TABLES:
            units = {r[0] for r in await app_db.fetch(f"SELECT DISTINCT business_unit_id FROM app.{table}")}
            assert units == {mine["unit"]}, table
    async with app_db.transaction():
        await _in_unit(app_db, other["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.stock_items WHERE id = $1", mine["item"]) == 0
        assert (
            await app_db.fetchval("SELECT count(*) FROM app.royalty_lines WHERE id = $1", mine["line"]) == 0
        )
    async with app_db.transaction():  # no unit context at all: nothing
        for table in STOCK_TABLES:
            assert await app_db.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table


async def test_api_cannot_write_into_another_unit(app_db: asyncpg.Connection, stock: dict[str, Any]) -> None:
    mine, other = stock["units"]["STOCK_VIDEO"], stock["units"]["CLIENT_SERVICES"]
    idea = _idea(other["unit"], user=stock["user"], run=None, created_at="now", updated_at="now")
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await _execute(app_db, _insert("stock_ideas", idea))


@pytest.mark.parametrize(
    ("column", "key"),
    [("asset_version_id", "version"), ("asset_id", "asset"), ("idea_id", "idea"), ("task_id", "task")],
)
async def test_an_item_cannot_reference_another_unit(
    admin_db: asyncpg.Connection, stock: dict[str, Any], column: str, key: str
) -> None:
    mine, other = stock["units"]["STOCK_VIDEO"], stock["units"]["CLIENT_SERVICES"]
    asset, version = await _clean_video(admin_db, mine["unit"], stock["user"])
    row = {
        "id": uuid.uuid4(),
        "business_unit_id": mine["unit"],
        "asset_id": asset,
        "asset_version_id": version,
        "origin": "UPLOAD",
        "status": "ACTIVE",
        "created_by": stock["user"],
        "created_at": "now",
        "updated_at": "now",
        column: other[key],
    }
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):
        await _execute(admin_db, _insert("stock_items", row))


async def test_a_submission_pins_metadata_of_its_own_item(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    asset, version = await _clean_video(admin_db, unit["unit"], stock["user"])
    other_item = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.stock_items (id, business_unit_id, asset_id, asset_version_id, origin, status, "
        "created_by, created_at, updated_at) VALUES ($1, $2, $3, $4, 'UPLOAD', 'ACTIVE', $5, now(), now())",
        other_item,
        unit["unit"],
        asset,
        version,
        stock["user"],
    )
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):
        await admin_db.execute(
            "UPDATE app.stock_submissions SET item_id = $2 WHERE id = $1", unit["submission"], other_item
        )
    with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):  # current metadata of another item
        await admin_db.execute(
            "UPDATE app.stock_items SET current_metadata_version_id = $2 WHERE id = $1",
            other_item,
            unit["metadata"],
        )


# --- integrity constraints


async def test_one_open_submission_per_item_and_marketplace(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    row = await admin_db.fetchrow("SELECT * FROM app.stock_submissions WHERE id = $1", unit["submission"])
    second = dict(row) | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}"}
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await _execute(admin_db, _insert("stock_submissions", second))
    await admin_db.execute(
        "UPDATE app.stock_submissions SET status = 'DECLINED', decline_reason = 'Judul kurang jelas' "
        "WHERE id = $1",
        unit["submission"],
    )
    await _execute(admin_db, _insert("stock_submissions", second))  # closed: a new one may start


async def test_an_external_asset_id_belongs_to_one_submission(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    row = await admin_db.fetchrow("SELECT * FROM app.stock_submissions WHERE id = $1", unit["submission"])
    accepted = {
        "status": "ACCEPTED",
        "approved_by": stock["user"],
        "approved_at": "now",
        "step_up_at": "now",
        "submitted_at": "now",
        "external_asset_id": "123456",
    }
    first = dict(row) | accepted | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}"}
    await admin_db.execute(
        "UPDATE app.stock_submissions SET status = 'WITHDRAWN' WHERE id = $1", unit["submission"]
    )
    await _execute(admin_db, _insert("stock_submissions", first))
    second = dict(first) | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}", "status": "REMOVED"}
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await _execute(admin_db, _insert("stock_submissions", second))


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "APPROVED_TO_SUBMIT"},  # approved without an approver
        {"status": "REJECTED"},  # rejected without a code
        {
            "status": "ACCEPTED",
            "approved_by": "user",
            "approved_at": "now",
            "step_up_at": "now",
        },  # no external id
        {"package_filename": "../clip.mp4"},
        {"rule_set_version": "adobe"},
        {"platform_key": "pond5"},
    ],
)
async def test_submission_rows_keep_their_invariants(
    admin_db: asyncpg.Connection, stock: dict[str, Any], fields: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    row = await admin_db.fetchrow("SELECT * FROM app.stock_submissions WHERE id = $1", unit["submission"])
    await admin_db.execute(
        "UPDATE app.stock_submissions SET status = 'WITHDRAWN' WHERE id = $1", unit["submission"]
    )
    fields = {k: (stock["user"] if v == "user" else v) for k, v in fields.items()}
    bad = dict(row) | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}"} | fields
    with pytest.raises(CheckFailed):
        await _execute(admin_db, _insert("stock_submissions", bad))


async def test_attested_ai_facts_name_the_ai_tool(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    item = stock["units"]["STOCK_VIDEO"]["item"]
    # Not yet attested: an AI clip may wait for its facts (and its tool) to be filled in.
    attest = (
        "UPDATE app.stock_items SET has_identifiable_people = false, has_identifiable_property = false, "
        "facts_updated_by = $2, facts_updated_at = now(), ai_tool = $3 WHERE id = $1"
    )
    with pytest.raises(CheckFailed):
        await admin_db.execute(attest, item, stock["user"], None)
    await admin_db.execute(attest, item, stock["user"], "Generator X")
    with pytest.raises(CheckFailed):  # the derived AI flag cannot be switched off
        await admin_db.execute("UPDATE app.stock_items SET ai_generated = false WHERE id = $1", item)


@pytest.mark.parametrize(
    "fields",
    [
        {"created_by": None, "created_by_run_id": None},
        {"created_by_run_id": "run"},  # both authors
        {"status": "SHIPPED"},
        {"target_platforms": ["pond5"]},
        {"priority": "URGENT"},
        {"title": "   "},
    ],
)
async def test_idea_rows_keep_their_invariants(
    admin_db: asyncpg.Connection, stock: dict[str, Any], fields: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    fields = {k: (unit["run"] if v == "run" else v) for k, v in fields.items()}
    idea = _idea(unit["unit"], user=stock["user"], run=None, created_at="now", updated_at="now") | fields
    with pytest.raises(CheckFailed):
        await _execute(admin_db, _insert("stock_ideas", idea))


async def test_royalty_rows_keep_their_invariants(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    with pytest.raises(CheckFailed):  # an OK line without gross or net
        await admin_db.execute("UPDATE app.royalty_lines SET net_amount = NULL WHERE id = $1", unit["line"])
    with pytest.raises(CheckFailed):  # currency outside the allowlist
        await admin_db.execute("UPDATE app.royalty_lines SET currency = 'BTC' WHERE id = $1", unit["line"])
    with pytest.raises(CheckFailed):  # an ERROR line names its error
        await admin_db.execute(
            "UPDATE app.royalty_lines SET parse_status = 'ERROR' WHERE id = $1", unit["line"]
        )
    with pytest.raises(CheckFailed):  # the stored file is at most 1,000,000 bytes
        await admin_db.execute(
            "UPDATE app.royalty_imports SET file_bytes = $2 WHERE id = $1", unit["import"], b"x" * 1_000_001
        )
    with pytest.raises(CheckFailed):  # a discarded import keeps no file
        await admin_db.execute(
            "UPDATE app.royalty_imports SET status = 'DISCARDED', discarded_by = $2, discarded_at = now() "
            "WHERE id = $1",
            unit["import"],
            stock["user"],
        )
    with pytest.raises(CheckFailed):  # posting names its request, hash, totals and approver
        await admin_db.execute(
            "UPDATE app.royalty_imports SET status = 'POSTED' WHERE id = $1", unit["import"]
        )


async def test_the_same_file_is_imported_once_while_live(
    admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    row = await admin_db.fetchrow("SELECT * FROM app.royalty_imports WHERE id = $1", unit["import"])
    again = dict(row) | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}"}
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await _execute(admin_db, _insert("royalty_imports", again))
    await admin_db.execute(
        "UPDATE app.royalty_imports SET status = 'DISCARDED', file_bytes = NULL, discarded_by = $2, "
        "discarded_at = now() WHERE id = $1",
        unit["import"],
        stock["user"],
    )
    await _execute(admin_db, _insert("royalty_imports", again))


# --- the API role


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.stock_metadata_versions SET title = 'x'",
        "DELETE FROM app.stock_metadata_versions",
        "UPDATE app.stock_submission_transitions SET note = 'x'",
        "DELETE FROM app.stock_submission_transitions",
        "UPDATE app.royalty_mappings SET name = 'x'",
        "DELETE FROM app.royalty_mappings",
        "UPDATE app.royalty_lines SET net_amount = 2",
        "UPDATE app.royalty_lines SET row_number = 2",
        "DELETE FROM app.royalty_lines",
        "DELETE FROM app.royalty_imports",
        "DELETE FROM app.stock_submissions",
        "DELETE FROM app.stock_items",
        "DELETE FROM app.stock_ideas",
        "UPDATE app.stock_submissions SET payload_hash = 'x'",
        "UPDATE app.stock_items SET asset_version_id = gen_random_uuid()",
        "UPDATE app.royalty_imports SET file_sha256 = 'x'",
    ],
)
async def test_api_cannot_rewrite_stock_history(
    app_db: asyncpg.Connection, stock: dict[str, Any], statement: str
) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, stock["units"]["STOCK_VIDEO"]["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement)


async def test_api_does_its_job(app_db: asyncpg.Connection, stock: dict[str, Any]) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    async with app_db.transaction():
        await _in_unit(app_db, unit["unit"])
        await _execute(
            app_db,
            _insert(
                "stock_ideas",
                _idea(unit["unit"], user=stock["user"], run=None, created_at="now", updated_at="now"),
            ),
        )
        await _execute(
            app_db,
            _insert(
                "stock_metadata_versions",
                _metadata(unit["unit"], unit["item"], 2, user=stock["user"], run=None),
            ),
        )
        await app_db.execute(
            "UPDATE app.stock_ideas SET status = 'DONE', version = version + 1 WHERE id = $1", unit["idea"]
        )
        await app_db.execute(
            "UPDATE app.stock_items SET current_metadata_version_id = $2, content_note = 'Kopi', "
            "task_id = NULL, version = version + 1 WHERE id = $1",
            unit["item"],
            unit["metadata"],
        )
        await app_db.execute(
            "UPDATE app.stock_submissions SET status = 'WITHDRAWN', version = version + 1 WHERE id = $1",
            unit["submission"],
        )
        await app_db.execute(
            "UPDATE app.stock_platforms SET is_enabled = false WHERE business_unit_id = $1", unit["unit"]
        )
        await app_db.execute(
            "UPDATE app.royalty_lines SET parse_status = 'DUPLICATE' WHERE id = $1", unit["line"]
        )


@pytest.mark.parametrize(
    ("table", "fields"),
    [
        (
            "stock_ideas",
            {"status": "PROPOSED", "source": "AGENT", "created_by": None, "created_by_run_id": "run"},
        ),
        ("stock_ideas", {"status": "DONE"}),
        ("stock_metadata_versions", {"created_by": None, "created_by_run_id": "run"}),
        (
            "stock_submissions",
            {
                "status": "APPROVED_TO_SUBMIT",
                "approved_by": "user",
                "approved_at": "now",
                "step_up_at": "now",
            },
        ),
        ("royalty_imports", {"status": "POSTED"}),
    ],
)
async def test_api_inserts_only_what_a_command_starts_with(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    stock: dict[str, Any],
    table: str,
    fields: dict[str, Any],
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    fields = {
        k: {"run": unit["run"], "user": stock["user"]}.get(v, v) if isinstance(v, str) else v
        for k, v in fields.items()
    }
    if table == "stock_ideas":
        row = _idea(unit["unit"], user=stock["user"], run=None, created_at="now", updated_at="now")
    elif table == "stock_metadata_versions":
        row = _metadata(unit["unit"], unit["item"], 3, user=stock["user"], run=None)
    else:
        key = "submission" if table == "stock_submissions" else "import"
        found = await admin_db.fetchrow(f"SELECT * FROM app.{table} WHERE id = $1", unit[key])
        if table == "stock_submissions":  # close the fixture's row so only the policy can refuse
            await admin_db.execute(
                "UPDATE app.stock_submissions SET status = 'WITHDRAWN' WHERE id = $1", unit[key]
            )
        else:
            await admin_db.execute(
                "UPDATE app.royalty_imports SET status = 'DISCARDED', file_bytes = NULL, discarded_by = $2, "
                "discarded_at = now() WHERE id = $1",
                unit[key],
                stock["user"],
            )
        row = dict(found) | {"id": uuid.uuid4(), "idempotency_key": f"key-{uuid.uuid4()}"}
        if table == "royalty_imports":
            row |= {
                "approval_hash": HASH,
                "totals": {},
                "requested_by": stock["user"],
                "requested_at": "now",
                "approved_by": stock["user"],
                "approved_at": "now",
                "step_up_at": "now",
            }
    row |= fields
    async with app_db.transaction():
        await _in_unit(app_db, unit["unit"])
        with pytest.raises(Denied):
            await _execute(app_db, _insert(table, row))


async def test_posted_royalty_lines_only_change_their_match(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    async with app_db.transaction():  # while in preview, a line is not matched yet
        await _in_unit(app_db, unit["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.royalty_lines SET match_status = 'UNMATCHED' WHERE id = $1", unit["line"]
            )
    await admin_db.execute(
        "UPDATE app.royalty_imports SET status = 'POSTED', approval_hash = $2, totals = '{}'::jsonb, "
        "requested_by = $3, requested_at = now(), approved_by = $3, approved_at = now(), step_up_at = now() "
        "WHERE id = $1",
        unit["import"],
        HASH,
        stock["user"],
    )
    async with app_db.transaction():
        await _in_unit(app_db, unit["unit"])
        await app_db.execute(
            "UPDATE app.royalty_lines SET match_status = 'UNMATCHED' WHERE id = $1", unit["line"]
        )
    async with app_db.transaction():  # a posted line's parse result is final
        await _in_unit(app_db, unit["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.royalty_lines SET parse_status = 'DUPLICATE' WHERE id = $1", unit["line"]
            )


# --- the agent worker and the media worker


async def test_agent_worker_reads_the_catalogue_and_drafts(
    agent_db: asyncpg.Connection, stock: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    async with agent_db.transaction():
        await _in_unit(agent_db, unit["unit"])
        item = await agent_db.fetchrow(
            "SELECT id, business_unit_id, asset_version_id, origin, idea_id, task_id, "
            "has_identifiable_people, "
            "has_identifiable_property, release_names, content_note, ai_generated, ai_tool, status, "
            "current_metadata_version_id FROM app.stock_items WHERE task_id = $1",
            unit["task"],
        )
        assert item["id"] == unit["item"]
        assert (
            await agent_db.fetchval("SELECT title FROM app.stock_ideas WHERE id = $1", unit["idea"])
            == "Kopi tumpah slow motion"
        )
        assert (
            await agent_db.fetchval(
                "SELECT max(version_number) FROM app.stock_metadata_versions WHERE item_id = $1", unit["item"]
            )
            == 1
        )
        await _execute(
            agent_db,
            _insert(
                "stock_ideas",
                _idea(unit["unit"], user=None, run=unit["run"], created_at="now", updated_at="now"),
            ),
        )
        await _execute(
            agent_db,
            _insert(
                "stock_metadata_versions",
                _metadata(unit["unit"], unit["item"], 2, user=None, run=unit["run"]),
            ),
        )


@pytest.mark.parametrize(
    ("table", "fields"),
    [
        ("stock_ideas", {"status": "ACCEPTED"}),
        ("stock_ideas", {"source": "HUMAN", "created_by": "user", "created_by_run_id": None}),
        ("stock_metadata_versions", {"created_by": "user", "created_by_run_id": None}),
    ],
)
async def test_agent_worker_inserts_only_drafts_of_its_run(
    agent_db: asyncpg.Connection, stock: dict[str, Any], table: str, fields: dict[str, Any]
) -> None:
    unit = stock["units"]["STOCK_VIDEO"]
    fields = {k: stock["user"] if v == "user" else v for k, v in fields.items()}
    if table == "stock_ideas":
        row = _idea(unit["unit"], user=None, run=unit["run"], created_at="now", updated_at="now") | fields
    else:
        row = _metadata(unit["unit"], unit["item"], 2, user=None, run=unit["run"]) | fields
    async with agent_db.transaction():
        await _in_unit(agent_db, unit["unit"])
        with pytest.raises(Denied):
            await _execute(agent_db, _insert(table, row))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT created_by FROM app.stock_items",
        "SELECT created_by FROM app.stock_ideas",
        "UPDATE app.stock_ideas SET status = 'ACCEPTED'",
        "UPDATE app.stock_items SET content_note = 'x'",
        "UPDATE app.stock_metadata_versions SET title = 'x'",
        "DELETE FROM app.stock_ideas",
        "SELECT 1 FROM app.stock_submissions",
        "SELECT 1 FROM app.stock_submission_transitions",
        "SELECT 1 FROM app.royalty_mappings",
        "SELECT 1 FROM app.royalty_imports",
        "SELECT 1 FROM app.royalty_lines",
        "INSERT INTO app.stock_platforms (business_unit_id, platform_key, is_enabled, updated_by, "
        "updated_at) "
        "VALUES (gen_random_uuid(), 'adobe_stock', true, gen_random_uuid(), now())",
    ],
)
async def test_agent_worker_cannot_touch_what_it_is_not_trusted_with(
    agent_db: asyncpg.Connection, stock: dict[str, Any], statement: str
) -> None:
    async with agent_db.transaction():
        await _in_unit(agent_db, stock["units"]["STOCK_VIDEO"]["unit"])
        with pytest.raises(Denied):
            await agent_db.execute(statement)


@pytest.mark.parametrize("table", STOCK_TABLES)
async def test_media_worker_sees_no_stock_table(
    media_db: asyncpg.Connection, stock: dict[str, Any], table: str
) -> None:
    async with media_db.transaction():
        await _in_unit(media_db, stock["units"]["STOCK_VIDEO"]["unit"])
        with pytest.raises(Denied):
            await media_db.execute(f"SELECT 1 FROM app.{table}")
