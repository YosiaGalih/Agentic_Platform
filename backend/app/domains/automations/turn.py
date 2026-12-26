"""One automation, held by one scheduler for one transaction, and the one thing every step may do to it:
suspend it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.automations import notices
from app.domains.automations.registry import AutomationSpec
from app.domains.automations.stages import Command, Stage, next_stage
from app.domains.automations.states import Reason
from app.infrastructure.models import Automation


@dataclass(frozen=True)
class Turn:
    uow: UnitOfWork
    spec: AutomationSpec
    row: Automation  # locked
    unit_id: uuid.UUID  # of its tasks, firings and notices
    settings: BaseAppSettings
    now: datetime

    @property
    def session(self) -> AsyncSession:
        return self.uow.session

    @property
    def stage(self) -> Stage:
        return Stage(self.row.stage)

    def audit(
        self,
        action: str,
        *,
        reason: str | None = None,
        outcome: Outcome = Outcome.SUCCESS,
        resource: tuple[str, uuid.UUID] | None = None,
        **metadata: Any,
    ) -> None:
        """An event of the system, for whoever switched the automation on; about the automation itself when no
        other ``resource`` is given."""
        kind, resource_id = resource or ("automation", self.spec.key)
        if resource is not None:
            metadata["automation"] = self.spec.key
        self.uow.record(
            AuditEvent(
                action=action,
                resource_type=kind,
                resource_id=str(resource_id),
                outcome=outcome,
                actor_type=ActorType.SYSTEM,
                actor_user_id=self.row.activated_by,
                business_unit_id=self.unit_id,
                reason_code=reason,
                metadata=metadata,
            )
        )


async def suspend(turn: Turn, reason: Reason) -> None:
    """Switch it off for a cause only an Owner can lift, and tell every Owner why."""
    row, previous = turn.row, turn.stage
    row.stage = next_stage(previous, Command.SUSPEND).value
    row.stage_before_suspension = previous.value
    row.suspension_reason = reason.value
    row.updated_at = turn.now
    row.version += 1
    await turn.session.flush()
    turn.audit(
        "automation.suspended", reason=reason.value, previous_stage=previous.value, version=row.version
    )
    await notices.tell(
        turn.session,
        notices.suspended(turn.spec, reason),
        await notices.owners(turn.session),
        unit_id=turn.unit_id,
        now=turn.now,
    )
