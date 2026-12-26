"""What became of the periods that fired, and whether the automation may go on (docs/phase-6/DESIGN.md section
5.4).

* A run that ended ends its firing. A run without a single draft failed as well: nobody got anything.
* What people stopped, or a limit did, is no failure of the automation; three failures in a row suspend it.
* A step outside what it may do, a missing permission and a model without a passed evaluation suspend it at
  once, and so does poor use of its drafts or the end of its consent.
* A task it made is closed when every draft is rated, or after ``UNRATED_FOR``. A task someone took over is
  theirs, and one with a run of a person going on waits for it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import timedelta
from types import MappingProxyType

from sqlalchemy import func, select, update

from app.domains.agents.ratings import Verdict, rated_since
from app.domains.agents.states import TERMINAL_RUN_STATUSES, FailureCode, RunStatus, StepStatus
from app.domains.automations import notices
from app.domains.automations.evidence import violated
from app.domains.automations.stages import Stage
from app.domains.automations.states import FiringStatus, Reason
from app.domains.automations.turn import Turn, suspend
from app.infrastructure.models import (
    AgentDraftFeedback,
    AgentRun,
    AutomationFiring,
    Task,
    ToolExecution,
)

FAILURES_ALLOWED = 2  # in a row; the next one suspends
RATED_FOR_USE = 10  # the newest rated drafts that say whether they are of use
USED_PERCENT_ALLOWED = 30
REMIND_BEFORE = timedelta(days=7)
UNRATED_FOR = timedelta(days=14)

_NOT_ITS_FAULT = frozenset(
    {
        RunStatus.CANCELLED.value,
        FailureCode.AGENTS_PAUSED.value,
        FailureCode.AGENT_DISABLED.value,
        FailureCode.BUDGET_EXCEEDED.value,
        FailureCode.AUTOMATION_STOPPED.value,
        FailureCode.TASK_CLOSED.value,
    }
)
_SUSPENDS: Mapping[str, Reason] = MappingProxyType(
    {
        FailureCode.REQUESTER_NOT_AUTHORIZED.value: Reason.ACTIVATOR_NOT_AUTHORIZED,
        FailureCode.EVALUATION_REQUIRED.value: Reason.EVALUATION_REQUIRED,
    }
)


# ---------------------------------------------------------------------- the runs
async def settle_runs(turn: Turn) -> int:
    """End every firing whose run ended. Returns how many failed."""
    firings = await turn.session.execute(
        select(AutomationFiring)
        .where(
            AutomationFiring.automation_key == turn.spec.key,
            AutomationFiring.status == FiringStatus.RUNNING.value,
        )
        .order_by(AutomationFiring.created_at)
    )
    failed = 0
    for firing in firings.scalars().all():
        failed += await _settle(turn, firing)
    return failed


async def _settle(turn: Turn, firing: AutomationFiring) -> bool:
    session = turn.session
    run = (
        await session.execute(
            select(AgentRun.id, AgentRun.status, AgentRun.failure_code, AgentRun.requested_by).where(
                AgentRun.automation_firing_id == firing.id
            )
        )
    ).one()
    if run.status not in TERMINAL_RUN_STATUSES:
        return False
    drafts = 0
    if run.status == RunStatus.COMPLETED:
        drafts = await _drafts(turn, run.id)
    firing.finished_at = turn.now
    if drafts:
        firing.status = FiringStatus.SUCCEEDED.value
        await session.flush()
        if turn.stage.live:
            turn.row.consecutive_failures = 0
        if firing.task_id is not None:
            stage = Stage(firing.stage)
            await notices.tell(
                session,
                notices.ideas_ready(stage, drafts, firing.task_id),
                await notices.audience(
                    session, turn.spec, stage, activator=run.requested_by, unit_id=turn.unit_id
                ),
                unit_id=turn.unit_id,
                now=turn.now,
            )
        return False
    reason = Reason.NO_DRAFTS.value if run.status == RunStatus.COMPLETED else (run.failure_code or run.status)
    firing.status = FiringStatus.FAILED.value
    firing.reason_code = reason
    await session.flush()
    turn.audit(
        "automation.failed",
        reason=reason,
        period_key=firing.period_key,
        firing_id=str(firing.id),
        run_id=str(run.id),
    )
    if firing.task_id is not None:
        await _close(turn, firing.task_id, "FAILED", "automation_failed")
    if not turn.stage.live:
        return True
    if reason not in _NOT_ITS_FAULT:
        count_failure(turn)
    if reason in _SUSPENDS:
        await suspend(turn, _SUSPENDS[reason])
    return True


def count_failure(turn: Turn) -> None:
    turn.row.consecutive_failures += 1
    turn.row.updated_at = turn.now


async def _drafts(turn: Turn, run_id: uuid.UUID) -> int:
    count = await turn.session.execute(
        select(func.count())
        .select_from(ToolExecution)
        .where(
            ToolExecution.run_id == run_id,
            ToolExecution.status == StepStatus.SUCCEEDED.value,
            ToolExecution.tool_name.in_(turn.spec.tools),
        )
    )
    return count.scalar_one()


# ---------------------------------------------------------------------- may it go on
async def check_quality(turn: Turn) -> None:
    """Suspend a live automation that shows it should not go on, and remind of a consent about to end."""
    if not turn.stage.live:
        return
    reason = await _trouble(turn)
    if reason is not None:
        await suspend(turn, reason)
        return
    row = turn.row
    if (
        row.valid_until is not None
        and row.renewal_reminded_at is None
        and turn.now >= row.valid_until - REMIND_BEFORE
    ):
        row.renewal_reminded_at = turn.now
        await turn.session.flush()
        await notices.tell(
            turn.session,
            notices.consent_ends(turn.spec, row.valid_until),
            await notices.owners(turn.session),
            unit_id=turn.unit_id,
            now=turn.now,
        )


async def _trouble(turn: Turn) -> Reason | None:
    row, since = turn.row, turn.row.evidence_since
    if since is None or row.valid_until is None:  # the database keeps a live row from this
        raise RuntimeError(f"{row.key} is live without a consent")
    if turn.spec.uses_ai and await violated(turn.session, turn.spec, since):
        return Reason.POLICY_VIOLATION
    if row.consecutive_failures > FAILURES_ALLOWED:
        return Reason.REPEATED_FAILURES
    if turn.spec.uses_ai:
        rated = await rated_since(turn.session, turn.spec.key, since, limit=RATED_FOR_USE)
        if (
            len(rated) == RATED_FOR_USE
            and rated.count(Verdict.USED) * 100 < USED_PERCENT_ALLOWED * RATED_FOR_USE
        ):
            return Reason.LOW_USE
    if turn.now >= row.valid_until:
        return Reason.APPROVAL_EXPIRED
    return None


# ---------------------------------------------------------------------- its tasks
async def close_tasks(turn: Turn) -> None:
    drafts = (
        select(
            AgentRun.task_id,
            func.count().label("made"),
            func.count(AgentDraftFeedback.step_id).label("rated"),
        )
        .join(ToolExecution, ToolExecution.run_id == AgentRun.id)
        .outerjoin(AgentDraftFeedback, AgentDraftFeedback.step_id == ToolExecution.id)
        .where(
            AgentRun.automation_firing_id.is_not(None),
            ToolExecution.status == StepStatus.SUCCEEDED.value,
            ToolExecution.tool_name.in_(turn.spec.tools),
        )
        .group_by(AgentRun.task_id)
        .subquery()
    )
    tasks = await turn.session.execute(
        select(Task.id, drafts.c.made, drafts.c.rated)
        .join(AutomationFiring, AutomationFiring.task_id == Task.id)
        .join(drafts, drafts.c.task_id == Task.id)
        .where(
            AutomationFiring.automation_key == turn.spec.key,
            AutomationFiring.status == FiringStatus.SUCCEEDED.value,
            Task.status == "ASSIGNED",
            (drafts.c.rated == drafts.c.made) | (Task.created_at <= turn.now - UNRATED_FOR),
        )
        .order_by(Task.created_at)
    )
    for task_id, made, rated in tasks.all():
        if rated == made:
            await _close(turn, task_id, "COMPLETED", "drafts_rated")
        else:
            await _close(turn, task_id, "CANCELLED", "drafts_not_rated")


async def _close(turn: Turn, task_id: uuid.UUID, status: str, reason: str) -> None:
    """Only while it is as the automation left it: a person may have taken it over, or have a run on it."""
    session = turn.session
    # Locked first, as whoever starts a run locks it: what the next statement sees then holds.
    waiting = await session.execute(
        select(Task.id).where(Task.id == task_id, Task.status == "ASSIGNED").with_for_update(key_share=True)
    )
    if waiting.first() is None:
        return
    if (await session.execute(select(func.app.task_has_active_run(task_id)))).scalar_one():
        return
    await session.execute(
        update(Task)
        .where(Task.id == task_id)
        .values(status=status, updated_at=turn.now, version=Task.version + 1)
        .execution_options(synchronize_session=False)
    )
    turn.audit("task.update", reason=reason, resource=("task", task_id), status=status)
