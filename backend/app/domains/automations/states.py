"""What becomes of one period of an automation, and why it did not go as planned."""

from __future__ import annotations

from enum import StrEnum

from app.domains.automations.stages import APPROVAL_EXPIRED


class FiringStatus(StrEnum):
    WAITING = "WAITING"  # could not fire yet; tried again while its window is open
    RUNNING = "RUNNING"  # a run of the agent is on its way
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the window closed while it was waiting
    MISSED = "MISSED"  # no scheduler was there while the window was open


class Reason(StrEnum):
    """Why an automation does not fire, or was suspended. A run that failed gives its own ``FailureCode``."""

    UNIT_INACTIVE = "UNIT_INACTIVE"
    AGENTS_PAUSED = "AGENTS_PAUSED"
    AGENT_DISABLED = "AGENT_DISABLED"
    AGENT_WORKER_OFFLINE = "AGENT_WORKER_OFFLINE"  # nobody can say which model would answer
    DAILY_LIMIT = "DAILY_LIMIT"
    COST_LIMIT = "COST_LIMIT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    NOT_LIVE = "NOT_LIVE"
    NO_DRAFTS = "NO_DRAFTS"  # the run went well and made nothing
    INTERNAL_ERROR = "INTERNAL_ERROR"  # a fault in the scheduler; its log says which
    # These suspend.
    ACTIVATOR_NOT_AUTHORIZED = "ACTIVATOR_NOT_AUTHORIZED"
    APPROVAL_EXPIRED = APPROVAL_EXPIRED
    EVALUATION_REQUIRED = "EVALUATION_REQUIRED"
    POLICY_VIOLATION = "POLICY_VIOLATION"
    REPEATED_FAILURES = "REPEATED_FAILURES"
    LOW_USE = "LOW_USE"
