"""The PDFs the application makes (quotes, invoices, receipts), kept in PostgreSQL (docs/phase-4/DESIGN.md
section 7; IMPLEMENTATION_PLAN.md Task 5 ruling).

A PDF is rendered once from stored data and written with its SHA-256 and size in ``client_document_files``
and its bytes in ``client_document_contents``, in the transaction that issues the document: the API is not
on the storage network (ADR-012). The database refuses bytes that do not match the file row and any later
change to them.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.models import ClientDocumentContent, ClientDocumentFile


async def store_pdf(
    session: AsyncSession,
    *,
    business_unit_id: uuid.UUID,
    made_by: uuid.UUID,
    purpose: str,
    content: bytes,
    now: datetime,
) -> ClientDocumentFile:
    file = ClientDocumentFile(
        id=uuid.uuid4(),
        business_unit_id=business_unit_id,
        purpose=purpose,
        storage_key=None,
        mime_type="application/pdf",
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        scan_status="CLEAN",  # made here from stored data, never uploaded
        scanned_at=now,
        uploaded_by=made_by,
        idempotency_key=None,
        request_fingerprint=None,
        created_at=now,
        updated_at=now,
    )
    session.add(file)
    await session.flush()
    session.add(
        ClientDocumentContent(
            file_id=file.id, business_unit_id=business_unit_id, content=content, created_at=now
        )
    )
    await session.flush()
    return file


async def pdf_bytes(session: AsyncSession, file_id: uuid.UUID, business_unit_id: uuid.UUID) -> bytes | None:
    content: bytes | None = (
        await session.execute(
            select(ClientDocumentContent.content).where(
                ClientDocumentContent.file_id == file_id,
                ClientDocumentContent.business_unit_id == business_unit_id,
            )
        )
    ).scalar_one_or_none()
    return content


def pdf_filename(number: str, suffix: str = "") -> str:
    """``INV/2026/0001`` → ``INV-2026-0001.pdf``: numbers are made by the application, never typed."""
    return f"{number.replace('/', '-')}{suffix}.pdf"
