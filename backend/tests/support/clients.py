"""Helpers for the Client Video Services tests (docs/phase-4/DESIGN.md)."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
from app.domains.clients.numbering import jakarta_today
from app.domains.identity.sessions import SESSION_COOKIE
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import Harness, login
from tests.support.creative import Member

CLIENTS = "/api/v1/clients"
RATE_CARDS = "/api/v1/client-rate-cards"
PROFILES = "/api/v1/client-document-profiles"


def client_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "display_name": "PT Kopi Nusantara",
        "contact_name": "Rina",
        "phone": "+62 812-3456-7890",
        "email": "rina@kopinusantara.test",
        "billing_address": "Jl. Melati 1\nBandung",
        "npwp": "01.234.567.8-901.000",
        "note": "Suka warna hangat.",
    }
    body.update(overrides)
    return body


async def create_client(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(CLIENTS, json=client_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def package_item(code: str = "VIDEO_30S", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "kind": "PACKAGE",
        "name": "Video promosi 30 detik",
        "description": "Satu video 16:9, musik berlisensi.",
        "unit_price": "1500000",
        "unit": "PER_PACKAGE",
        "base_duration_s": 30,
        "revision_allowance": 2,
    }
    item.update(overrides)
    return item


def addon_item(code: str = "EXTRA_REVISION", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "kind": "ADDON",
        "name": "Revisi tambahan",
        "unit_price": "250000",
        "unit": "PER_REVISION",
    }
    item.update(overrides)
    return item


def rate_card_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "items": [
            package_item(),
            addon_item(),
            addon_item("FORMAT_9X16", name="Versi format 9:16", unit="PER_ITEM", creates_video=True),
        ],
    }
    body.update(overrides)
    return body


def card_content(**overrides: Any) -> dict[str, Any]:
    """A rate card's content without its unit: the body of a draft's replacement."""
    body = rate_card_body(uuid.uuid4(), **overrides)
    del body["business_unit_id"]
    return body


async def create_rate_card(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(RATE_CARDS, json=rate_card_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def profile_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "business_name": "KOPI BUKA TUTUP Creative",
        "address": "Jl. Braga 10\nBandung 40111",
        "phone": "022-1234567",
        "email": "halo@kbt.test",
        "npwp": "012345678901000",
        "bank_name": "Bank Contoh",
        "bank_account_number": "1234567890",
        "bank_account_holder": "KOPI BUKA TUTUP",
    }
    body.update(overrides)
    return body


async def create_profile(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(PROFILES, json=profile_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def stale(harness: Harness, who: Member) -> httpx.AsyncClient:
    """``who`` signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    http = harness.client()
    await login(harness, http, who.user, auth_age_seconds=20 * 60)
    return http


async def client_events(
    admin_db: asyncpg.Connection, resource_type: str, resource_id: uuid.UUID | str, *actions: str
) -> list[Any]:
    """A client record's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs WHERE resource_type = $1 "
        "AND resource_id = $2 AND action = ANY($3::text[]) ORDER BY seq",
        resource_type,
        str(resource_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]


async def audit_text(admin_db: asyncpg.Connection) -> str:
    """Every audit row's metadata and reason, as one string: what a reader of the audit log can see."""
    rows = await admin_db.fetch("SELECT action, reason_code, safe_metadata::text AS meta FROM app.audit_logs")
    return "\n".join(f"{row['action']} {row['reason_code']} {row['meta']}" for row in rows)


# ---------------------------------------------------------------------- quotes (Task 5)
QUOTES = "/api/v1/client-quotes"


async def activate_setting(http: httpx.AsyncClient, path: str, record: dict[str, Any]) -> dict[str, Any]:
    response = await http.post(
        f"{path}/{record['id']}/activate", json={"expected_version": record["version"]}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def ready_unit(owner: Member, *, profile: bool = True, **card: Any) -> dict[str, Any]:
    """The Owner publishes and activates a rate card (and a document profile): what quoting needs."""
    rate_card = await activate_setting(
        owner.client, RATE_CARDS, await create_rate_card(owner.client, owner.unit, **card)
    )
    if profile:
        await activate_setting(owner.client, PROFILES, await create_profile(owner.client, owner.unit))
    return rate_card


def quote_content(**overrides: Any) -> dict[str, Any]:
    """Two 30-second videos and one 9:16 version: 3,250,000 before a 10 % discount."""
    body: dict[str, Any] = {
        "title": "Video promosi kedai",
        "scope": "Dua video 16:9 dan satu versi 9:16.",
        "exclusions": "Sewa lokasi.",
        "client_note": "Terima kasih.",
        "discount_percent": 10,
        "delivery_due": "2099-01-31",
        "lines": [
            {"item_code": "VIDEO_30S", "quantity": 2},
            {"item_code": "FORMAT_9X16", "quantity": 1},
        ],
    }
    body.update(overrides)
    return body


async def create_quote(
    http: httpx.AsyncClient,
    *,
    client_id: str | None = None,
    project_id: str | None = None,
    key: str | None = None,
    **content: Any,
) -> dict[str, Any]:
    response = await post_quote(http, client_id=client_id, project_id=project_id, key=key, **content)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def post_quote(
    http: httpx.AsyncClient,
    *,
    client_id: str | None = None,
    project_id: str | None = None,
    key: str | None = None,
    **content: Any,
) -> httpx.Response:
    body: dict[str, Any] = {
        "kind": "BASE" if project_id is None else "ADDITIONAL",
        **quote_content(**content),
    }
    if client_id is not None:
        body["client_id"] = client_id
    if project_id is not None:
        body["client_project_id"] = project_id
    return await http.post(QUOTES, json=body, headers={"Idempotency-Key": key or f"quote-{uuid.uuid4()}"})


async def quote_action(
    http: httpx.AsyncClient, quote: dict[str, Any], action: str, **body: Any
) -> httpx.Response:
    headers = {}
    if action == "accept":
        headers["Idempotency-Key"] = body.pop("key", None) or f"accept-{uuid.uuid4()}"
    return await http.post(f"{QUOTES}/{quote['id']}/{action}", json=body, headers=headers)


async def submit_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(http, quote, "submit", expected_version=quote["version"])
    assert response.status_code == 200, response.text
    return dict(response.json())


async def approve_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(
        http, quote, "approve", payload_hash=quote["current_version"]["payload_hash"]
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def send_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(
        http, quote, "mark-sent", expected_version=quote["version"], channel="WHATSAPP"
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def acceptance(quote: dict[str, Any], on: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "version_no": quote["current_version"]["version_no"],
        "accepted_on": on,
        "channel": "WHATSAPP",
        "note": "Disetujui lewat WhatsApp.",
    }
    body.update(overrides)
    return body


async def sent_quote(sales: Member, owner: Member, client: dict[str, Any], **content: Any) -> dict[str, Any]:
    quote = await submit_quote(
        sales.client, await create_quote(sales.client, client_id=client["id"], **content)
    )
    return await send_quote(sales.client, await approve_quote(owner.client, quote))


async def accepted_project(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], **content: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A base quote accepted today: (the quote, its client project; three videos by default)."""
    quote = await sent_quote(sales, owner, client, **content)
    response = await quote_action(
        sales.client, quote, "accept", **acceptance(quote, str(jakarta_today(harness.clock)))
    )
    assert response.status_code == 200, response.text
    accepted = response.json()
    return accepted, accepted["project"]


async def accepted_additional(
    harness: Harness, sales: Member, owner: Member, project: dict[str, Any], lines: list[dict[str, Any]]
) -> dict[str, Any]:
    """An additional quote of ``project`` with ``lines``, accepted today."""
    quote = await create_quote(sales.client, project_id=project["id"], lines=lines)
    quote = await send_quote(
        sales.client, await approve_quote(owner.client, await submit_quote(sales.client, quote))
    )
    response = await quote_action(
        sales.client, quote, "accept", **acceptance(quote, str(jakarta_today(harness.clock)))
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


# ---------------------------------------------------------------------- projects and money (Task 7)
CLIENT_PROJECTS = "/api/v1/client-projects"


async def video_ids(admin_db: asyncpg.Connection, project_id: str) -> list[uuid.UUID]:
    rows = await admin_db.fetch(
        "SELECT id FROM app.client_project_videos WHERE client_project_id = $1 ORDER BY sequence",
        uuid.UUID(project_id),
    )
    return [row["id"] for row in rows]


async def quote_amounts(admin_db: asyncpg.Connection, quote_id: str) -> dict[str, Decimal]:
    """The accepted version's total, DP and final amounts."""
    row = await admin_db.fetchrow(
        "SELECT v.total, v.dp_amount, v.final_amount FROM app.client_quotes q "
        "JOIN app.client_quote_versions v ON v.id = q.current_version_id WHERE q.id = $1",
        uuid.UUID(quote_id),
    )
    assert row is not None
    return {"total": row["total"], "dp": row["dp_amount"], "final": row["final_amount"]}


async def seed_invoice(
    admin_db: asyncpg.Connection,
    quote_id: str,
    *,
    kind: str,
    amount: Decimal | str,
    issued_by: uuid.UUID,
    state: str = "ISSUED",
    due_on: date | None = None,
) -> uuid.UUID:
    """An invoice of ``quote_id``'s project as Task 11 will issue it (number, PDF file row), inserted
    directly: ``state`` ISSUED, VOID (with its reason and step-up) or CLOSED. ``due_on`` (default today)
    is fixed at insert, as the guard trigger keeps an issued invoice's dates; it is issued 14 days before."""
    quote = await admin_db.fetchrow(
        "SELECT q.business_unit_id, q.current_version_id, v.profile_id, COALESCE(q.client_project_id, "
        "(SELECT p.id FROM app.client_projects p WHERE p.base_quote_id = q.id)) AS client_project_id "
        "FROM app.client_quotes q JOIN app.client_quote_versions v ON v.id = q.current_version_id "
        "WHERE q.id = $1",
        uuid.UUID(quote_id),
    )
    assert quote is not None
    assert quote["client_project_id"] is not None
    unit = quote["business_unit_id"]
    invoice_id, file_id = uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.client_document_files (id, business_unit_id, purpose, mime_type, sha256, "
        "size_bytes, scan_status, scanned_at, uploaded_by, created_at, updated_at) "
        "VALUES ($1, $2, 'INVOICE_PDF', 'application/pdf', $3, 1000, 'CLEAN', now(), $4, now(), now())",
        file_id,
        unit,
        hashlib.sha256(file_id.bytes).hexdigest(),
        issued_by,
    )
    count = await admin_db.fetchval(
        "SELECT count(*) FROM app.client_invoices WHERE business_unit_id = $1", unit
    )
    voided, now = state == "VOID", datetime.now(UTC)
    await admin_db.execute(
        "INSERT INTO app.client_invoices (id, business_unit_id, number, kind, client_project_id, quote_id, "
        "quote_version_id, amount, currency_code, issued_on, due_on, state, profile_id, pdf_file_id, "
        "issued_by, issued_at, voided_by, voided_at, void_reason, void_step_up_at, closed_at, "
        "idempotency_key, request_fingerprint, updated_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'IDR', COALESCE($19::date - 14, current_date), "
        "COALESCE($19::date, current_date), $9, $10, $11, $12, now(), $13, $14, $15, $14, $16, $17, $18, "
        "now())",
        invoice_id,
        unit,
        f"INV/2026/{count + 1:04d}",
        kind,
        quote["client_project_id"],
        uuid.UUID(quote_id),
        quote["current_version_id"],
        Decimal(amount),
        state,
        quote["profile_id"],
        file_id,
        issued_by,
        issued_by if voided else None,
        None if not voided else now,
        "Salah nominal" if voided else None,
        None if state != "CLOSED" else now,
        f"invoice-{invoice_id}",
        hashlib.sha256(invoice_id.bytes).hexdigest(),
        due_on,
    )
    return invoice_id


async def seed_payment(
    admin_db: asyncpg.Connection,
    invoice_id: uuid.UUID,
    *,
    cash: Decimal | str,
    withholding: Decimal | str = "0",
    status: str = "VERIFIED",
    recorded_by: uuid.UUID,
    verified_by: uuid.UUID | None = None,
    received_on: date | None = None,
    withholding_ref: str | None = None,
) -> uuid.UUID:
    """A payment as Task 12 will record it, inserted directly: PENDING_VERIFICATION, VERIFIED (by
    ``verified_by``, with a bank reference), REJECTED or REVERSED (verified first). ``received_on`` defaults
    to today; ``withholding_ref`` is the bukti potong number, added by the checker."""
    unit = await admin_db.fetchval(
        "SELECT business_unit_id FROM app.client_invoices WHERE id = $1", invoice_id
    )
    payment_id = uuid.uuid4()
    verified, now = status in ("VERIFIED", "REVERSED"), datetime.now(UTC)
    checker = verified_by or recorded_by
    await admin_db.execute(
        "INSERT INTO app.client_payments (id, business_unit_id, invoice_id, cash_amount, withholding_amount, "
        "currency_code, received_on, method, status, recorded_by, recorded_at, verified_by, verified_at, "
        "verify_step_up_at, bank_reference, rejected_by, rejected_at, reject_reason, reversed_by, "
        "reversed_at, reverse_reason, reverse_step_up_at, idempotency_key, request_fingerprint, updated_at, "
        "withholding_ref, withholding_ref_added_by, withholding_ref_added_at) "
        "VALUES ($1, $2, $3, $4, $5, 'IDR', COALESCE($19::date, current_date), 'BANK_TRANSFER', $6, $7, "
        "now(), $8, $9, $9, $10, $11, $12, $13, $14, $15, $16, $15, $17, $18, now(), "
        "$20::varchar, CASE WHEN $20::varchar IS NULL THEN NULL ELSE $21::uuid END, "
        "CASE WHEN $20::varchar IS NULL THEN NULL ELSE now() END)",
        payment_id,
        unit,
        invoice_id,
        Decimal(cash),
        Decimal(withholding),
        status,
        recorded_by,
        checker if verified else None,
        now if verified else None,
        f"TRF-{payment_id.hex[:12]}" if verified else None,
        checker if status == "REJECTED" else None,
        now if status == "REJECTED" else None,
        "Bukti tidak cocok" if status == "REJECTED" else None,
        checker if status == "REVERSED" else None,
        now if status == "REVERSED" else None,
        "Dana ditarik bank" if status == "REVERSED" else None,
        f"payment-{payment_id}",
        hashlib.sha256(payment_id.bytes).hexdigest(),
        received_on,
        withholding_ref,
        checker,
    )
    return payment_id


async def seed_refund(
    admin_db: asyncpg.Connection,
    client_project_id: str | uuid.UUID,
    *,
    amount: Decimal | str,
    status: str,
    requested_by: uuid.UUID,
    decided_by: uuid.UUID,
    paid_on: date | None = None,
) -> uuid.UUID:
    """A refund as Task 13 records it, inserted directly: REQUESTED, APPROVED, REJECTED, COMPLETED (paid on
    ``paid_on``) or CANCELLED."""
    project_id = uuid.UUID(str(client_project_id))
    unit = await admin_db.fetchval(
        "SELECT business_unit_id FROM app.client_projects WHERE id = $1", project_id
    )
    refund_id, now = uuid.uuid4(), datetime.now(UTC)
    decided, completed = status != "REQUESTED", status == "COMPLETED"
    await admin_db.execute(
        "INSERT INTO app.client_refunds (id, business_unit_id, client_project_id, amount, currency_code, "
        "reason, status, requested_by, requested_at, decided_by, decided_at, step_up_at, reject_reason, "
        "completed_by, completed_at, paid_on, bank_reference, cancelled_by, cancelled_at, cancel_reason, "
        "idempotency_key, request_fingerprint, updated_at) "
        "VALUES ($1, $2, $3, $4, 'IDR', 'DP dikembalikan', $5, $6, now(), $7, $8, $8, $9, $10, $11, $12, "
        "$13, $14, $15, $16, $17, $18, now())",
        refund_id,
        unit,
        project_id,
        Decimal(amount),
        status,
        requested_by,
        decided_by if decided else None,
        now if decided else None,
        "Tidak disetujui" if status == "REJECTED" else None,
        decided_by if completed else None,
        now if completed else None,
        (paid_on or now.date()) if completed else None,
        f"RF-{refund_id.hex[:12]}" if completed else None,
        decided_by if status == "CANCELLED" else None,
        now if status == "CANCELLED" else None,
        "Transfer batal" if status == "CANCELLED" else None,
        f"refund-{refund_id}",
        hashlib.sha256(refund_id.bytes).hexdigest(),
    )
    return refund_id


@asynccontextmanager
async def unit_session(harness: Harness, who: Member) -> AsyncIterator[AsyncSession]:
    """A database session of the API as ``who``'s request would get it (RLS context included)."""
    token = who.client.cookies.get(SESSION_COOKIE)
    assert token
    async with harness.services.database.session() as db:
        principal = await harness.services.sessions.resolve(db, token)
        await db.commit()
    async with harness.services.database.session(principal.rls_context()) as session:
        yield session
