"""Erasing again after a backup was restored (docs/phase-10/DESIGN.md section 4, runbook BACKUP_RESTORE).

A restored database does not know what was erased after the backup was made, so it cannot be asked. The list
comes from outside: ``scripts/backup.sh`` writes one beside every dump, one line for each erased person with
the kind, the id, when and by whom, and no name. The newest list is worked off on the restored database.

A person somebody works for again in the restored state is erased all the same: the decision was taken when
nothing was open any more, and the work itself stays."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import select

from app.core.clock import Clock
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.privacy.erasure import erase_person
from app.domains.privacy.people import PersonKind, load_person
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import BusinessUnit, User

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
    """One transaction for each person, so one that cannot be erased does not hold up the others."""
    async with database.session() as session:
        units = frozenset((await session.scalars(select(BusinessUnit.id))).all())
        users = frozenset((await session.scalars(select(User.id))).all())
    erased = already = unknown = 0
    failed: list[str] = []
    for line in lines:
        async with database.session(RlsContext(user_id=None, business_unit_ids=units)) as session:
            person = await load_person(session, line.kind, line.id, for_update=True)
            if person is None:
                unknown += 1
                continue
            if person.erased_at is not None:
                already += 1
                continue
            if line.erased_by not in users:
                failed.append(str(line.id))
                continue
            uow = UnitOfWork(session, writer)
            now: datetime = clock.now()
            await erase_person(session, person, by=line.erased_by, now=now)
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
            erased += 1
    return Reapplied(erased=erased, already=already, unknown=unknown, failed=tuple(failed))
