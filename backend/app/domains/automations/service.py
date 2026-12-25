"""The automations as people see and command them (docs/phase-6/DESIGN.md section 5.4).

* The Owner, with a fresh step-up, starts a trial, activates and renews. Each is a consent of its own that
  lasts ``CONSENT_LASTS``. With AI all three need a passed evaluation of the model that would answer;
  activation needs what the trial has to show, and nobody skips that.
* The Owner or an Administrator stops one from any stage, at once and without a step-up. A stop carries no
  version: it means the same whatever happened in between, and must not fail because the scheduler moved
  first.
* Suspending is the scheduler's. ``app.guard_automation`` holds every role to the same moves.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Row, Select, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import Conflict, NotFound, StepUpRequired
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents import budget
from app.domains.agents.approvals import user_names
from app.domains.agents.engine import Engine, current_engine
from app.domains.agents.evals.cases import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.service import passing_score
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.automations.evidence import trial_evidence
from app.domains.automations.registry import AUTOMATIONS, AutomationSpec
from app.domains.automations.schedule import next_period
from app.domains.automations.stages import (
    CONSENT_LASTS,
    Command,
    Evidence,
    Stage,
    StageChanged,
    next_stage,
)
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentRun, Automation, AutomationFiring, SchedulerHeartbeat

LATEST_FIRINGS = 10
SCHEDULER_ALIVE = timedelta(seconds=120)  # four of its rounds
_ACTIONS = {
    Command.START_TRIAL: "automation.trial_started",
    Command.ACTIVATE: "automation.activated",
    Command.RENEW: "automation.renewed",
    Command.STOP: "automation.stopped",
}
_NO_CONSENT = dict.fromkeys(
    (
        "activated_by",
        "step_up_at",
        "enabled_since",
        "evidence_since",
        "valid_until",
        "renewal_reminded_at",
        "eval_score_id",
    )
)


@dataclass(frozen=True)
class FiringView:
    id: uuid.UUID
    period_key: str
    stage: str
    status: str
    reason_code: str | None
    task_id: uuid.UUID | None
    run_id: uuid.UUID | None
    recommendation_count: int | None
    cost_usd: Decimal | None
    created_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class AutomationView:
    spec: AutomationSpec
    stage: Stage
    stage_before_suspension: str | None
    suspension_reason: str | None
    version: int  # 0 while nobody ever switched it on
    activated_by_id: uuid.UUID | None
    activated_by_name: str | None
    enabled_since: datetime | None
    valid_until: datetime | None
    next_at: datetime | None  # none while it is not live, or waits for a day close
    evidence: Evidence | None  # of the trial it is in
    evaluation_passed: bool | None  # by the model that answers now; none without AI
    spent_today_usd: Decimal | None
    latest: list[FiringView]


@dataclass(frozen=True)
class AutomationsView:
    items: list[AutomationView]
    engine: Engine | None
    scheduler_alive: bool
    scheduler_last_seen_at: datetime | None


@dataclass(frozen=True)
class FiringPage:
    items: list[FiringView]
    next_cursor: str | None


def _spec(key: str) -> AutomationSpec:
    spec = AUTOMATIONS.get(key)
    if spec is None:
        raise NotFound()
    return spec


def _firings() -> Select[AutomationFiring, uuid.UUID, Decimal]:
    query = select(AutomationFiring, AgentRun.id.label("run_id"), AgentRun.cost_usd)
    return query.outerjoin(AgentRun, AgentRun.automation_firing_id == AutomationFiring.id)


def _firing(row: Row[AutomationFiring, uuid.UUID, Decimal]) -> FiringView:
    firing: AutomationFiring = row[0]
    return FiringView(
        id=firing.id,
        period_key=firing.period_key,
        stage=firing.stage,
        status=firing.status,
        reason_code=firing.reason_code,
        task_id=firing.task_id,
        run_id=row.run_id,
        recommendation_count=firing.recommendation_count,
        cost_usd=row.cost_usd,
        created_at=firing.created_at,
        finished_at=firing.finished_at,
    )


class AutomationService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        settings: BaseAppSettings,
        has_fresh_mfa: Callable[[Principal], bool],
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ reads
    async def list(self, uow: UnitOfWork, principal: Principal) -> AutomationsView:
        await self._authorizer.require_global(
            principal, Permission.AUTOMATIONS_READ, action="automation.list"
        )
        session, now = uow.session, self._clock.now()
        engine = await current_engine(session, now)
        rows = {row.key: row for row in (await session.execute(select(Automation))).scalars()}
        seen = (await session.execute(select(func.max(SchedulerHeartbeat.last_seen_at)))).scalar_one()
        return AutomationsView(
            items=[
                await self._view(session, spec, rows.get(key), engine, now)
                for key, spec in AUTOMATIONS.items()
            ],
            engine=engine,
            scheduler_alive=seen is not None and now - seen <= SCHEDULER_ALIVE,
            scheduler_last_seen_at=seen,
        )

    async def firings(
        self, uow: UnitOfWork, principal: Principal, key: str, *, limit: int, cursor: str | None
    ) -> FiringPage:
        await self._authorizer.require_global(
            principal, Permission.AUTOMATIONS_READ, action="automation.firings"
        )
        query = _firings().where(AutomationFiring.automation_key == _spec(key).key)
        if cursor is not None:
            query = query.where(
                tuple_(AutomationFiring.created_at, AutomationFiring.id) < decode_cursor(cursor)
            )
        query = query.order_by(AutomationFiring.created_at.desc(), AutomationFiring.id.desc())
        rows = (await uow.session.execute(query.limit(limit + 1))).all()
        items = [_firing(row) for row in rows[:limit]]
        more = len(rows) > limit
        return FiringPage(items, encode_cursor(items[-1].created_at, items[-1].id) if more else None)

    # ------------------------------------------------------------------ commands
    async def start_trial(
        self, uow: UnitOfWork, principal: Principal, key: str, *, version: int
    ) -> AutomationView:
        return await self._consent(uow, principal, key, Command.START_TRIAL, version)

    async def activate(
        self, uow: UnitOfWork, principal: Principal, key: str, *, version: int
    ) -> AutomationView:
        return await self._consent(uow, principal, key, Command.ACTIVATE, version)

    async def renew(self, uow: UnitOfWork, principal: Principal, key: str, *, version: int) -> AutomationView:
        return await self._consent(uow, principal, key, Command.RENEW, version)

    async def stop(self, uow: UnitOfWork, principal: Principal, key: str) -> AutomationView:
        await self._authorizer.require_global(
            principal, Permission.AUTOMATIONS_STOP, action=_ACTIONS[Command.STOP]
        )
        spec = _spec(key)
        session, now = uow.session, self._clock.now()
        row = await self._locked(session, spec)
        if row is not None and row.stage != Stage.OFF:
            previous = row.stage
            self._move(row, Stage.OFF, now, {**_NO_CONSENT, "consecutive_failures": 0})
            await session.flush()
            self._record(uow, principal, Command.STOP, row, previous)
        return await self._view(session, spec, row, await current_engine(session, now), now)

    async def _consent(
        self, uow: UnitOfWork, principal: Principal, key: str, command: Command, version: int
    ) -> AutomationView:
        await self._authorizer.require_global(
            principal, Permission.AUTOMATIONS_ACTIVATE, action=_ACTIONS[command]
        )
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        spec = _spec(key)
        session, now = uow.session, self._clock.now()
        row = await self._locked(session, spec)
        if version != (0 if row is None else row.version):
            raise StageChanged()
        previous = Stage.OFF if row is None else Stage(row.stage)
        stage = next_stage(
            previous,
            command,
            Stage(row.stage_before_suspension) if row is not None and row.stage_before_suspension else None,
            row.suspension_reason if row is not None else None,
        )
        engine = await current_engine(session, now)
        score_id = await self._passed_evaluation(session, spec, engine)
        if command is Command.ACTIVATE and row is not None and row.evidence_since is not None:
            await self._require_evidence(session, spec, row.evidence_since)
        values: dict[str, Any] = {
            "activated_by": principal.user_id,
            "step_up_at": principal.session.auth_time,
            "valid_until": principal.session.auth_time + CONSENT_LASTS,
            "renewal_reminded_at": None,
            "eval_score_id": score_id,
        }
        if not previous.live:  # what was due while it was off or suspended stays undone
            values["enabled_since"] = now
        if command is Command.START_TRIAL:
            values |= {"evidence_since": now, "consecutive_failures": 0}
        if row is None:
            row = await self._insert(session, spec, stage, values, now)
        else:
            self._move(row, stage, now, values)
            await session.flush()
        self._record(uow, principal, command, row, previous)
        return await self._view(session, spec, row, engine, now)

    async def _passed_evaluation(
        self, session: AsyncSession, spec: AutomationSpec, engine: Engine | None
    ) -> uuid.UUID | None:
        """The newest evaluation of exactly what this automation would ask the model that answers now."""
        if spec.suite is None:
            return None
        if engine is None:
            raise Conflict(
                "No AI worker is running, or the running workers use different models.",
                code="AGENT_WORKER_OFFLINE",
            )
        fingerprint = eval_fingerprint(engine, spec.suite, EvalConfig.AUTOMATION)
        score_id = await passing_score(session, fingerprint.value)
        if score_id is None:
            raise Conflict(
                "This needs a passed evaluation of the model in use now.", code="EVALUATION_REQUIRED"
            )
        return score_id

    @staticmethod
    async def _require_evidence(session: AsyncSession, spec: AutomationSpec, since: datetime) -> None:
        evidence = await trial_evidence(session, spec, since)
        if not evidence.enough:
            raise Conflict(
                "The trial has not shown enough yet.",
                code="TRIAL_EVIDENCE_MISSING",
                details={"evidence": evidence.missing},
            )

    # ------------------------------------------------------------------ rows
    @staticmethod
    async def _locked(session: AsyncSession, spec: AutomationSpec) -> Automation | None:
        return (
            await session.execute(select(Automation).where(Automation.key == spec.key).with_for_update())
        ).scalar_one_or_none()

    @staticmethod
    async def _insert(
        session: AsyncSession, spec: AutomationSpec, stage: Stage, values: Mapping[str, Any], now: datetime
    ) -> Automation:
        row = (
            await session.execute(
                insert(Automation)
                .values(key=spec.key, stage=stage.value, updated_at=now, version=1, **values)
                .on_conflict_do_nothing()
                .returning(Automation)
            )
        ).scalar_one_or_none()
        if row is None:  # someone else switched it on at the same moment
            raise StageChanged()
        return row

    @staticmethod
    def _move(row: Automation, stage: Stage, now: datetime, values: Mapping[str, Any]) -> None:
        row.stage = stage.value
        row.stage_before_suspension = None
        row.suspension_reason = None
        for column, value in values.items():
            setattr(row, column, value)
        row.updated_at = now
        row.version += 1

    @staticmethod
    def _record(
        uow: UnitOfWork, principal: Principal, command: Command, row: Automation, previous: str
    ) -> None:
        uow.record(
            AuditEvent(
                action=_ACTIONS[command],
                resource_type="automation",
                resource_id=row.key,
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={
                    "previous_stage": str(previous),
                    "stage": row.stage,
                    "valid_until": row.valid_until.isoformat() if row.valid_until else None,
                    "eval_score_id": str(row.eval_score_id) if row.eval_score_id else None,
                    "version": row.version,
                },
            )
        )

    # ------------------------------------------------------------------ views
    async def _view(
        self,
        session: AsyncSession,
        spec: AutomationSpec,
        row: Automation | None,
        engine: Engine | None,
        now: datetime,
    ) -> AutomationView:
        stage = Stage.OFF if row is None else Stage(row.stage)
        evidence = None
        if row is not None and stage is Stage.TRIAL and row.evidence_since is not None:
            evidence = await trial_evidence(session, spec, row.evidence_since)
        passed = None
        if spec.suite is not None:
            fingerprint = eval_fingerprint(engine, spec.suite, EvalConfig.AUTOMATION) if engine else None
            passed = fingerprint is not None and await passing_score(session, fingerprint.value) is not None
        spent = None
        if spec.uses_ai:
            offset = self._settings.agent_budget_utc_offset_minutes
            spent = await budget.automation_day_spend(session, spec.key, now=now, offset_minutes=offset)
        activated_by = row.activated_by if row is not None else None
        names = await user_names(session, {activated_by} if activated_by else set())
        upcoming = next_period(spec, now) if stage.live else None
        return AutomationView(
            spec=spec,
            stage=stage,
            stage_before_suspension=row.stage_before_suspension if row is not None else None,
            suspension_reason=row.suspension_reason if row is not None else None,
            version=0 if row is None else row.version,
            activated_by_id=activated_by,
            activated_by_name=names.get(activated_by, "?") if activated_by else None,
            enabled_since=row.enabled_since if row is not None else None,
            valid_until=row.valid_until if row is not None else None,
            next_at=upcoming.scheduled_at.astimezone(UTC) if upcoming is not None else None,
            evidence=evidence,
            evaluation_passed=passed,
            spent_today_usd=spent,
            latest=await self._latest(session, spec),
        )

    @staticmethod
    async def _latest(session: AsyncSession, spec: AutomationSpec) -> builtins.list[FiringView]:
        rows = await session.execute(
            _firings()
            .where(AutomationFiring.automation_key == spec.key)
            .order_by(AutomationFiring.created_at.desc(), AutomationFiring.id.desc())
            .limit(LATEST_FIRINGS)
        )
        return [_firing(row) for row in rows]
