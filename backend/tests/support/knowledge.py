"""Documents of the Knowledge Base for the tests, written straight into the database."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import asyncpg

from tests.support.video import DAY, insert_row

IN_FORCE_FROM = date(2026, 12, 1)
TITLE = "Cara menyeduh kopi susu"
HEADING = "Takaran"
TEXT = "Satu gelas memakai dua takar bubuk dan susu dingin."
BODY = f"# {HEADING}\n{TEXT}"


async def insert_document(
    conn: asyncpg.Connection, unit: uuid.UUID | None, person: uuid.UUID, **values: Any
) -> uuid.UUID:
    document = uuid.uuid4()
    row = {"id": document, "business_unit_id": unit, "kind": "SOP", "created_by": person, "created_at": DAY}
    await insert_row(conn, "knowledge_documents", row | values)
    return document


async def insert_version(
    conn: asyncpg.Connection,
    unit: uuid.UUID | None,
    person: uuid.UUID,
    document: uuid.UUID,
    **values: Any,
) -> uuid.UUID:
    """A draft, as every version starts. It goes on counting where the document is."""
    version = uuid.uuid4()
    newest = await conn.fetchval(
        "SELECT coalesce(max(revision), 0) FROM app.knowledge_versions WHERE document_id = $1", document
    )
    row = {
        "id": version,
        "document_id": document,
        "business_unit_id": unit,
        "version_number": 1,
        "status": "DRAFT",
        "title": TITLE,
        "body": BODY,
        "source": None,
        "effective_from": IN_FORCE_FROM,
        "written_by": person,
        "written_at": DAY,
        "revision": newest + 1,
        "created_at": DAY,
    }
    await insert_row(conn, "knowledge_versions", row | values)
    return version


async def move(conn: asyncpg.Connection, version: uuid.UUID, status: str | None = None, **values: Any) -> str:
    """One step of a version, with its revision."""
    if status is not None:
        values["status"] = status
    sets = ", ".join(f"{column} = ${n}" for n, column in enumerate(values, start=2))
    done: str = await conn.execute(
        f"UPDATE app.knowledge_versions SET revision = revision + 1, {sets} WHERE id = $1",
        version,
        *values.values(),
    )
    return done


async def submit(conn: asyncpg.Connection, version: uuid.UUID, person: uuid.UUID) -> None:
    await move(
        conn,
        version,
        "WAITING",
        submitted_by=person,
        submitted_at=DAY,
        returned_by=None,
        returned_at=None,
        returned_reason=None,
    )


async def insert_section(
    conn: asyncpg.Connection,
    unit: uuid.UUID | None,
    document: uuid.UUID,
    version: uuid.UUID,
    **values: Any,
) -> None:
    row = {
        "id": uuid.uuid4(),
        "document_id": document,
        "version_id": version,
        "business_unit_id": unit,
        "position": 1,
        "title": TITLE,
        "heading": HEADING,
        "text": TEXT,
    }
    await insert_row(conn, "knowledge_sections", row | values)


def decision(person: uuid.UUID, *, own: bool = False) -> dict[str, Any]:
    return {"decided_by": person, "decided_at": DAY, "step_up_at": DAY, "own_request": own}


async def insert_approved(
    conn: asyncpg.Connection,
    unit: uuid.UUID | None,
    writer: uuid.UUID,
    approver: uuid.UUID,
    *,
    document: uuid.UUID | None = None,
    kind: str = "SOP",
    sections: list[tuple[str, str]] | None = None,
    **values: Any,
) -> tuple[uuid.UUID, uuid.UUID]:
    """A version in force from ``IN_FORCE_FROM``: the document and the version."""
    parts = sections or [(HEADING, TEXT)]
    if document is None:
        document = await insert_document(conn, unit, writer, kind=kind)
    body = "\n\n".join(f"# {heading}\n{text}" if heading else text for heading, text in parts)
    version = await insert_version(conn, unit, writer, document, **({"body": body} | values))
    await submit(conn, version, writer)
    for position, (heading, text) in enumerate(parts, start=1):
        await insert_section(
            conn,
            unit,
            document,
            version,
            position=position,
            title=values.get("title", TITLE),
            heading=heading,
            text=text,
        )
    await move(conn, version, "APPROVED", **decision(approver, own=approver == writer))
    return document, version
