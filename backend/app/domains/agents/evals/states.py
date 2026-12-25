"""The statuses of an evaluation and of its calls, as the database's CHECK constraints have them."""

from __future__ import annotations

from enum import StrEnum


class EvalStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    FINISHED = "FINISHED"
    STOPPED_BUDGET = "STOPPED_BUDGET"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class ResultStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    ERROR = "ERROR"


OPEN_STATUSES = (EvalStatus.QUEUED.value, EvalStatus.RUNNING.value)
FINAL_RESULTS = (ResultStatus.DONE.value, ResultStatus.ERROR.value)
