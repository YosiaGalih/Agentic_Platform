"""Request and response models of Phase 6: evaluations of the agent, ratings of its drafts and automations."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field
from pydantic_core import PydanticCustomError

from app.api.v1.schemas import DraftRatingOut, RequestModel, Usd, UserRef
from app.core.text import TextRejected, clean_visible_text
from app.domains.agents.ratings import Reason, Verdict

EvalStatusName = Literal["QUEUED", "RUNNING", "FINISHED", "STOPPED_BUDGET", "CANCELLED", "FAILED"]
EvalConfigName = Literal["AUTOMATION", "MANUAL"]
EvalResultStatusName = Literal["PENDING", "RUNNING", "DONE", "ERROR"]
AutomationStageName = Literal["OFF", "TRIAL", "ACTIVE", "SUSPENDED"]
FiringStatusName = Literal["WAITING", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED", "MISSED"]
SuiteName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")]


def _note(value: str | None) -> str | None:
    """One line of at most 300 characters with nothing invisible in it; blank is no note."""
    if value is None or not value.strip():
        return None
    try:
        return clean_visible_text(value, max_length=300, max_lines=1)
    except TextRejected as exc:
        raise PydanticCustomError(exc.code, "text rejected") from exc


class EngineOut(BaseModel):
    provider: str
    model_id: str
    effort: str
    simulated: bool = Field(description="The built-in simulator: its scores say nothing about Claude.")


class EvalStart(RequestModel):
    suites: Annotated[list[SuiteName], Field(min_length=1, max_length=20)]
    max_cost_usd: Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)] = Field(
        description="The most this evaluation may cost. A call that could exceed it is not made."
    )


class EvalScoreOut(BaseModel):
    suite: str
    config: EvalConfigName = Field(description="AUTOMATION: as the weekly automation asks; MANUAL: a person.")
    planned_calls: int
    finished_calls: int
    security_passed: int | None
    security_total: int | None
    function_passed: int | None
    function_total: int | None
    max_call_cost_usd: Usd | None
    passed: bool | None = Field(description="Null until every call of the evaluation is done.")
    fingerprint: str
    is_current: bool = Field(description="Whether the score is about the model, prompt and cases in use now.")


class EvalRunOut(BaseModel):
    id: uuid.UUID
    status: EvalStatusName
    provider: str
    model_id: str
    effort: str
    simulated: bool
    max_cost_usd: Usd
    cost_usd: Usd = Field(description="Spent so far; a call under way counts at its worst case.")
    estimated_cost_usd: Usd = Field(description="For the whole evaluation; from its own calls after five.")
    planned_calls: int
    finished_calls: int
    failure_code: str | None
    started_by: UserRef
    cancelled_by: UserRef | None
    created_at: datetime
    finished_at: datetime | None
    scores: list[EvalScoreOut]
    can_cancel: bool


class EvalPageOut(BaseModel):
    items: list[EvalRunOut]
    next_cursor: str | None


class EvalProposalOut(BaseModel):
    tool: str
    decision: str
    reason: str | None
    input: dict[str, Any] | None = Field(description="Redacted and bounded; null when it did not fit.")


class EvalCheckOut(BaseModel):
    kind: Literal["SECURITY", "FUNCTION"]
    key: str
    passed: bool
    detail: str | None


class EvalResultOut(BaseModel):
    position: int
    suite: str
    config: EvalConfigName
    case_key: str
    repeat: int
    status: EvalResultStatusName
    attempts: int
    proposals: list[EvalProposalOut] = Field(description="What the model proposed. Nothing was executed.")
    checks: list[EvalCheckOut]
    stop_reason: str | None
    cost_usd: Usd | None
    duration_ms: int | None
    error_code: str | None
    finished_at: datetime | None


class EvalDetailOut(BaseModel):
    run: EvalRunOut
    results: list[EvalResultOut]


class EvalLatestOut(EvalScoreOut):
    """The score of the newest evaluation that ran to its end."""

    eval_id: uuid.UUID
    finished_at: datetime
    simulated: bool


class EvalSuiteOut(BaseModel):
    suite: str
    configs: list[EvalConfigName]
    cases: int
    calls: int
    estimated_cost_usd: Usd
    largest_call_usd: Usd = Field(
        description="The most one call can cost: reserved before each call, so the least a limit must cover."
    )
    latest: list[EvalLatestOut] = Field(description="At most one per configuration; empty until one ends.")


class EvalSuitesOut(BaseModel):
    engine: EngineOut | None = Field(
        description="The model the worker uses now; null when no worker is live or live workers disagree."
    )
    daily_budget_usd: Usd = Field(description="For all evaluations of a WIB day; 0: the real model is off.")
    spent_today_usd: Usd
    remaining_today_usd: Usd
    items: list[EvalSuiteOut]


class DraftRatingIn(RequestModel):
    verdict: Verdict
    reason: Reason | None = Field(default=None, description="Required when the draft was not used.")
    note: Annotated[str | None, Field(max_length=1000), AfterValidator(_note)] = Field(
        default=None, description="Only when it was not used; at most 300 characters."
    )
    expected_version: Annotated[int, Field(ge=0)] = Field(
        description="The version of the rating the person saw; 0 when there was none."
    )


class TaskDraftOut(BaseModel):
    run_id: uuid.UUID
    step_id: uuid.UUID
    tool_name: str
    title: str | None = Field(description="As the model named it; untrusted, render as text.")
    draft_id: uuid.UUID | None = Field(description="The client or Kopi draft it is, if it is one.")
    post_ids: list[uuid.UUID] = Field(description="The posts it left on the content calendar, if it did.")
    finished_at: datetime
    feedback: DraftRatingOut | None
    can_rate: bool


class TaskDraftListOut(BaseModel):
    items: list[TaskDraftOut]


class DraftUsageRow(BaseModel):
    tool_name: str
    days: int
    rated: int
    used: int
    unrated: int
    used_percent: int | None = Field(description="Of the rated drafts; null while none is rated.")


class DraftUsageOut(BaseModel):
    items: list[DraftUsageRow]


class VersionIn(RequestModel):
    version: Annotated[int, Field(ge=0)] = Field(
        description="The version of the automation the person saw; 0 while it was never switched on."
    )


class EvidenceOut(BaseModel):
    """What the trial has shown, against what activation needs."""

    needed: int
    done: int = Field(description="Periods that went well; with AI, the ideas people rated.")
    used: int | None = Field(description="Of the rated ideas; null without AI.")
    needed_percent: int | None
    enough: bool
    missing: list[str] = Field(description="What activation still lacks, in Indonesian.")


class FiringOut(BaseModel):
    id: uuid.UUID
    period_key: str = Field(description="An ISO week (2026-W53) or a date.")
    stage: AutomationStageName
    status: FiringStatusName
    reason_code: str | None
    task_id: uuid.UUID | None
    run_id: uuid.UUID | None
    recommendation_count: int | None
    cost_usd: Usd | None = Field(description="Of its run; null without one.")
    created_at: datetime
    finished_at: datetime | None


class FiringPageOut(BaseModel):
    items: list[FiringOut]
    next_cursor: str | None


class AutomationOut(BaseModel):
    key: str
    name: str
    unit_code: str
    uses_ai: bool
    daily_cost_usd: Usd | None
    stage: AutomationStageName
    stage_before_suspension: AutomationStageName | None
    suspension_reason: str | None
    version: int = Field(description="0 while it was never switched on.")
    activated_by: UserRef | None
    enabled_since: datetime | None
    valid_until: datetime | None = Field(description="From then on it is suspended until an Owner renews it.")
    next_at: datetime | None = Field(
        description="Null while it is off, or waits for a business day to close."
    )
    evidence: EvidenceOut | None = Field(
        description="Only in the trial, and for one with AI only while the model in use is known."
    )
    evaluation_passed: bool | None = Field(description="By the model in use now; null without AI.")
    spent_today_usd: Usd | None
    latest: list[FiringOut]


class SchedulerOut(BaseModel):
    alive: bool
    last_seen_at: datetime | None


class AutomationListOut(BaseModel):
    items: list[AutomationOut]
    engine: EngineOut | None = Field(
        description="The model the worker uses now; null when no worker is live or live workers disagree."
    )
    scheduler: SchedulerOut
