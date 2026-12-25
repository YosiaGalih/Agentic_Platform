"""A database transaction whose audit events are appended atomically, right before commit.

Appending last keeps the audit-chain advisory lock (held until commit) as short as possible, and
guarantees that a business change is never committed without its audit entry (fail closed).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.audit.service import AuditEvent, AuditWriter


class UnitOfWork:
    def __init__(self, session: AsyncSession, writer: AuditWriter) -> None:
        self.session = session
        self._writer = writer
        self._pending: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self._pending.append(event)

    async def record_independent(self, event: AuditEvent) -> None:
        """Append ``event`` now, in its own transaction: a refusal whose request transaction rolls back."""
        await self._writer.record_independent(event)

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Work that may be undone without the rest of the transaction; its audit events go with it."""
        kept = len(self._pending)
        try:
            async with self.session.begin_nested():
                yield
        except BaseException:
            del self._pending[kept:]
            raise

    async def commit(self) -> list[uuid.UUID]:
        ids = [await self._writer.record_in(self.session, event) for event in self._pending]
        self._pending.clear()
        await self.session.commit()
        return ids

    async def rollback(self) -> None:
        self._pending.clear()
        await self.session.rollback()
