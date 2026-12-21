"""SCAN_DOCUMENT jobs in the media worker (docs/phase-4/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task
12): a proof sent to the API waits, SCANNING, with its bytes staged in PostgreSQL; the worker scans them with
clamd and stores a clean proof in ``kbt-media`` under the file's key, an infected one nowhere. Whatever the
verdict, the staged bytes are removed. A scanner that cannot be reached delays the scan (the proof stays
SCANNING and is never handed out); a job that dies, or a proof no job will scan, ends REJECTED. Scanning needs
clamd only, so a proof is scanned while the sandbox is down."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.core.clock import OffsetClock
from app.domains.media.context import MediaContext
from app.domains.media.documents import DocumentOutcome, DocumentScanner
from app.domains.media.errors import LeaseLost
from app.domains.media.jobs import MAX_ATTEMPTS, ClaimedMediaJob, MediaJobKind, claim_media_job
from app.domains.media.scanner import ScanKind, ScanVerdict
from app.infrastructure.storage import BUCKETS
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support.assets import fetch_signed
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.media import QUARANTINE_MARKER, Factory, closed_port, read_object
from tests.support.storage import TestStorage

FILES = "/api/v1/client-document-files"
EICAR = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*").encode()


def pdf(size: int = 2048, *, extra: bytes = b"") -> bytes:
    head = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + extra
    return head + b"%" * (size - len(head))


def png_with_marker() -> bytes:
    """A PNG by its magic bytes that the test clamd detects (tests/fixtures/clamav/kbt-test.ndb)."""
    head = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    return head + b"\x00" * 64 + QUARANTINE_MARKER + b"\x00" * 64


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


async def upload(who: Member, data: bytes, purpose: str = "PAYMENT_PROOF") -> uuid.UUID:
    response = await who.client.post(
        FILES,
        params={"business_unit_id": str(who.unit), "purpose": purpose},
        content=data,
        headers={"Content-Type": "application/octet-stream", "Idempotency-Key": f"proof-{uuid.uuid4()}"},
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


async def file_row(admin_db: asyncpg.Connection, file_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT f.*, EXISTS (SELECT 1 FROM app.client_document_uploads u WHERE u.file_id = f.id) AS staged "
        "FROM app.client_document_files f WHERE f.id = $1",
        file_id,
    )
    assert row is not None
    return row


async def job_row(admin_db: asyncpg.Connection, file_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT * FROM app.media_jobs WHERE kind = 'SCAN_DOCUMENT' AND target_id = $1", file_id
    )
    assert row is not None
    return row


async def scanned_events(admin_db: asyncpg.Connection, file_id: uuid.UUID) -> list[Any]:
    return await client_events(admin_db, "client_document_file", file_id, "client.document.scanned")


async def stored_object(storage: TestStorage, key: str) -> bytes | None:
    return await asyncio.to_thread(read_object, storage, BUCKETS.media, key)


async def claim(ctx: MediaContext) -> ClaimedMediaJob:
    """The next SCAN_DOCUMENT job, claimed without the readiness check of ``MediaWorker.claim``."""
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.SCAN_DOCUMENT,),
        )
        await session.commit()
    assert job is not None
    return job


@dataclasses.dataclass
class ClamdStandIn:
    """The worker's clamd client with ``scan`` replaced: ``ping`` and ``version`` go to the real clamd."""

    real: Any
    verdict: ScanVerdict | None = None
    error: Exception | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    async def scan(self, source: Any, *, max_bytes: int) -> ScanVerdict:
        if self.error is not None:
            raise self.error
        assert self.verdict is not None
        return self.verdict


def stand_in(ctx: MediaContext, **changes: Any) -> MediaContext:
    return dataclasses.replace(ctx, clamd=ClamdStandIn(ctx.clamd, **changes))  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------------- verdicts
async def test_a_clean_proof_is_stored_privately_and_marked_clean(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    data = pdf(4096)
    file_id = await upload(sales, data)

    assert await MediaWorker(make_context()).run_once()

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("CLEAN", False)
    assert row["scanned_at"] is not None
    assert (await job_row(admin_db, file_id))["status"] == "DONE"
    assert await stored_object(test_storage, row["storage_key"]) == data
    assert await scanned_events(admin_db, file_id) == [
        ("client.document.scanned", None, {"purpose": "PAYMENT_PROOF", "scan_status": "CLEAN"})
    ]


async def test_an_infected_proof_is_kept_nowhere(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    file_id = await upload(sales, png_with_marker(), purpose="ACCEPTANCE_PROOF")

    assert await MediaWorker(make_context()).run_once()

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("INFECTED", False)
    assert await stored_object(test_storage, row["storage_key"]) is None
    [(action, actor, metadata)] = await scanned_events(admin_db, file_id)
    assert (action, actor, metadata["scan_status"], metadata["purpose"]) == (
        "client.document.scanned",
        None,
        "INFECTED",
        "ACCEPTANCE_PROOF",
    )
    assert metadata["signature"]  # clamd's name for what it found


async def test_eicar_is_infected(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    """The stock signatures match EICAR as a whole file, which the API refuses as no JPEG, PNG or PDF (415):
    the bytes are staged here as if a check before the scan had let them through."""
    file_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.client_document_files (id, business_unit_id, purpose, storage_key, mime_type, "
        "sha256, size_bytes, scan_status, uploaded_by, created_at, updated_at) VALUES ($1, $2, "
        "'PAYMENT_PROOF', $3, 'application/pdf', $4, $5, 'SCANNING', $6, now(), now())",
        file_id,
        sales.unit,
        f"client-documents/{sales.unit}/{file_id}",
        hashlib.sha256(EICAR).hexdigest(),
        len(EICAR),
        sales.user.id,
    )
    await admin_db.execute(
        "INSERT INTO app.client_document_uploads (file_id, business_unit_id, content, created_at) "
        "VALUES ($1, $2, $3, now())",
        file_id,
        sales.unit,
        EICAR,
    )
    await admin_db.execute(
        "INSERT INTO app.media_jobs (id, kind, business_unit_id, target_id, status, run_after, max_attempts, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'SCAN_DOCUMENT', $1, $2, 'QUEUED', now(), 3, "
        "now(), now())",
        sales.unit,
        file_id,
    )

    assert await MediaWorker(make_context()).run_once()

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("INFECTED", False)
    assert await stored_object(test_storage, row["storage_key"]) is None


async def test_a_proof_beyond_what_the_scanner_reads_is_rejected(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    file_id = await upload(sales, pdf())
    ctx = stand_in(make_context(), verdict=ScanVerdict(ScanKind.LIMIT_EXCEEDED))

    assert await MediaWorker(ctx).run_once()

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("REJECTED", False)
    assert await stored_object(test_storage, row["storage_key"]) is None
    [(_, _, metadata)] = await scanned_events(admin_db, file_id)
    assert (metadata["scan_status"], metadata["code"]) == ("REJECTED", "SCAN_LIMIT_EXCEEDED")


# ------------------------------------------------------------------------------------------- readiness
async def test_while_clamd_is_down_no_proof_is_claimed(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    file_id = await upload(sales, pdf())

    assert not await MediaWorker(make_context(clamd_port=closed_port())).run_once()

    assert (await job_row(admin_db, file_id))["status"] == "QUEUED"
    assert (await file_row(admin_db, file_id))["scan_status"] == "SCANNING"


async def test_a_proof_is_scanned_while_the_sandbox_is_down(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, tmp_path: Any
) -> None:
    file_id = await upload(sales, pdf())
    (tmp_path / "jobs").mkdir()  # a spool without the sandbox's heartbeat

    assert await MediaWorker(make_context(media_spool_dir=str(tmp_path))).run_once()

    assert (await file_row(admin_db, file_id))["scan_status"] == "CLEAN"


# ------------------------------------------------------------------------------------------- failures
async def test_a_scanner_failure_is_retried_and_rejects_the_proof_after_the_last_attempt(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection, test_storage: TestStorage
) -> None:
    file_id = await upload(sales, pdf())
    ctx = make_context(clamd_port=closed_port())
    worker = MediaWorker(ctx)
    assert isinstance(ctx.clock, OffsetClock)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        await worker.process(await claim(ctx))
        job = await job_row(admin_db, file_id)
        assert (job["attempts"], job["last_error_code"]) == (attempt, "CLAMD_UNAVAILABLE")
        if attempt < MAX_ATTEMPTS:
            assert job["status"] == "QUEUED"
            row = await file_row(admin_db, file_id)
            assert (row["scan_status"], row["staged"]) == ("SCANNING", True)  # nothing decided meanwhile
            ctx.clock.advance(timedelta(hours=1))

    assert (await job_row(admin_db, file_id))["status"] == "DEAD"
    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("REJECTED", False)
    assert await stored_object(test_storage, row["storage_key"]) is None
    [(_, _, metadata)] = await scanned_events(admin_db, file_id)
    assert (metadata["scan_status"], metadata["code"]) == ("REJECTED", "SCAN_UNAVAILABLE")


async def test_stale_signatures_never_pass_a_proof_in_a_hardened_environment(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    file_id = await upload(sales, pdf())
    ctx = make_context(app_env="staging", clamav_max_signature_age_days=7)
    assert isinstance(ctx.clock, OffsetClock)
    ctx.clock.advance(timedelta(days=60))

    await MediaWorker(ctx).process(await claim(ctx))

    job = await job_row(admin_db, file_id)
    assert (job["status"], job["last_error_code"]) == ("QUEUED", "CLAMAV_SIGNATURES_STALE")
    assert (await file_row(admin_db, file_id))["scan_status"] == "SCANNING"


async def test_a_bug_buries_the_job_and_rejects_the_proof(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    file_id = await upload(sales, pdf())

    assert await MediaWorker(stand_in(make_context(), error=ValueError("a bug"))).run_once()

    job = await job_row(admin_db, file_id)
    assert (job["status"], job["last_error_code"]) == ("DEAD", "VALUE_ERROR")
    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("REJECTED", False)
    [(_, _, metadata)] = await scanned_events(admin_db, file_id)
    assert metadata["code"] == "SCAN_ERROR"


async def test_the_reclaim_rejects_a_proof_no_job_will_scan(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    dead = await upload(sales, pdf(3000))
    waiting = await upload(sales, pdf(3001))
    # The job died and the rejection that should have followed did not happen (the worker stopped).
    await admin_db.execute(
        "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = 'CLAMD_UNAVAILABLE' "
        "WHERE target_id = $1",
        dead,
    )

    await MediaWorker(make_context()).reclaim()

    row = await file_row(admin_db, dead)
    assert (row["scan_status"], row["staged"]) == ("REJECTED", False)
    assert (await file_row(admin_db, waiting))["scan_status"] == "SCANNING"  # its job will scan it
    assert await DocumentScanner(make_context()).stranded() == []


async def test_a_claim_that_lost_its_lease_writes_nothing(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    file_id = await upload(sales, pdf())
    ctx = make_context()
    job = await claim(ctx)
    # Another worker reclaimed the job meanwhile.
    await admin_db.execute("UPDATE app.media_jobs SET lease_token = gen_random_uuid() WHERE id = $1", job.id)

    with pytest.raises(LeaseLost):
        await DocumentScanner(ctx).handle(job)

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("SCANNING", True)
    assert await scanned_events(admin_db, file_id) == []


async def test_a_proof_already_scanned_is_skipped(
    sales: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    file_id = await upload(sales, pdf())
    await admin_db.execute(
        "UPDATE app.client_document_files SET scan_status = 'REJECTED', scanned_at = now() WHERE id = $1",
        file_id,
    )
    ctx = make_context()

    assert await DocumentScanner(ctx).handle(await claim(ctx)) is DocumentOutcome.SKIPPED

    row = await file_row(admin_db, file_id)
    assert (row["scan_status"], row["staged"]) == ("REJECTED", False)  # its bytes are of no more use
    assert (await job_row(admin_db, file_id))["status"] == "DONE"
    assert not await DocumentScanner(ctx).fail(
        business_unit_id=sales.unit, file_id=file_id, code="SCAN_ERROR"
    )


async def test_the_scanned_proof_is_served_to_its_uploader(
    sales: Member, make_context: Factory, test_storage: TestStorage
) -> None:
    """End to end: uploaded, scanned by the worker, then handed out as a signed attachment URL."""
    data = pdf(5000)
    file_id = await upload(sales, data)
    assert await MediaWorker(make_context()).run_once()

    response = await sales.client.post(f"{FILES}/{file_id}/download-url")

    assert response.status_code == 200, response.text
    saved = await fetch_signed(test_storage, response.json()["url"])
    assert (saved.status_code, saved.content) == (200, data)
