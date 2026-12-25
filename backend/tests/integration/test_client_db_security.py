"""Database-level defences of the Phase 4 client tables (docs/phase-4/DESIGN.md section 8), proven as the real
roles: ``kbt_test_app`` (API), ``kbt_test_media`` and ``kbt_test_agent_worker``.

* Every client table has row-level security by business unit, and composite foreign keys keep a row's
  references inside its unit (a video never links a studio project of another unit).
* Money is whole rupiah in IDR, and an amount never changes after insert, for any role.
* Submitted quote versions, their lines, published rate card items and every history table do not change;
  statuses move only along their legal transitions; the API inserts only the rows its commands start with.
* The media worker scans proofs and renders previews, nothing else; the agent worker reads the run snapshot
  (no contact, bank account or amount) and inserts drafts.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "b" * 64
CLIENT_TABLES = (
    "clients",
    "client_document_profiles",
    "client_rate_cards",
    "client_rate_card_items",
    "client_document_files",
    "client_document_contents",
    "client_quotes",
    "client_quote_versions",
    "client_quote_lines",
    "client_quote_transitions",
    "client_projects",
    "client_project_videos",
    "client_project_milestones",
    "client_overrides",
    "client_video_previews",
    "client_invoices",
    "client_payments",
    "client_payment_transitions",
    "client_receipts",
    "client_refunds",
    "client_refund_transitions",
    "document_counters",
    "client_agent_drafts",
    "client_task_links",
)
MONEY_TABLES = (
    "client_invoices",
    "client_payments",
    "client_payment_transitions",
    "client_receipts",
    "client_refunds",
    "client_refund_transitions",
    "document_counters",
)
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError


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


def _value(value: Any) -> Any:
    """``"now"`` stands for the current time."""
    return datetime.now(UTC) if value == "now" else value


async def _insert(conn: asyncpg.Connection, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(
        f"INSERT INTO app.{table} ({columns}) VALUES ({params})", *[_value(v) for v in row.values()]
    )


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


async def _render_version(admin_db: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    """A clean video version of the unit (the studio output a preview is made from)."""
    asset, intent, version = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.assets (id, business_unit_id, kind, title, status, source, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'VIDEO', 'Clip', 'PROCESSING', 'OWN', $3, now(), now())",
        asset,
        unit,
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.upload_intents (id, business_unit_id, kind, status, filename, extension, mime_type, "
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
    return version


def _pdf_bytes(file_id: uuid.UUID) -> bytes:
    return f"%PDF-1.4 {file_id}".encode()


def _file(unit: uuid.UUID, user: uuid.UUID, purpose: str, **fields: Any) -> dict[str, Any]:
    """A proof in storage, or a generated PDF kept in the database (its bytes: ``_pdf_bytes(id)``)."""
    pdf = purpose.endswith("_PDF")
    file_id = uuid.uuid4()
    return {
        "id": file_id,
        "business_unit_id": unit,
        "purpose": purpose,
        "storage_key": None if pdf else f"client-documents/{unit}/{uuid.uuid4()}",
        "mime_type": "application/pdf" if pdf else "image/png",
        "sha256": hashlib.sha256(_pdf_bytes(file_id)).hexdigest() if pdf else HASH,
        "size_bytes": len(_pdf_bytes(file_id)) if pdf else 2048,
        "scan_status": "CLEAN" if pdf else "SCANNING",
        "scanned_at": "now" if pdf else None,
        "uploaded_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _content(file: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "file_id": file["id"],
        "business_unit_id": file["business_unit_id"],
        "content": _pdf_bytes(file["id"]),
        "created_at": "now",
        **fields,
    }


def _client(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "display_name": "PT Kopi Nusantara",
        "contact_name": "Budi",
        "phone": "+62 812-3456-7890",
        "email": "budi@kopi.test",
        "status": "ACTIVE",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _settings(unit: uuid.UUID, user: uuid.UUID, number: int, *, status: str, **fields: Any) -> dict[str, Any]:
    active = status != "DRAFT"
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "version_number": number,
        "status": status,
        "created_by": user,
        "activated_by": user if active else None,
        "activated_at": "now" if active else None,
        "step_up_at": "now" if active else None,
        "retired_at": "now" if status == "RETIRED" else None,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _item(unit: uuid.UUID, card: uuid.UUID, position: int, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "rate_card_id": card,
        "position": position,
        "code": f"PAKET_{position}",
        "kind": "PACKAGE",
        "name": "Video promosi 30 detik",
        "unit_price": Decimal("1500000"),
        "unit": "PER_PACKAGE",
        "base_duration_s": 30,
        "revision_allowance": 2,
        "creates_video": True,
        "created_at": "now",
        **fields,
    }


def _version(
    unit: uuid.UUID, quote: uuid.UUID, card: uuid.UUID, user: uuid.UUID, number: int
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "quote_id": quote,
        "version_no": number,
        "state": "CURRENT",
        "rate_card_id": card,
        "title": "Video promosi kopi",
        "scope": "Dua video 30 detik",
        "discount_percent": 10,
        "dp_percent": 50,
        "delivery_due": date(2027, 1, 31),
        "valid_until": date(2027, 1, 4),
        "subtotal": Decimal("3000000"),
        "discount_amount": Decimal("300000"),
        "total": Decimal("2700000"),
        "dp_amount": Decimal("1350000"),
        "final_amount": Decimal("1350000"),
        "tax_amount": Decimal("0"),
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
    }


def _line(unit: uuid.UUID, version: uuid.UUID, item: uuid.UUID, position: int) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "version_id": version,
        "position": position,
        "rate_card_item_id": item,
        "item_code": "PAKET_1",
        "item_kind": "PACKAGE",
        "item_name": "Video promosi 30 detik",
        "unit": "PER_PACKAGE",
        "unit_price": Decimal("1500000"),
        "quantity": 2,
        "line_total": Decimal("3000000"),
        "creates_video": True,
        "revision_allowance": 2,
    }


def _invoice(unit: uuid.UUID, rows: dict[str, Any], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "number": "INV/2026/0001",
        "kind": "DP",
        "client_project_id": rows["project"],
        "quote_id": rows["quote"],
        "quote_version_id": rows["version"],
        "amount": Decimal("1350000"),
        "issued_on": date(2026, 12, 21),
        "due_on": date(2026, 12, 21),
        "state": "ISSUED",
        "profile_id": rows["profile"],
        "pdf_file_id": rows["invoice_pdf"],
        "issued_by": user,
        "issued_at": "now",
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


def _payment(unit: uuid.UUID, invoice: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "invoice_id": invoice,
        "cash_amount": Decimal("1323000"),
        "withholding_amount": Decimal("27000"),
        "received_on": date(2026, 12, 21),
        "method": "BANK_TRANSFER",
        "status": "PENDING_VERIFICATION",
        "recorded_by": user,
        "recorded_at": "now",
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


def _refund(unit: uuid.UUID, project: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "client_project_id": project,
        "amount": Decimal("500000"),
        "reason": "Proyek dibatalkan klien",
        "status": "REQUESTED",
        "requested_by": user,
        "requested_at": "now",
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


async def _seed_unit(
    admin_db: asyncpg.Connection, code: str, unit: uuid.UUID, user: uuid.UUID, verifier: uuid.UUID
) -> dict[str, Any]:
    """One row in every client table of the unit, inserted as superuser (which bypasses RLS and grants, not
    the checks and guards)."""
    rows: dict[str, Any] = {"unit": unit}
    task, run, studio = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
        "VALUES ($1, $2, $3, 'GENERAL', 'ASSIGNED', 3, $4)",
        task,
        unit,
        f"Task {code}",
        user,
    )
    await admin_db.execute(
        "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, status, "
        "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
        "prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, 'orchestrator', 3, "
        "'PLAN_AND_EXECUTE', 'RUNNING', $4, false, $5, $6, 'planner', 'orchestrator.v3', $6, '{}'::jsonb, "
        "now(), now())",
        run,
        unit,
        task,
        user,
        f"key-{run}",
        HASH,
    )
    await admin_db.execute(
        "INSERT INTO app.creative_projects (id, business_unit_id, title, status, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'Studio', 'DRAFT', $3, now(), now())",
        studio,
        unit,
        user,
    )
    rows |= {"task": task, "run": run, "studio": studio}
    rows["render"] = await _render_version(admin_db, unit, user)

    client = _client(unit, user)
    profile = _settings(
        unit,
        user,
        1,
        status="ACTIVE",
        business_name="KOPI BUKA TUTUP",
        address="Jl. Kopi 1, Jakarta",
        bank_name="BCA",
        bank_account_number="1234567890",
        bank_account_holder="KOPI BUKA TUTUP",
    )
    card = _settings(unit, user, 1, status="DRAFT")
    item = _item(unit, card["id"], 1)
    await _insert(admin_db, "clients", client)
    await _insert(admin_db, "client_document_profiles", profile)
    await _insert(admin_db, "client_rate_cards", card)
    await _insert(admin_db, "client_rate_card_items", item)
    await admin_db.execute(
        "UPDATE app.client_rate_cards SET status = 'ACTIVE', activated_by = $2, activated_at = now(), "
        "step_up_at = now() WHERE id = $1",
        card["id"],
        user,
    )
    files = {
        purpose: _file(unit, user, purpose)
        for purpose in ("QUOTE_PDF", "INVOICE_PDF", "RECEIPT_PDF", "PAYMENT_PROOF", "ACCEPTANCE_PROOF")
    }
    for row in files.values():
        await _insert(admin_db, "client_document_files", row)
        if row["storage_key"] is None:
            await _insert(admin_db, "client_document_contents", _content(row))

    quote = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "kind": "BASE",
        "client_id": client["id"],
        "status": "DRAFT",
        "created_by": user,
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "created_at": "now",
        "updated_at": "now",
    }
    version = _version(unit, quote["id"], card["id"], user, 1)
    line = _line(unit, version["id"], item["id"], 1)
    await _insert(admin_db, "client_quotes", quote)
    await _insert(admin_db, "client_quote_versions", version)
    await _insert(admin_db, "client_quote_lines", line)
    await admin_db.execute(
        "UPDATE app.client_quote_versions SET profile_id = $2, payload_hash = $3, submitted_by = $4, "
        "submitted_at = now(), approved_by = $5, approved_at = now(), step_up_at = now(), pdf_file_id = $6 "
        "WHERE id = $1",
        version["id"],
        profile["id"],
        HASH,
        user,
        verifier,
        files["QUOTE_PDF"]["id"],
    )
    await admin_db.execute(
        "UPDATE app.client_quotes SET number = 'PNW/2026/0001', status = 'ACCEPTED', current_version_id = $2 "
        "WHERE id = $1",
        quote["id"],
        version["id"],
    )
    await _insert(
        admin_db,
        "client_quote_transitions",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "quote_id": quote["id"],
            "version_id": version["id"],
            "from_status": "SENT",
            "to_status": "ACCEPTED",
            "actor_id": user,
            "channel": "WHATSAPP",
            "occurred_on": date(2026, 12, 21),
            "proof_file_id": files["ACCEPTANCE_PROOF"]["id"],
            "created_at": "now",
        },
    )
    project = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "code": "PNW-2026-0001",
        "client_id": client["id"],
        "base_quote_id": quote["id"],
        "title": "Video promosi kopi",
        "delivery_due": date(2027, 1, 31),
        "contract_total": Decimal("2700000"),
        "lifecycle": "OPEN",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
    }
    await _insert(admin_db, "client_projects", project)
    video = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "client_project_id": project["id"],
        "sequence": 1,
        "code": "PNW-2026-0001-V01",
        "title": "Video promosi 30 detik #1",
        "source_quote_line_id": line["id"],
        "base_revision_allowance": 2,
        "creative_project_id": studio,
        "linked_by": user,
        "linked_at": "now",
        "created_at": "now",
        "updated_at": "now",
    }
    await _insert(admin_db, "client_project_videos", video)
    await _insert(
        admin_db,
        "client_project_milestones",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "client_project_id": project["id"],
            "title": "Draf pertama",
            "due_on": date(2027, 1, 10),
            "created_by": user,
            "created_at": "now",
            "updated_at": "now",
        },
    )
    override = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "client_project_id": project["id"],
        "client_video_id": video["id"],
        "kind": "START_PRODUCTION_BEFORE_DP",
        "reason": "Klien tetap, pembayaran menyusul",
        "granted_by": user,
        "granted_at": "now",
        "step_up_at": "now",
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_fingerprint": HASH,
    }
    await _insert(admin_db, "client_overrides", override)
    preview = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "client_video_id": video["id"],
        "asset_version_id": rows["render"],
        "status": "QUEUED",
        "created_at": "now",
        "updated_at": "now",
    }
    await _insert(admin_db, "client_video_previews", preview)
    rows |= {
        "client": client["id"],
        "profile": profile["id"],
        "card": card["id"],
        "item": item["id"],
        "quote": quote["id"],
        "version": version["id"],
        "line": line["id"],
        "project": project["id"],
        "video": video["id"],
        "override": override["id"],
        "preview": preview["id"],
        "invoice_pdf": files["INVOICE_PDF"]["id"],
        "proof": files["PAYMENT_PROOF"]["id"],
    }

    invoice = _invoice(unit, rows, user)
    payment = _payment(
        unit,
        invoice["id"],
        user,
        status="VERIFIED",
        verified_by=verifier,
        verified_at="now",
        verify_step_up_at="now",
        bank_reference="MUTASI-001",
        payment_proof_file_id=files["PAYMENT_PROOF"]["id"],
    )
    await _insert(admin_db, "client_invoices", invoice)
    await _insert(admin_db, "client_payments", payment)
    await _insert(
        admin_db,
        "client_payment_transitions",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "payment_id": payment["id"],
            "from_status": "PENDING_VERIFICATION",
            "to_status": "VERIFIED",
            "actor_id": verifier,
            "created_at": "now",
        },
    )
    receipt = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "number": "KWT/2026/0001",
        "payment_id": payment["id"],
        "amount": Decimal("1323000"),
        "issued_on": date(2026, 12, 21),
        "status": "ISSUED",
        "pdf_file_id": files["RECEIPT_PDF"]["id"],
        "issued_by": verifier,
        "issued_at": "now",
        "updated_at": "now",
    }
    await _insert(admin_db, "client_receipts", receipt)
    refund = _refund(unit, project["id"], user)
    await _insert(admin_db, "client_refunds", refund)
    await _insert(
        admin_db,
        "client_refund_transitions",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "refund_id": refund["id"],
            "to_status": "REQUESTED",
            "actor_id": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin_db,
        "document_counters",
        {"business_unit_id": unit, "kind": "INV", "year": 2026, "last_value": 1},
    )
    await _insert(
        admin_db,
        "client_agent_drafts",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "kind": "INTAKE",
            "client_id": client["id"],
            "task_id": task,
            "created_by_run_id": run,
            "content": {"goal": "Promosi"},
            "created_at": "now",
        },
    )
    await _insert(
        admin_db,
        "client_task_links",
        {
            "task_id": task,
            "business_unit_id": unit,
            "client_id": client["id"],
            "client_project_id": project["id"],
            "linked_by": user,
            "linked_at": "now",
        },
    )
    return rows | {
        "invoice": invoice["id"],
        "payment": payment["id"],
        "receipt": receipt["id"],
        "refund": refund["id"],
    }


@pytest.fixture
async def seeded(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    user = await _user(admin_db, "sales")
    verifier = await _user(admin_db, "finance")
    data: dict[str, Any] = {"user": user, "verifier": verifier, "units": {}}
    for code, unit in business_units.items():
        data["units"][code] = await _seed_unit(admin_db, code, unit, user, verifier)
    return data


def _mine(seeded: dict[str, Any]) -> dict[str, Any]:
    return seeded["units"]["CLIENT_SERVICES"]


def _other(seeded: dict[str, Any]) -> dict[str, Any]:
    return seeded["units"]["STOCK_VIDEO"]


# --- row-level security and unit-bound references


async def test_every_client_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    tables = (*CLIENT_TABLES, "client_document_uploads")  # the API may not read staged bytes back
    rows = await admin_db.fetch(
        "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relname = ANY($1::text[])",
        list(tables),
    )
    assert {row["relname"]: row["relrowsecurity"] for row in rows} == dict.fromkeys(tables, True)


async def test_client_rows_of_other_units_are_invisible(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = _mine(seeded), _other(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        for table in CLIENT_TABLES:
            units = {r[0] for r in await app_db.fetch(f"SELECT DISTINCT business_unit_id FROM app.{table}")}
            assert units == {mine["unit"]}, table
    async with app_db.transaction():
        await _in_unit(app_db, other["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.clients WHERE id = $1", mine["client"]) == 0
        assert (
            await app_db.fetchval("SELECT count(*) FROM app.client_payments WHERE id = $1", mine["payment"])
            == 0
        )
    async with app_db.transaction():  # no unit context at all: nothing
        for table in CLIENT_TABLES:
            assert await app_db.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table


async def test_api_cannot_write_into_another_unit(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, _mine(seeded)["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, "clients", _client(_other(seeded)["unit"], seeded["user"]))


async def _studio(admin_db: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    studio = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.creative_projects (id, business_unit_id, title, status, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'Studio', 'DRAFT', $3, now(), now())",
        studio,
        unit,
        user,
    )
    return studio


async def test_a_video_cannot_link_a_studio_project_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, user = _mine(seeded), _other(seeded), seeded["user"]
    await admin_db.execute(
        "UPDATE app.client_project_videos SET creative_project_id = NULL, linked_by = NULL, linked_at = NULL "
        "WHERE id = $1",
        mine["video"],
    )
    foreign = await _studio(admin_db, other["unit"], user)
    with pytest.raises(ForeignKeyFailed):
        await admin_db.execute(
            "UPDATE app.client_project_videos SET creative_project_id = $2, linked_by = $3, linked_at = "
            "now() "
            "WHERE id = $1",
            mine["video"],
            foreign,
            user,
        )
    own = await _studio(admin_db, mine["unit"], user)
    await admin_db.execute(
        "UPDATE app.client_project_videos SET creative_project_id = $2, linked_by = $3, linked_at = now() "
        "WHERE id = $1",
        mine["video"],
        own,
        user,
    )


async def test_an_invoice_cannot_name_a_file_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = _mine(seeded), _other(seeded)
    row = _invoice(mine["unit"], mine, seeded["user"], number="INV/2026/0002", kind="FINAL")
    with pytest.raises(ForeignKeyFailed):
        await _insert(admin_db, "client_invoices", row | {"pdf_file_id": other["invoice_pdf"]})


async def test_a_preview_cannot_come_from_a_render_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = _mine(seeded), _other(seeded)
    foreign = await _render_version(admin_db, other["unit"], seeded["user"])
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "client_video_previews",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "client_video_id": mine["video"],
                "asset_version_id": foreign,
                "status": "QUEUED",
                "created_at": "now",
                "updated_at": "now",
            },
        )


async def test_a_payment_proof_belongs_to_the_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = _mine(seeded), _other(seeded)
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "client_payments",
            _payment(mine["unit"], mine["invoice"], seeded["user"], payment_proof_file_id=other["proof"]),
        )


# --- money: whole rupiah in IDR, never changed after insert


@pytest.mark.parametrize(
    "fields",
    [{"amount": Decimal("1500000.50")}, {"amount": Decimal("-1")}, {"currency_code": "USD"}],
    ids=["fraction", "negative", "currency"],
)
async def test_invoice_amounts_are_whole_rupiah(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], fields: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    row = _invoice(mine["unit"], mine, seeded["user"], number="INV/2026/0002", kind="FINAL") | fields
    with pytest.raises(CheckFailed):
        await _insert(admin_db, "client_invoices", row)


@pytest.mark.parametrize(
    "fields",
    [
        {"cash_amount": Decimal("0.5")},
        {"withholding_amount": Decimal("-1")},
        {"cash_amount": Decimal("0"), "withholding_amount": Decimal("0")},
    ],
    ids=["fraction", "negative", "nothing"],
)
async def test_payment_amounts_are_whole_and_positive(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], fields: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db, "client_payments", _payment(mine["unit"], mine["invoice"], seeded["user"]) | fields
        )


async def test_quote_totals_must_add_up(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = _mine(seeded)
    row = _version(mine["unit"], mine["quote"], mine["card"], seeded["user"], 2) | {
        "state": "SUPERSEDED",
        "final_amount": Decimal("1350001"),
    }
    with pytest.raises(CheckFailed):
        await _insert(admin_db, "client_quote_versions", row)


@pytest.mark.parametrize(
    ("table", "column", "key"),
    [
        ("client_invoices", "amount", "invoice"),
        ("client_payments", "cash_amount", "payment"),
        ("client_payments", "withholding_amount", "payment"),
        ("client_receipts", "amount", "receipt"),
        ("client_refunds", "amount", "refund"),
    ],
)
async def test_amounts_never_change_for_any_role(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    seeded: dict[str, Any],
    table: str,
    column: str,
    key: str,
) -> None:
    mine = _mine(seeded)
    statement = f"UPDATE app.{table} SET {column} = {column} + 1 WHERE id = $1"
    async with app_db.transaction():  # the API has no grant on it
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement, mine[key])
    with pytest.raises(Denied, match="keeps"):  # and the guard refuses even a superuser
        await admin_db.execute(statement, mine[key])


async def test_document_numbers_only_go_up(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        value = await app_db.fetchval(
            "INSERT INTO app.document_counters (business_unit_id, kind, year, last_value) VALUES ($1, "
            "'INV', 2026, 1) "
            "ON CONFLICT (business_unit_id, kind, year) DO UPDATE SET last_value = "
            "document_counters.last_value + 1 "
            "RETURNING last_value",
            mine["unit"],
        )
        assert value == 2
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.document_counters SET last_value = 1 WHERE business_unit_id = $1 AND kind = "
                "'INV'",
                mine["unit"],
            )


# --- history and versions do not change


async def test_a_draft_quote_version_and_its_lines_are_edited(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    await admin_db.execute(
        "UPDATE app.client_quote_versions SET state = 'SUPERSEDED' WHERE id = $1", mine["version"]
    )
    draft = _version(mine["unit"], mine["quote"], mine["card"], seeded["user"], 2)
    line = _line(mine["unit"], draft["id"], mine["item"], 1)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "client_quote_versions", draft)
        await _insert(app_db, "client_quote_lines", line)
        await app_db.execute(
            "UPDATE app.client_quote_versions SET title = 'Judul baru' WHERE id = $1", draft["id"]
        )
        await app_db.execute("DELETE FROM app.client_quote_lines WHERE id = $1", line["id"])
        await _insert(app_db, "client_quote_lines", line | {"id": uuid.uuid4()})


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.client_quote_versions SET title = 'Diubah' WHERE id = $1",
        "UPDATE app.client_quote_versions SET total = total, subtotal = subtotal + 1, "
        "discount_amount = discount_amount + 1 WHERE id = $1",
        "UPDATE app.client_quote_versions SET approved_at = now() - interval '1 day' WHERE id = $1",
        "DELETE FROM app.client_quote_lines WHERE version_id = $1",
    ],
)
async def test_a_submitted_quote_version_never_changes(
    app_db: asyncpg.Connection, seeded: dict[str, Any], statement: str
) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement, mine["version"])


async def test_no_line_is_added_to_a_submitted_version(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, "client_quote_lines", _line(mine["unit"], mine["version"], mine["item"], 2))


async def test_a_submitted_version_is_superseded_once(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.client_quote_versions SET state = 'SUPERSEDED' WHERE id = $1", mine["version"]
        )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.client_quote_versions SET state = 'CURRENT' WHERE id = $1", mine["version"]
            )


async def test_only_a_draft_rate_card_changes_its_items(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute("DELETE FROM app.client_rate_card_items WHERE id = $1", mine["item"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, "client_rate_card_items", _item(mine["unit"], mine["card"], 2))
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.client_rate_cards SET max_discount_percent = 30 WHERE id = $1", mine["card"]
            )
    draft = _settings(mine["unit"], seeded["user"], 2, status="DRAFT")
    item = _item(mine["unit"], draft["id"], 1)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "client_rate_cards", draft)
        await _insert(app_db, "client_rate_card_items", item)
        await app_db.execute(
            "UPDATE app.client_rate_cards SET max_discount_percent = 30 WHERE id = $1", draft["id"]
        )
        await app_db.execute("DELETE FROM app.client_rate_card_items WHERE id = $1", item["id"])
        await app_db.execute(  # activation retires the active version first: one active per unit
            "UPDATE app.client_rate_cards SET status = 'RETIRED', retired_at = now() WHERE id = $1",
            mine["card"],
        )
        await app_db.execute(
            "UPDATE app.client_rate_cards SET status = 'ACTIVE', activated_by = $2, activated_at = now(), "
            "step_up_at = now() WHERE id = $1",
            draft["id"],
            seeded["user"],
        )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.client_quote_transitions SET note = 'x'",
        "DELETE FROM app.client_quote_transitions",
        "UPDATE app.client_payment_transitions SET note = 'x'",
        "DELETE FROM app.client_payment_transitions",
        "DELETE FROM app.client_refund_transitions",
        "DELETE FROM app.client_payments",
        "DELETE FROM app.client_invoices",
        "DELETE FROM app.client_receipts",
        "DELETE FROM app.client_refunds",
        "DELETE FROM app.client_document_files",
        "DELETE FROM app.client_quotes",
        "DELETE FROM app.clients",
        "UPDATE app.client_invoices SET number = 'INV/2026/0009'",
        "UPDATE app.client_quotes SET kind = 'ADDITIONAL'",
        "UPDATE app.client_document_files SET storage_key = 'x'",
        "UPDATE app.client_project_videos SET base_revision_allowance = 9",
        "UPDATE app.client_projects SET contract_total = 1",
        "UPDATE app.client_agent_drafts SET content = '{}'::jsonb",
    ],
)
async def test_api_cannot_rewrite_client_history(
    app_db: asyncpg.Connection, seeded: dict[str, Any], statement: str
) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, _mine(seeded)["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement)


@pytest.mark.parametrize(
    ("setup", "statement"),
    [
        (None, "UPDATE app.client_quotes SET status = 'DRAFT' WHERE id = $1"),
        (None, "UPDATE app.client_quotes SET number = 'PNW/2026/0002' WHERE id = $1"),
        (
            "UPDATE app.client_invoices SET state = 'VOID', voided_by = created.user, voided_at = now(), "
            "void_reason = 'x', void_step_up_at = now() WHERE id = $1",
            "UPDATE app.client_invoices SET state = 'ISSUED', voided_by = NULL, voided_at = NULL, "
            "void_reason = NULL, "
            "void_step_up_at = NULL WHERE id = $1",
        ),
        (None, "UPDATE app.client_payments SET status = 'REJECTED' WHERE id = $1"),
        (None, "UPDATE app.client_receipts SET status = 'ISSUED', number = 'KWT/2026/0002' WHERE id = $1"),
        (None, "UPDATE app.client_refunds SET status = 'COMPLETED' WHERE id = $1"),
        (None, "UPDATE app.client_overrides SET consumed_at = now() + interval '1 hour' WHERE id = $1"),
        (
            None,
            "UPDATE app.client_project_videos SET creative_project_id = NULL, linked_by = NULL, linked_at = "
            "NULL "
            "WHERE id = $1",
        ),
        (None, "UPDATE app.client_video_previews SET status = 'QUEUED' WHERE id = $1"),
    ],
    ids=[
        "quote-accepted",
        "quote-number",
        "invoice-void",
        "payment-verified",
        "receipt",
        "refund-requested",
        "override-consumed",
        "video-linked",
        "preview-ready",
    ],
)
async def test_statuses_move_only_along_legal_transitions(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    seeded: dict[str, Any],
    setup: str | None,
    statement: str,
) -> None:
    mine = _mine(seeded)
    target = {
        "client_quotes": mine["quote"],
        "client_invoices": mine["invoice"],
        "client_payments": mine["payment"],
        "client_receipts": mine["receipt"],
        "client_refunds": mine["refund"],
        "client_overrides": mine["override"],
        "client_project_videos": mine["video"],
        "client_video_previews": mine["preview"],
    }[statement.split()[1].removeprefix("app.")]
    # Bring the rows into the state the statement would move them out of (as an operator).
    await admin_db.execute(
        "UPDATE app.client_overrides SET consumed_at = now() WHERE id = $1", mine["override"]
    )
    await admin_db.execute(
        "UPDATE app.client_video_previews SET status = 'READY', storage_key = $2, sha256 = $3, size_bytes = "
        "10 "
        "WHERE id = $1",
        mine["preview"],
        f"client-previews/{mine['unit']}/{mine['preview']}.mp4",
        HASH,
    )
    await admin_db.execute(
        "UPDATE app.client_refunds SET status = 'REJECTED', decided_by = $2, decided_at = now(), step_up_at "
        "= now(), "
        "reject_reason = 'Tidak' WHERE id = $1",
        mine["refund"],
        seeded["verifier"],
    )
    await admin_db.execute(
        "UPDATE app.client_receipts SET status = 'VOID', voided_by = $2, voided_at = now() WHERE id = $1",
        mine["receipt"],
        seeded["verifier"],
    )
    if setup:
        await admin_db.execute(setup.replace("created.user", f"'{seeded['user']}'"), target)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement, target)


async def test_a_withholding_reference_is_added_once(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.client_payments SET withholding_ref = 'BP-001', withholding_ref_added_by = $2, "
            "withholding_ref_added_at = now() WHERE id = $1",
            mine["payment"],
            seeded["verifier"],
        )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(
                "UPDATE app.client_payments SET withholding_ref = 'BP-002' WHERE id = $1", mine["payment"]
            )


async def test_one_live_invoice_per_quote_and_kind(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    duplicate = _invoice(mine["unit"], mine, seeded["user"], number="INV/2026/0002")
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        await _insert(admin_db, "client_invoices", duplicate)
    await admin_db.execute(
        "UPDATE app.client_invoices SET state = 'VOID', voided_by = $2, voided_at = now(), void_reason = "
        "'Salah', "
        "void_step_up_at = now() WHERE id = $1",
        mine["invoice"],
        seeded["user"],
    )
    await _insert(admin_db, "client_invoices", duplicate)  # the replacement gets a new number


# --- what the API inserts


async def test_api_does_its_job(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = _mine(seeded), seeded["user"]
    render = await _render_version(admin_db, mine["unit"], user)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        client = _client(mine["unit"], user)
        await _insert(app_db, "clients", client)
        await app_db.execute(
            "UPDATE app.clients SET phone = '0812345678', version = version + 1 WHERE id = $1", client["id"]
        )
        await _insert(app_db, "client_document_files", _file(mine["unit"], user, "PAYMENT_PROOF"))
        pdf = _file(mine["unit"], user, "INVOICE_PDF")
        await _insert(app_db, "client_document_files", pdf)
        await _insert(app_db, "client_document_contents", _content(pdf))
        await _insert(
            app_db,
            "client_payments",
            _payment(
                mine["unit"],
                mine["invoice"],
                user,
                cash_amount=Decimal("27000"),
                withholding_amount=Decimal("0"),
            ),
        )
        await _insert(app_db, "client_refunds", _refund(mine["unit"], mine["project"], user))
        await _insert(
            app_db,
            "client_video_previews",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "client_video_id": mine["video"],
                "asset_version_id": render,
                "status": "QUEUED",
                "requested_by": user,
                "created_at": "now",
                "updated_at": "now",
            },
        )
        await app_db.execute(
            "UPDATE app.client_refunds SET status = 'APPROVED', decided_by = $2, decided_at = now(), "
            "step_up_at = now(), version = version + 1 WHERE id = $1",
            mine["refund"],
            seeded["verifier"],
        )
        await app_db.execute(
            "UPDATE app.client_overrides SET consumed_at = now() WHERE id = $1", mine["override"]
        )
        await app_db.execute("DELETE FROM app.client_task_links WHERE task_id = $1", mine["task"])


async def test_a_pdf_is_kept_in_the_database_and_a_proof_in_storage(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = _mine(seeded), seeded["user"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db, "client_document_files", _file(mine["unit"], user, "QUOTE_PDF", storage_key="k/1")
        )
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db, "client_document_files", _file(mine["unit"], user, "PAYMENT_PROOF", storage_key=None)
        )


@pytest.mark.parametrize(
    "change",
    [
        {"content": _pdf_bytes(uuid.uuid4())},  # same size, another digest
        {"content": b"%PDF-1.4 " + b"x" * 60},  # another size
    ],
)
async def test_stored_pdf_bytes_match_their_file_row(
    app_db: asyncpg.Connection, seeded: dict[str, Any], change: dict[str, Any]
) -> None:
    mine, user = _mine(seeded), seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        pdf = _file(mine["unit"], user, "QUOTE_PDF")
        await _insert(app_db, "client_document_files", pdf)
        with pytest.raises(Denied):
            await _insert(app_db, "client_document_contents", _content(pdf, **change))


async def test_only_generated_pdfs_have_stored_bytes(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = _mine(seeded), seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        proof = _file(mine["unit"], user, "PAYMENT_PROOF")
        await _insert(app_db, "client_document_files", proof)
        with pytest.raises(Denied):
            await _insert(app_db, "client_document_contents", _content(proof))


@pytest.mark.parametrize(
    "table", ["client_quote_transitions", "client_payment_transitions", "client_refund_transitions"]
)
@pytest.mark.parametrize("change", ["UPDATE app.{table} SET note = 'x'", "DELETE FROM app.{table}"])
async def test_status_history_is_never_rewritten_even_by_an_operator(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], table: str, change: str
) -> None:
    """The transition tables record who moved what when: appended, never changed (plan Task 1)."""
    assert await admin_db.fetchval(f"SELECT count(*) FROM app.{table}") > 0
    with pytest.raises(Denied, match="history"):
        await admin_db.execute(change.format(table=table))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.client_document_contents SET content = content",
        "DELETE FROM app.client_document_contents",
    ],
)
async def test_stored_pdf_bytes_never_change(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any], statement: str
) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, _mine(seeded)["unit"])
        with pytest.raises(Denied):
            await app_db.execute(statement)
    with pytest.raises(Denied):  # not even an operator
        await admin_db.execute(statement)


async def test_pdf_bytes_cannot_belong_to_a_file_of_another_unit(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = _mine(seeded), _other(seeded)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"], other["unit"])
        pdf = _file(other["unit"], seeded["user"], "INVOICE_PDF")
        await _insert(app_db, "client_document_files", pdf)
        with pytest.raises(ForeignKeyFailed):
            await _insert(app_db, "client_document_contents", _content(pdf, business_unit_id=mine["unit"]))


# --- proofs staged for their scan (client_document_uploads)


def _staged_proof(unit: uuid.UUID, user: uuid.UUID, content: bytes, **fields: Any) -> dict[str, Any]:
    """A SCANNING proof whose row describes ``content``, as the API writes it before the scan."""
    return _file(
        unit,
        user,
        "PAYMENT_PROOF",
        mime_type="application/pdf",
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        **fields,
    )


def _upload(file: dict[str, Any], content: bytes, **fields: Any) -> dict[str, Any]:
    return {
        "file_id": file["id"],
        "business_unit_id": file["business_unit_id"],
        "content": content,
        "created_at": "now",
        **fields,
    }


async def test_the_api_stages_a_proof_for_its_scan_and_cannot_read_it_back(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, content = _mine(seeded), b"%PDF-1.7 staged proof"
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        proof = _staged_proof(mine["unit"], seeded["user"], content)
        await _insert(app_db, "client_document_files", proof)
        await _insert(app_db, "client_document_uploads", _upload(proof, content))
        for statement in (
            "SELECT content FROM app.client_document_uploads",
            "UPDATE app.client_document_uploads SET created_at = now()",
            "DELETE FROM app.client_document_uploads",
        ):
            with pytest.raises(Denied):
                async with app_db.transaction():
                    await app_db.execute(statement)


@pytest.mark.parametrize(
    "case",
    ["other bytes", "generated pdf", "already scanned", "second copy"],
)
async def test_staged_bytes_match_a_proof_that_waits_for_its_scan(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any], case: str
) -> None:
    mine, user, content = _mine(seeded), seeded["user"], b"%PDF-1.7 staged proof"
    if case == "already scanned":  # only the media worker marks a proof scanned
        file = _staged_proof(mine["unit"], user, content, scan_status="CLEAN", scanned_at="now")
        await _insert(admin_db, "client_document_files", file)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        if case == "generated pdf":
            file = _file(mine["unit"], user, "RECEIPT_PDF")
            content = _pdf_bytes(file["id"])
        elif case != "already scanned":
            file = _staged_proof(mine["unit"], user, content)
        if case != "already scanned":
            await _insert(app_db, "client_document_files", file)
        if case == "second copy":
            await _insert(app_db, "client_document_uploads", _upload(file, content))
        staged = b"%PDF-1.7 staged proog" if case == "other bytes" else content
        with pytest.raises((Denied, asyncpg.exceptions.UniqueViolationError)):
            await _insert(app_db, "client_document_uploads", _upload(file, staged))


async def test_staged_bytes_cannot_belong_to_a_file_of_another_unit(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, content = _mine(seeded), _other(seeded), b"%PDF-1.7 staged proof"
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"], other["unit"])
        proof = _staged_proof(other["unit"], seeded["user"], content)
        await _insert(app_db, "client_document_files", proof)
        with pytest.raises(ForeignKeyFailed):
            await _insert(
                app_db, "client_document_uploads", _upload(proof, content, business_unit_id=mine["unit"])
            )


async def test_media_worker_reads_and_removes_staged_bytes_of_its_unit_only(
    media_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other, content = _mine(seeded), _other(seeded), b"%PDF-1.7 staged proof"
    proof = _staged_proof(mine["unit"], seeded["user"], content)
    await _insert(admin_db, "client_document_files", proof)
    await _insert(admin_db, "client_document_uploads", _upload(proof, content))
    async with media_db.transaction():
        await _in_unit(media_db, other["unit"])
        assert await media_db.fetchval("SELECT count(*) FROM app.client_document_uploads") == 0
    async with media_db.transaction():
        await _in_unit(media_db, mine["unit"])
        for statement in (
            "UPDATE app.client_document_uploads SET content = content",
            "INSERT INTO app.client_document_uploads (file_id) VALUES (gen_random_uuid())",
        ):
            with pytest.raises(Denied):
                async with media_db.transaction():
                    await media_db.execute(statement)
        staged = await media_db.fetchrow(
            "SELECT f.created_at, u.content FROM app.client_document_files f "
            "JOIN app.client_document_uploads u ON u.file_id = f.id WHERE f.id = $1",
            proof["id"],
        )
        assert bytes(staged["content"]) == content
        await media_db.execute("DELETE FROM app.client_document_uploads WHERE file_id = $1", proof["id"])
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_document_uploads") == 0


@pytest.mark.parametrize(
    ("table", "fields"),
    [
        ("client_rate_cards", {"status": "ACTIVE"}),
        ("client_quotes", {"status": "PENDING_APPROVAL", "number": "PNW/2026/0005"}),
        ("client_invoices", {"state": "CLOSED", "closed_at": "now"}),
        ("client_payments", {"status": "VERIFIED"}),
        ("client_refunds", {"status": "APPROVED"}),
        ("client_document_files", {"scan_status": "CLEAN", "scanned_at": "now"}),
        ("client_document_files", {"purpose": "INVOICE_PDF", "mime_type": "application/pdf"}),
        ("client_video_previews", {"status": "READY"}),
    ],
)
async def test_api_inserts_only_what_a_command_starts_with(
    app_db: asyncpg.Connection, seeded: dict[str, Any], table: str, fields: dict[str, Any]
) -> None:
    mine, user, verifier = _mine(seeded), seeded["user"], seeded["verifier"]
    if table == "client_rate_cards":
        row = _settings(mine["unit"], user, 3, status="DRAFT") | {
            "activated_by": user,
            "activated_at": "now",
            "step_up_at": "now",
        }
    elif table == "client_quotes":
        row = {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "kind": "BASE",
            "client_id": mine["client"],
            "status": "DRAFT",
            "created_by": user,
            "idempotency_key": f"key-{uuid.uuid4()}",
            "request_fingerprint": HASH,
            "created_at": "now",
            "updated_at": "now",
        }
    elif table == "client_invoices":
        row = _invoice(mine["unit"], mine, user, number="INV/2026/0003", kind="FINAL")
    elif table == "client_payments":
        row = _payment(
            mine["unit"],
            mine["invoice"],
            user,
            verified_by=verifier,
            verified_at="now",
            verify_step_up_at="now",
            bank_reference="MUTASI-9",
        )
    elif table == "client_refunds":
        row = _refund(
            mine["unit"], mine["project"], user, decided_by=verifier, decided_at="now", step_up_at="now"
        )
    elif table == "client_document_files":
        row = _file(mine["unit"], user, "PAYMENT_PROOF")
    else:
        row = {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "client_video_id": mine["video"],
            "asset_version_id": mine["render"],
            "storage_key": "client-previews/x.mp4",
            "sha256": HASH,
            "size_bytes": 10,
            "created_at": "now",
            "updated_at": "now",
        }
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, table, row | fields)


# --- the media worker and the agent worker


async def test_media_worker_scans_proofs_and_renders_previews(
    media_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    await admin_db.execute("DELETE FROM app.client_video_previews WHERE id = $1", mine["preview"])
    async with media_db.transaction():
        await _in_unit(media_db, mine["unit"])
        proof = await media_db.fetchrow(
            "SELECT id, purpose, storage_key, mime_type, sha256, size_bytes, scan_status "
            "FROM app.client_document_files WHERE id = $1",
            mine["proof"],
        )
        assert proof["scan_status"] == "SCANNING"
        await media_db.execute(
            "UPDATE app.client_document_files SET scan_status = 'INFECTED', scanned_at = now(), updated_at "
            "= now() "
            "WHERE id = $1",
            mine["proof"],
        )
        video = await media_db.fetchrow(
            "SELECT id, code, creative_project_id FROM app.client_project_videos WHERE creative_project_id "
            "= $1",
            mine["studio"],
        )
        assert video["code"] == "PNW-2026-0001-V01"
        preview = uuid.uuid4()
        await _insert(
            media_db,
            "client_video_previews",
            {
                "id": preview,
                "business_unit_id": mine["unit"],
                "client_video_id": video["id"],
                "asset_version_id": mine["render"],
                "status": "QUEUED",
                "created_at": "now",
                "updated_at": "now",
            },
        )
        await media_db.execute(
            "UPDATE app.client_video_previews SET status = 'READY', storage_key = $2, sha256 = $3, "
            "size_bytes = 100, "
            "updated_at = now() WHERE id = $1",
            preview,
            f"client-previews/{mine['unit']}/{preview}.mp4",
            HASH,
        )
        await _insert(
            media_db,
            "media_jobs",
            {
                "id": uuid.uuid4(),
                "kind": "RENDER_PREVIEW",
                "business_unit_id": mine["unit"],
                "target_id": preview,
                "status": "QUEUED",
                "run_after": "now",
                "max_attempts": 3,
                "created_at": "now",
                "updated_at": "now",
            },
        )
    async with media_db.transaction():  # a scanned proof stays scanned
        await _in_unit(media_db, mine["unit"])
        with pytest.raises(Denied):
            await media_db.execute(
                "UPDATE app.client_document_files SET scan_status = 'CLEAN' WHERE id = $1", mine["proof"]
            )


@pytest.mark.parametrize(
    "statement",
    [
        *(f"SELECT 1 FROM app.{table}" for table in (*MONEY_TABLES, "clients", "client_quotes")),
        "SELECT 1 FROM app.client_quote_versions",
        "SELECT title FROM app.client_project_videos",
        "SELECT uploaded_by FROM app.client_document_files",
        "SELECT 1 FROM app.client_document_contents",
        "UPDATE app.client_document_files SET purpose = 'QUOTE_PDF'",
        "UPDATE app.client_video_previews SET client_video_id = gen_random_uuid()",
        "DELETE FROM app.client_video_previews",
        "INSERT INTO app.client_document_files (id) VALUES (gen_random_uuid())",
    ],
)
async def test_media_worker_touches_nothing_else(
    media_db: asyncpg.Connection, seeded: dict[str, Any], statement: str
) -> None:
    async with media_db.transaction():
        await _in_unit(media_db, _mine(seeded)["unit"])
        with pytest.raises(Denied):
            await media_db.execute(statement)


async def test_media_jobs_name_a_target_for_the_new_kinds(admin_db: asyncpg.Connection) -> None:
    with pytest.raises(CheckFailed):
        await admin_db.execute(
            "INSERT INTO app.media_jobs (id, kind, status, run_after, max_attempts, created_at, updated_at) "
            "VALUES (gen_random_uuid(), 'SCAN_DOCUMENT', 'QUEUED', now(), 3, now(), now())"
        )
    with pytest.raises(CheckFailed):
        await admin_db.execute(
            "INSERT INTO app.media_jobs (id, kind, status, run_after, max_attempts, created_at, updated_at) "
            "VALUES (gen_random_uuid(), 'TRANSCODE', 'QUEUED', now(), 3, now(), now())"
        )


async def test_agent_worker_reads_the_snapshot_and_drafts(
    agent_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = _mine(seeded)
    async with agent_db.transaction():
        await _in_unit(agent_db, mine["unit"])
        link = await agent_db.fetchrow(
            "SELECT client_id, client_project_id FROM app.client_task_links WHERE task_id = $1", mine["task"]
        )
        assert (link["client_id"], link["client_project_id"]) == (mine["client"], mine["project"])
        assert (
            await agent_db.fetchval("SELECT display_name FROM app.clients WHERE id = $1", mine["client"])
            == "PT Kopi Nusantara"
        )
        project = await agent_db.fetchrow(
            "SELECT code, title, delivery_due, lifecycle, base_quote_id FROM app.client_projects WHERE id = "
            "$1",
            mine["project"],
        )
        assert project["code"] == "PNW-2026-0001"
        assert (
            await agent_db.fetchval(
                "SELECT v.scope FROM app.client_quotes q JOIN app.client_quote_versions v ON v.id = "
                "q.current_version_id "
                "WHERE q.id = $1",
                project["base_quote_id"],
            )
            == "Dua video 30 detik"
        )
        videos = await agent_db.fetch(
            "SELECT code, title, base_revision_allowance, creative_project_id FROM app.client_project_videos "
            "WHERE client_project_id = $1",
            mine["project"],
        )
        assert [v["code"] for v in videos] == ["PNW-2026-0001-V01"]
        codes = await agent_db.fetch(
            "SELECT i.code, i.name, i.kind, i.creates_video FROM app.client_rate_card_items i "
            "JOIN app.client_rate_cards c ON c.id = i.rate_card_id WHERE c.status = 'ACTIVE'"
        )
        assert [c["code"] for c in codes] == ["PAKET_1"]
        await _insert(
            agent_db,
            "client_agent_drafts",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "kind": "MESSAGE",
                "message_kind": "PROJECT_UPDATE",
                "client_project_id": mine["project"],
                "task_id": mine["task"],
                "created_by_run_id": mine["run"],
                "content": {"text": "Halo {{nama_klien}}"},
                "created_at": "now",
            },
        )


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT phone FROM app.clients",
        "SELECT email FROM app.clients",
        "SELECT billing_address FROM app.clients",
        "SELECT npwp FROM app.clients",
        "SELECT note FROM app.clients",
        "SELECT contract_total FROM app.client_projects",
        "SELECT cancel_reason FROM app.client_projects",
        "SELECT total FROM app.client_quote_versions",
        "SELECT dp_amount FROM app.client_quote_versions",
        "SELECT client_note FROM app.client_quote_versions",
        "SELECT unit_price FROM app.client_rate_card_items",
        "SELECT 1 FROM app.client_quote_lines",
        "SELECT 1 FROM app.client_document_profiles",
        "SELECT 1 FROM app.client_document_files",
        "SELECT 1 FROM app.client_document_contents",
        "SELECT 1 FROM app.client_overrides",
        "SELECT 1 FROM app.client_video_previews",
        "SELECT 1 FROM app.client_project_milestones",
        "SELECT content FROM app.client_agent_drafts",
        *(f"SELECT 1 FROM app.{table}" for table in MONEY_TABLES),
        "UPDATE app.clients SET display_name = 'x'",
        "UPDATE app.client_agent_drafts SET kind = 'INTAKE'",
        "DELETE FROM app.client_agent_drafts",
        "DELETE FROM app.client_task_links",
        "INSERT INTO app.client_task_links (task_id) VALUES (gen_random_uuid())",
    ],
)
async def test_agent_worker_cannot_read_contacts_or_money(
    agent_db: asyncpg.Connection, seeded: dict[str, Any], statement: str
) -> None:
    async with agent_db.transaction():
        await _in_unit(agent_db, _mine(seeded)["unit"])
        with pytest.raises(Denied):
            await agent_db.execute(statement)


# --- the Phase 2 columns


async def test_phase2_rows_record_client_requests_and_overrides(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    columns = await admin_db.fetch(
        "SELECT table_name, column_name, is_nullable, data_type FROM information_schema.columns "
        "WHERE table_schema = 'app' AND column_name IN ('client_requested', 'client_override_id') ORDER BY 1"
    )
    assert [tuple(c) for c in columns] == [
        ("delivery_links", "client_override_id", "YES", "uuid"),
        ("project_reopenings", "client_requested", "YES", "boolean"),
        ("review_decisions", "client_requested", "YES", "boolean"),
    ]
    mine, other = _mine(seeded), _other(seeded)
    with pytest.raises(ForeignKeyFailed):  # a link names an override of its own unit
        await admin_db.execute(
            "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
            "expires_at, "
            "max_downloads, created_by, created_at, client_override_id) VALUES (gen_random_uuid(), $1, $2, "
            "$3, "
            "decode(repeat('ab', 32), 'hex'), now() + interval '1 day', 1, $4, now(), $5)",
            mine["unit"],
            mine["studio"],
            mine["render"],
            seeded["user"],
            other["override"],
        )
