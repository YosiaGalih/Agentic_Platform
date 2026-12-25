"""Run, step and approval states (the database CHECK constraints mirror these)."""

from __future__ import annotations

from enum import StrEnum


class RunStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PLANNING = "PLANNING"
    POLICY_CHECK = "POLICY_CHECK"  # evaluated inside the planning transaction (never committed)
    WAITING_APPROVAL = "WAITING_APPROVAL"
    RUNNING = "RUNNING"
    WAITING_EXTERNAL = "WAITING_EXTERNAL"  # reserved for real integrations (Phase 2+)
    VERIFYING = "VERIFYING"  # evaluated inside the last execution transaction (never committed)
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


ACTIVE_RUN_STATUSES = frozenset(
    {
        RunStatus.RECEIVED,
        RunStatus.PLANNING,
        RunStatus.POLICY_CHECK,
        RunStatus.WAITING_APPROVAL,
        RunStatus.RUNNING,
        RunStatus.WAITING_EXTERNAL,
        RunStatus.VERIFYING,
    }
)
TERMINAL_RUN_STATUSES = frozenset(RunStatus) - ACTIVE_RUN_STATUSES


class RunMode(StrEnum):
    PLAN_ONLY = "PLAN_ONLY"
    PLAN_AND_EXECUTE = "PLAN_AND_EXECUTE"


class StepStatus(StrEnum):
    PROPOSED = "PROPOSED"  # plan-only: recorded, never executed
    PENDING = "PENDING"  # validated; waits for approvals and/or the executor
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    DENIED = "DENIED"  # rejected by policy
    SKIPPED = "SKIPPED"  # not executed because another step of the plan was denied
    CANCELLED = "CANCELLED"  # run rejected, cancelled or expired before execution


class PolicyDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRES_APPROVAL = "REQUIRES_APPROVAL"


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    CONSUMED = "CONSUMED"


class FailureCode(StrEnum):
    PLAN_REJECTED_BY_POLICY = "PLAN_REJECTED_BY_POLICY"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    AGENTS_PAUSED = "AGENTS_PAUSED"
    AGENT_DISABLED = "AGENT_DISABLED"
    TURN_LIMIT_REACHED = "TURN_LIMIT_REACHED"
    DEADLINE_EXCEEDED = "DEADLINE_EXCEEDED"
    MODEL_REFUSED = "MODEL_REFUSED"
    MODEL_OUTPUT_TRUNCATED = "MODEL_OUTPUT_TRUNCATED"
    MODEL_ERROR = "MODEL_ERROR"
    WORKER_RETRIES_EXHAUSTED = "WORKER_RETRIES_EXHAUSTED"
    REQUESTER_NOT_AUTHORIZED = "REQUESTER_NOT_AUTHORIZED"
    APPROVAL_INVALID = "APPROVAL_INVALID"
    TOOL_FAILED = "TOOL_FAILED"
    TASK_CLOSED = "TASK_CLOSED"
    AUTOMATION_STOPPED = "AUTOMATION_STOPPED"  # switched off or suspended after it started the run
    EVALUATION_REQUIRED = (
        "EVALUATION_REQUIRED"  # the worker's own model has not passed the automation's suite
    )
    WORKER_ERROR = "WORKER_ERROR"
