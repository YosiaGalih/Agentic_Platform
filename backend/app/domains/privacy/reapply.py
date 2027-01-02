"""Erasing again after a backup was restored (docs/phase-10/DESIGN.md section 4, runbook BACKUP_RESTORE).

A restored database does not know what was erased after the backup was made, so it cannot be asked. The
list comes from outside: ``scripts/backup.sh`` writes one beside every dump, one line for each erased
person with the kind, the id, when and by whom, and no name. Every list is worked off on the restored
database: a list names who was erased in the database it was made from, and that may itself have been a
restored one.

A person somebody works for again in the restored state is erased all the same: the decision was taken when
nothing was open any more, and the work itself stays."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import Clock
from app.core.errors import AppError
from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.privacy.erasure import erase_person
from app.domains.privacy.people import PersonKind, load_person
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import BusinessUnit, User

log = get_logger("kbt.privacy")

LINES_MAX: Final = 100_000


class ErasedLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: PersonKind
    id: uuid.UUID
    erased_at: AwareDatetime
    erased_by: uuid.UUID


@dataclass(frozen=True)
class Reapplied:
    erased: int
    already: int
    unknown: int  # not in this database: recorded after the backup was made
    failed: tuple[str, ...]


def read_lines(lines: Iterable[str]) -> list[ErasedLine]:
    """Every line, or a ``ValueError`` that names the first bad one without its content."""
    found: list[ErasedLine] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        if number > LINES_MAX:
            raise ValueError("the list is too long")
        try:
            found.append(ErasedLine.model_validate(json.loads(line)))
        except (ValidationError, json.JSONDecodeError):
            raise ValueError(f"line {number} is not an erasure") from None
    return found


async def reapply(
    database: Database, writer: AuditWriter, clock: Clock, lines: Iterable[ErasedLine]
) -> Reapplied:
    """One transaction for each person, so one that cannot be erased does not hold up the others: it is named
    in ``failed``, and the cause is in the log."""
    async with database.session() as session:
        units = frozenset((await session.scalars(select(BusinessUnit.id))).all())
        users = frozenset((await session.scalars(select(User.id))).all())
    erased = already = unknown = 0
    failed: list[str] = []
    for line in lines:
        try:
            outcome = await _one(database, writer, clock, units, users, line)
        except (SQLAlchemyError, AppError) as exc:
            log.error("privacy_reapply_failed", person=str(line.id), error=type(exc).__name__)
            outcome = "failed"
        if outcome == "failed":
            failed.append(str(line.id))
        erased += outcome == "erased"
        already += outcome == "already"
        unknown += outcome == "unknown"
    return Reapplied(erased=erased, already=already, unknown=unknown, failed=tuple(failed))


async def _one(
    database: Database,
    writer: AuditWriter,
    clock: Clock,
    units: frozenset[uuid.UUID],
    users: frozenset[uuid.UUID],
    line: ErasedLine,
) -> Literal["erased", "already", "unknown", "failed"]:
    async with database.session(RlsContext(user_id=None, business_unit_ids=units)) as session:
        person = await load_person(session, line.kind, line.id, for_update=True)
        if person is None:
            return "unknown"
        if person.erased_at is not None:
            return "already"
        if line.erased_by not in users:
            return "failed"
        uow = UnitOfWork(session, writer)
        await erase_person(session, person, by=line.erased_by, now=clock.now())
        uow.record(
            AuditEvent(
                action="privacy.person_erased_again",
                resource_type="privacy_person",
                resource_id=str(person.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.SYSTEM,
                business_unit_id=person.business_unit_id,
                metadata={"person_kind": line.kind.value, "first_erased_at": line.erased_at.isoformat()},
            )
        )
        await uow.commit()
    return "erased"
