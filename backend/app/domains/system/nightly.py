"""Two things that are checked in full once a night: the hash chain of the audit log and the coffee shop's
stock against its movements (docs/phase-10/DESIGN.md section 5).

The API does it, for it may read both; the scheduler may not read the audit log, and that stays so. A
night begins at 02.00 WIB: what was not checked since then is checked now, so a machine that was off
catches up. A lock keeps a second process away. The record says how it came out and nothing of what was
read.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.logging import get_logger
from app.core.secrets import Keyring
from app.domains.audit.verify import verify_chain
from app.domains.clients.numbering import JAKARTA
from app.domains.kopi import inventory
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.system.facts import RecordKind
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import BusinessUnit, SystemRecord

log = get_logger("kbt.system")

NIGHT_BEGINS: Final = time(2, 0)
LOOK_EVERY_SECONDS: Final = 600.0
FIRST_LOOK_SECONDS: Final = 120.0


@dataclass(frozen=True)
class Outcome:
    ok: bool
    checked: int
    wrong: int = 0


def night_of(now: datetime) -> datetime:
    """When the night began that ``now`` still counts for."""
    local = now.astimezone(JAKARTA)
    begins = datetime.combine(local.date(), NIGHT_BEGINS, tzinfo=JAKARTA)
    return begins if begins <= local else begins - timedelta(days=1)


class NightlyChecks:
    def __init__(self, *, database: Database, clock: Clock, keyring: Keyring) -> None:
        self._database = database
        self._clock = clock
        self._keyring = keyring
        self._checks: dict[RecordKind, Callable[[AsyncSession], Awaitable[Outcome]]] = {
            RecordKind.AUDIT_CHAIN: self._audit_chain,
            RecordKind.KOPI_STOCK: self._kopi_stock,
        }

    async def run_forever(self) -> None:
        """Until it is cancelled. What fails is tried again in the next round."""
        delay = FIRST_LOOK_SECONDS
        while True:
            await asyncio.sleep(delay)
            delay = LOOK_EVERY_SECONDS
            with contextlib.suppress(Exception):  # each failure is logged where it happens
                await self.catch_up()

    async def catch_up(self) -> list[RecordKind]:
        """Make the checks that were not made since the night began. Returns which. One that cannot be
        made does not hold up the other; the next round tries it again, and after two days its age shows
        it."""
        made = []
        for kind, check in self._checks.items():
            try:
                if await self._once(kind, check):
                    made.append(kind)
            except Exception as exc:  # noqa: BLE001
                log.error("nightly_check_failed", check=kind.value, error=type(exc).__name__)
        return made

    async def _once(self, kind: RecordKind, check: Callable[[AsyncSession], Awaitable[Outcome]]) -> bool:
        units = await self._kopi_units()
        async with self._database.session(RlsContext(user_id=None, business_unit_ids=units)) as session:
            lock = func.pg_try_advisory_xact_lock(func.hashtextextended(f"kbt.nightly.{kind.value}", 0))
            if not (await session.execute(select(lock))).scalar_one():
                return False
            newest = (
                await session.execute(
                    select(func.max(SystemRecord.finished_at)).where(SystemRecord.kind == kind.value)
                )
            ).scalar_one()
            if newest is not None and newest >= night_of(self._clock.now()):
                return False
            outcome = await check(session)
            session.add(
                SystemRecord(
                    id=uuid.uuid4(),
                    kind=kind.value,
                    ok=outcome.ok,
                    finished_at=self._clock.now(),
                    facts={"checked": outcome.checked, "wrong": outcome.wrong},
                )
            )
            await session.commit()
        say = log.info if outcome.ok else log.error
        say(
            "nightly_check",
            check=kind.value,
            ok=outcome.ok,
            checked=outcome.checked,
            wrong=outcome.wrong,
        )
        return True

    async def _kopi_units(self) -> frozenset[uuid.UUID]:
        async with self._database.session() as session:
            return frozenset(
                await session.scalars(select(BusinessUnit.id).where(BusinessUnit.code == KOPI_UNIT_CODE))
            )

    async def _audit_chain(self, session: AsyncSession) -> Outcome:
        """The chain says nothing about entries cut off its end, so it must also be as long as it ever was."""
        result = await verify_chain(session, self._keyring)
        if not result.ok:
            return Outcome(False, result.entries_checked, result.first_bad_seq or 0)
        longest = (
            await session.execute(
                select(func.max(SystemRecord.facts["checked"].as_integer())).where(
                    SystemRecord.kind == RecordKind.AUDIT_CHAIN.value
                )
            )
        ).scalar_one()
        return Outcome(result.entries_checked >= (longest or 0), result.entries_checked)

    async def _kopi_stock(self, session: AsyncSession) -> Outcome:
        result = await inventory.verify(session)
        wrong = len(result.mismatched_item_ids)
        return Outcome(wrong == 0, result.items_checked, wrong)
