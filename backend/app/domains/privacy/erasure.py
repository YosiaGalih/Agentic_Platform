"""Erasing a person (docs/phase-10/DESIGN.md section 4): in one transaction, and for good.

* The row stays, because orders and invoices refer to it, with a name that says what happened, no contact and
  no note. From then on no role can change it (trigger ``guard_erased_person``).
* What the system copied of the person goes with it: the free note on orders of the coffee shop; for a client
  (``app.erase_client_traces``) the drafts of the agent, what its runs were shown, answered and did, the
  notifications about them, and the audience of a studio brief.
* Titles of a client's projects and videos, here and in the studio, become their codes: they often hold the
  name, and nobody can change them afterwards.
* What people typed elsewhere and the documents of the bookkeeping stay; ``people.remains`` counts them, and
  ``people.places`` names the tasks, which somebody can still change.

The new name comes from the id, so an erasure that is repeated after a restore ends with the same row."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.privacy.people import PersonRow
from app.infrastructure.models import Client, KopiOrder

_CLIENT_TRACES = text("SELECT app.erase_client_traces(:client, :name)")


def erased_name(row: PersonRow) -> str:
    kind = "Klien" if isinstance(row, Client) else "Pelanggan"
    return f"{kind} dihapus {row.id.hex[-4:].upper()}"


async def erase_person(session: AsyncSession, row: PersonRow, *, by: uuid.UUID, now: datetime) -> None:
    """``row`` was locked and is not erased yet; the caller has checked who asks and that no work is open."""
    if row.status != "ARCHIVED":
        row.status, row.archived_by, row.archived_at = "ARCHIVED", by, now
    row.erased_by, row.erased_at = by, now
    row.updated_at, row.version = now, row.version + 1
    row.phone = None
    if isinstance(row, Client):
        old_name = row.display_name
        row.display_name = erased_name(row)
        row.contact_name = row.email = row.billing_address = row.npwp = row.note = None
        await session.flush()
        await session.execute(_CLIENT_TRACES, {"client": row.id, "name": old_name})
        return
    row.name = erased_name(row)
    await session.flush()
    await session.execute(
        update(KopiOrder)
        .where(KopiOrder.customer_id == row.id, KopiOrder.note.is_not(None))
        .values(note=None, updated_at=now, version=KopiOrder.version + 1)
        .execution_options(synchronize_session=False)
    )
