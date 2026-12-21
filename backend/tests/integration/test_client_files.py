"""``/api/v1/client-document-files`` (docs/phase-4/DESIGN.md sections 5.8 and 11; IMPLEMENTATION_PLAN.md
Task 12): proofs of payment, of withholding and of a client's acceptance, sent to the API as raw bytes (at
most 5 MiB, JPEG, PNG or PDF by their magic bytes), held privately until the media worker scans them, and
handed out only when clean, as a short signed attachment URL, to the uploader and to whoever verifies
payments."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any

import asyncpg
import httpx
import pytest
from app.infrastructure.storage import BUCKETS, content_disposition

from tests.conftest import Harness, HarnessFactory, SeedUser
from tests.support.assets import (
    all_audit_text,
    error_of,
    fetch_signed,
    field_errors,
    last_denial,
    signed_query,
)
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.storage import TestStorage

FILES = "/api/v1/client-document-files"
MIB = 1024 * 1024
PROOF_MAX = 5 * MIB


def pdf(size: int = 2048, *, extra: bytes = b"") -> bytes:
    head = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + extra
    return head + b"%" * (size - len(head))


def png(size: int = 2048) -> bytes:
    head = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    return head + b"\x00" * (size - len(head))


def jpeg(size: int = 2048) -> bytes:
    head = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
    return head + b"\x00" * (size - len(head))


async def post_file(
    http: httpx.AsyncClient,
    unit: uuid.UUID,
    data: bytes,
    *,
    purpose: str = "PAYMENT_PROOF",
    key: str | None = None,
    content_type: str = "application/octet-stream",
) -> httpx.Response:
    return await http.post(
        FILES,
        params={"business_unit_id": str(unit), "purpose": purpose},
        content=data,
        headers={"Content-Type": content_type, "Idempotency-Key": key or f"proof-{uuid.uuid4()}"},
    )


async def upload(who: Member, data: bytes, **options: Any) -> dict[str, Any]:
    response = await post_file(who.client, who.unit, data, **options)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def download_url(http: httpx.AsyncClient, file_id: str) -> httpx.Response:
    return await http.post(f"{FILES}/{file_id}/download-url")


async def stored(admin_db: asyncpg.Connection, file_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT f.*, u.content AS staged FROM app.client_document_files f "
        "LEFT JOIN app.client_document_uploads u ON u.file_id = f.id WHERE f.id = $1",
        uuid.UUID(file_id),
    )
    assert row is not None
    return row


async def scan_jobs(admin_db: asyncpg.Connection, file_id: str) -> list[tuple[str, str]]:
    rows = await admin_db.fetch(
        "SELECT kind, status FROM app.media_jobs WHERE target_id = $1", uuid.UUID(file_id)
    )
    return [(row["kind"], row["status"]) for row in rows]


async def file_count(admin_db: asyncpg.Connection) -> int:
    return int(
        await admin_db.fetchval(
            "SELECT count(*) FROM app.client_document_files WHERE storage_key IS NOT NULL"
        )
    )


async def make_clean(
    admin_db: asyncpg.Connection, test_storage: TestStorage, file_id: str, data: bytes
) -> None:
    """What the media worker does with a clean proof: the bytes in kbt-media, the row CLEAN, nothing
    staged."""
    row = await stored(admin_db, file_id)
    s3 = test_storage.s3(test_storage.media)
    await asyncio.to_thread(s3.put_object, Bucket=BUCKETS.media, Key=row["storage_key"], Body=data)
    await admin_db.execute("DELETE FROM app.client_document_uploads WHERE file_id = $1", row["id"])
    await admin_db.execute(
        "UPDATE app.client_document_files SET scan_status = 'CLEAN', scanned_at = now() WHERE id = $1",
        row["id"],
    )


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def other_sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales2", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")


# ---------------------------------------------------------------------- upload
async def test_sales_uploads_a_pdf_proof_that_waits_for_its_scan(
    sales: Member, admin_db: asyncpg.Connection
) -> None:
    data = pdf(4096)

    proof = await upload(sales, data)

    assert proof["business_unit_id"] == str(sales.unit)
    assert (proof["purpose"], proof["mime_type"], proof["scan_status"]) == (
        "PAYMENT_PROOF",
        "application/pdf",
        "SCANNING",
    )
    assert (proof["size_bytes"], proof["sha256"]) == (4096, hashlib.sha256(data).hexdigest())
    assert proof["uploaded_by"]["id"] == str(sales.user.id)
    assert proof["scanned_at"] is None
    row = await stored(admin_db, proof["id"])
    # Private, under a random key; the bytes wait in PostgreSQL until the media worker scans them.
    assert row["storage_key"] == f"client-documents/{sales.unit}/{proof['id']}"
    assert bytes(row["staged"]) == data
    assert await scan_jobs(admin_db, proof["id"]) == [("SCAN_DOCUMENT", "QUEUED")]
    assert await client_events(admin_db, "client_document_file", proof["id"], "client.document.uploaded") == [
        (
            "client.document.uploaded",
            sales.user.id,
            {
                "purpose": "PAYMENT_PROOF",
                "mime_type": "application/pdf",
                "size_bytes": 4096,
                "sha256": proof["sha256"],
            },
        )
    ]


@pytest.mark.parametrize(("data", "mime"), [(png(), "image/png"), (jpeg(), "image/jpeg")])
async def test_the_type_comes_from_the_bytes(sales: Member, data: bytes, mime: str) -> None:
    proof = await upload(sales, data)

    assert proof["mime_type"] == mime


@pytest.mark.parametrize(
    "data",
    [
        b"<!doctype html><html><body><script>alert(1)</script></body></html>" + b" " * 200,
        pdf(extra=b"<script>alert(1)</script>"),  # a PDF a browser would render as a page
        b"GIF89a" + b"\x00" * 200,
        ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*").encode(),
        b"PK\x03\x04" + b"\x00" * 200,
    ],
    ids=["html", "pdf-with-script", "gif", "eicar", "zip"],
)
async def test_a_file_that_is_not_a_jpeg_png_or_pdf_is_refused(
    sales: Member, admin_db: asyncpg.Connection, data: bytes
) -> None:
    response = await post_file(sales.client, sales.unit, data)

    assert error_of(response) == (415, "UNSUPPORTED_MEDIA_TYPE")
    assert await file_count(admin_db) == 0


async def test_the_body_is_raw_bytes(sales: Member) -> None:
    sent_as_json = await post_file(sales.client, sales.unit, pdf(), content_type="application/json")
    empty = await post_file(sales.client, sales.unit, b"")

    assert error_of(sent_as_json) == (415, "UNSUPPORTED_MEDIA_TYPE")
    assert error_of(empty) == (400, "VALIDATION_FAILED")
    assert field_errors(empty) == [("file", "required")]


async def test_five_mib_is_the_largest_proof_and_other_routes_keep_one(
    sales: Member, harness: Harness
) -> None:
    largest = await post_file(sales.client, sales.unit, pdf(PROOF_MAX))
    too_large = await post_file(sales.client, sales.unit, pdf(PROOF_MAX + 1))
    elsewhere = await sales.client.post(
        "/api/v1/client-quotes", content=b"x" * (harness.settings.max_request_body_bytes + 1)
    )

    assert largest.status_code == 201, largest.text
    assert largest.json()["size_bytes"] == PROOF_MAX
    assert error_of(too_large) == (413, "PAYLOAD_TOO_LARGE")
    assert error_of(elsewhere) == (413, "PAYLOAD_TOO_LARGE")


async def test_new_proofs_are_limited_per_person_and_hour(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    # Every proof is up to 5 MiB kept in PostgreSQL until its scan: one person cannot fill the database.
    harness = await make_harness(client_proof_uploads_per_user_per_hour=2)
    sales = await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")
    other = await member(harness, seed_user, business_units, "sales2", "sales_cs", "CLIENT_SERVICES")
    first = await upload(sales, pdf(), key="proof-quota-0001")
    await upload(sales, pdf(extra=b"2"), key="proof-quota-0002")

    limited = await post_file(sales.client, sales.unit, pdf(extra=b"3"), key="proof-quota-0003")
    assert error_of(limited) == (429, "RATE_LIMITED")
    assert 0 < int(limited.headers["Retry-After"]) <= 3600
    stored_count = await admin_db.fetchval(
        "SELECT count(*) FROM app.client_document_files WHERE uploaded_by = $1", sales.user.id
    )
    assert stored_count == 2
    # A retry of a stored file is not a new upload; another person has their own allowance.
    replay = await post_file(sales.client, sales.unit, pdf(), key="proof-quota-0001")
    assert replay.status_code == 201
    assert replay.json()["id"] == first["id"]
    assert (await post_file(other.client, other.unit, pdf(extra=b"4"))).status_code == 201


async def test_retrying_an_upload_returns_the_same_file(sales: Member, admin_db: asyncpg.Connection) -> None:
    data = pdf()

    first = await upload(sales, data, key="proof-retry-0001")
    again = await upload(sales, data, key="proof-retry-0001")
    other = await post_file(sales.client, sales.unit, png(), key="proof-retry-0001")

    assert again["id"] == first["id"]
    assert await file_count(admin_db) == 1
    assert await scan_jobs(admin_db, first["id"]) == [("SCAN_DOCUMENT", "QUEUED")]
    assert error_of(other) == (409, "IDEMPOTENCY_KEY_REUSED")


async def test_who_uploads_which_proof(
    sales: Member,
    finance: Member,
    owner: Member,
    creative: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    by_creative = await post_file(creative.client, creative.unit, pdf())
    assert error_of(by_creative) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.document.upload",
        "clients.payments.record",
    )
    into_client_unit = await post_file(outsider.client, sales.unit, pdf())
    assert error_of(into_client_unit) == (403, "SCOPE_DENIED")
    into_own_unit = await post_file(outsider.client, outsider.unit, pdf())
    assert error_of(into_own_unit) == (409, "NOT_A_CLIENT_UNIT")

    # A client's acceptance is recorded with the quote (clients.quotes.edit); Finance records payments only.
    acceptance_by_finance = await post_file(finance.client, finance.unit, pdf(), purpose="ACCEPTANCE_PROOF")
    assert error_of(acceptance_by_finance) == (403, "PERMISSION_DENIED")
    assert (await last_denial(admin_db, finance.user.id))[2] == "clients.quotes.edit"
    assert (await upload(sales, pdf(), purpose="ACCEPTANCE_PROOF"))["purpose"] == "ACCEPTANCE_PROOF"
    assert (await upload(finance, png(), purpose="WITHHOLDING_PROOF"))["purpose"] == "WITHHOLDING_PROOF"
    assert (await upload(owner, jpeg()))["purpose"] == "PAYMENT_PROOF"

    generated = await post_file(sales.client, sales.unit, pdf(), purpose="INVOICE_PDF")
    assert error_of(generated) == (400, "VALIDATION_FAILED")


# ---------------------------------------------------------------------- download
async def test_a_proof_is_handed_out_only_once_it_is_clean(
    sales: Member, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    data = pdf(3000)
    proof = await upload(sales, data)

    scanning = await download_url(sales.client, proof["id"])
    assert error_of(scanning) == (409, "PROOF_NOT_CLEAN")
    for status in ("INFECTED", "REJECTED"):
        refused = await upload(sales, pdf(1000 + len(status)))
        await admin_db.execute(
            "UPDATE app.client_document_files SET scan_status = $2, scanned_at = now() WHERE id = $1",
            uuid.UUID(refused["id"]),
            status,
        )
        assert error_of(await download_url(sales.client, refused["id"])) == (409, "PROOF_NOT_CLEAN")

    await make_clean(admin_db, test_storage, proof["id"], data)
    response = await download_url(sales.client, proof["id"])

    assert response.status_code == 200, response.text
    signed = response.json()
    assert signed["expires_in_seconds"] == 300
    assert signed_query(signed["url"])["X-Amz-Expires"] == "300"
    saved = await fetch_signed(test_storage, signed["url"])
    assert saved.status_code == 200
    assert saved.content == data
    assert saved.headers["content-type"] == "application/pdf"
    filename = f"PAYMENT_PROOF-{proof['id'][:8]}.pdf"
    assert saved.headers["content-disposition"] == content_disposition("attachment", filename)
    assert await client_events(
        admin_db, "client_document_file", proof["id"], "client.document.downloaded"
    ) == [("client.document.downloaded", sales.user.id, {"purpose": "PAYMENT_PROOF"})]
    assert signed_query(signed["url"])["X-Amz-Signature"] not in await all_audit_text(admin_db)


async def test_the_uploader_and_payment_verifiers_download_a_proof(
    sales: Member,
    other_sales: Member,
    finance: Member,
    owner: Member,
    creative: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    test_storage: TestStorage,
) -> None:
    data = png()
    proof = await upload(sales, data)
    await make_clean(admin_db, test_storage, proof["id"], data)

    for allowed in (sales, finance, owner):
        assert (await download_url(allowed.client, proof["id"])).status_code == 200

    by_other_sales = await download_url(other_sales.client, proof["id"])
    assert error_of(by_other_sales) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, other_sales.user.id) == (
        "permission_denied",
        "client.document.download_url",
        "clients.payments.verify",
    )
    assert error_of(await download_url(creative.client, proof["id"])) == (403, "PERMISSION_DENIED")
    assert error_of(await download_url(outsider.client, proof["id"])) == (404, "NOT_FOUND")
    assert error_of(await download_url(sales.client, str(uuid.uuid4()))) == (404, "NOT_FOUND")


async def test_a_generated_pdf_is_not_a_proof_to_download(
    sales: Member, admin_db: asyncpg.Connection
) -> None:
    pdf_id = uuid.uuid4()
    content = pdf()
    await admin_db.execute(
        "INSERT INTO app.client_document_files (id, business_unit_id, purpose, storage_key, mime_type, "
        "sha256, size_bytes, scan_status, scanned_at, uploaded_by, created_at, updated_at) VALUES ($1, $2, "
        "'INVOICE_PDF', NULL, 'application/pdf', $3, $4, 'CLEAN', now(), $5, now(), now())",
        pdf_id,
        sales.unit,
        hashlib.sha256(content).hexdigest(),
        len(content),
        sales.user.id,
    )

    assert error_of(await download_url(sales.client, str(pdf_id))) == (404, "NOT_FOUND")
