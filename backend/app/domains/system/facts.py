"""What the checks are made from, read from the database as it is now. Every process that asks has the same
rights to it: the API (the page) and the scheduler (the notices). Jobs and refusals come as numbers from two
functions of migration 0019, because the scheduler reads neither."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.domains.agents import budget
from app.domains.system.checks import REFUSED_WITHIN, MediaFacts, QueueFacts, RecordFacts, SystemFacts
from app.infrastructure.models import (
    AgentControl,
    SchedulerHeartbeat,
    ServiceHeartbeat,
    SystemRecord,
    WorkerHeartbeat,
)

MEDIA_WORKER = "MEDIA_WORKER"


class RecordKind(StrEnum):
    BACKUP_DATABASE = "BACKUP_DATABASE"
    BACKUP_STORAGE = "BACKUP_STORAGE"
    RESTORE_DRILL = "RESTORE_DRILL"
    AUDIT_CHAIN = "AUDIT_CHAIN"
    KOPI_STOCK = "KOPI_STOCK"


async def load_facts(
    session: AsyncSession, settings: BaseAppSettings, *, now: datetime, login_simulated: bool | None = None
) -> SystemFacts:
    queues = {row.queue: row for row in await session.execute(_QUEUES, {"at": now})}
    records = await newest_records(session)
    return SystemFacts(
        now=now,
        ai_worker_seen=(await session.execute(select(func.max(WorkerHeartbeat.last_seen_at)))).scalar_one(),
        ai_paused=bool(
            (await session.execute(select(func.bool_or(AgentControl.all_runs_paused)))).scalar_one()
        ),
        scheduler_seen=(
            await session.execute(select(func.max(SchedulerHeartbeat.last_seen_at)))
        ).scalar_one(),
        media=await _media(session),
        ai_queue=_queue(queues["AI"]),
        media_queue=_queue(queues["MEDIA"]),
        disk_free=free_disk(),
        backup_database=_at(records, RecordKind.BACKUP_DATABASE),
        backup_storage=_at(records, RecordKind.BACKUP_STORAGE),
        restore_drill=_at(records, RecordKind.RESTORE_DRILL),
        audit_chain=_checked(records, RecordKind.AUDIT_CHAIN),
        kopi_stock=_checked(records, RecordKind.KOPI_STOCK),
        ai_spent=await budget.day_spend(
            session, now=now, offset_minutes=settings.agent_budget_utc_offset_minutes
        ),
        ai_limit=Decimal(settings.agent_daily_budget_usd),
        refusals=(await session.execute(_REFUSALS, {"since": now - REFUSED_WITHIN})).scalar_one(),
        login_simulated=login_simulated,
    )


def free_disk() -> int:
    """Bytes free on the disk of the machine. A container lives on the one that holds images and volumes."""
    return shutil.disk_usage("/").free


_QUEUES = text("SELECT queue, waiting, waiting_since, dead FROM app.system_queues(:at)")
_REFUSALS = text("SELECT app.most_refusals(:since)")


async def newest_records(session: AsyncSession) -> dict[str, SystemRecord]:
    """The newest record of each kind."""
    rows = await session.scalars(
        select(SystemRecord)
        .ext(distinct_on(SystemRecord.kind))
        .order_by(SystemRecord.kind, SystemRecord.finished_at.desc(), SystemRecord.id)
    )
    return {row.kind: row for row in rows}


def _queue(row: Any) -> QueueFacts:
    return QueueFacts(waiting=row.waiting, waiting_since=row.waiting_since, dead=row.dead)


def _at(records: Mapping[str, SystemRecord], kind: RecordKind) -> datetime | None:
    record = records.get(kind)
    return record.finished_at if record is not None and record.ok else None


def _checked(records: Mapping[str, SystemRecord], kind: RecordKind) -> RecordFacts | None:
    record = records.get(kind)
    if record is None:
        return None
    return RecordFacts(
        ok=record.ok,
        finished_at=record.finished_at,
        checked=_number(record.facts, "checked"),
        wrong=_number(record.facts, "wrong"),
    )


def _number(facts: Mapping[str, Any], name: str) -> int:
    value = facts.get(name)
    return value if isinstance(value, int) else 0


async def _media(session: AsyncSession) -> MediaFacts | None:
    row = await session.get(ServiceHeartbeat, MEDIA_WORKER)
    if row is None:
        return None
    return MediaFacts(
        seen_at=row.last_seen_at,
        scanner=row.facts.get("scanner") is True,
        sandbox=row.facts.get("sandbox") is True,
        virus_list_from=_moment(row.facts.get("virus_list_from")),
    )


def _moment(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
