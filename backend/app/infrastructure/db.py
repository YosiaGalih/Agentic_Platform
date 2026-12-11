"""Database access with row-level-security context.

Every transaction opened through :class:`Database` gets the PostgreSQL settings
``app.business_unit_ids`` and ``app.user_id`` applied *inside* the transaction (``set_config(...,
true)``), so they can never leak to another request through the connection pool. A session without
an RLS context gets an empty business-unit list: RLS-protected tables then return no rows (fail
closed).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, SessionTransaction

RLS_INFO_KEY = "kbt_rls_context"

_SET_CONTEXT_SQL = text(
    "SELECT set_config('app.business_unit_ids', :bu_ids, true), set_config('app.user_id', :user_id, true)"
)


@dataclass(frozen=True)
class RlsContext:
    user_id: uuid.UUID | None
    business_unit_ids: frozenset[uuid.UUID]

    def as_settings(self) -> dict[str, str]:
        ids = ",".join(str(bu) for bu in sorted(self.business_unit_ids, key=str))
        return {"bu_ids": "{" + ids + "}", "user_id": str(self.user_id) if self.user_id else ""}


_EMPTY_CONTEXT = {"bu_ids": "{}", "user_id": ""}


@event.listens_for(Session, "after_begin")
def _apply_rls_context(session: Session, _transaction: SessionTransaction, connection: Connection) -> None:
    context = session.info.get(RLS_INFO_KEY)
    params = context.as_settings() if isinstance(context, RlsContext) else _EMPTY_CONTEXT
    connection.execute(_SET_CONTEXT_SQL, params)


class Database:
    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 10,
        max_overflow: int = 5,
        statement_timeout_ms: int = 15_000,
        application_name: str = "kbt-api",
    ) -> None:
        self.engine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args={
                "server_settings": {
                    "application_name": application_name,
                    "statement_timeout": str(statement_timeout_ms),
                    "idle_in_transaction_session_timeout": "30000",
                },
            },
        )
        self._sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def session(self, rls: RlsContext | None = None) -> AsyncIterator[AsyncSession]:
        """Yield a session; uncommitted work is rolled back when the block exits."""
        info: dict[str, Any] = {RLS_INFO_KEY: rls} if rls is not None else {}
        session = self._sessionmaker(info=info)
        try:
            yield session
        finally:
            await session.close()

    async def ping(self) -> bool:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True

    async def dispose(self) -> None:
        await self.engine.dispose()
