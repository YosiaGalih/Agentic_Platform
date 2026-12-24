"""The creative project state machine (docs/phase-2/DESIGN.md section 5.2).

``DRAFT -> BRIEF_APPROVED -> PLANNED -> EDITING -> QA -> REVIEW -> APPROVED -> DELIVERED``, with
``QA -> EDITING`` (QA failed), ``REVIEW -> EDITING`` (changes requested, or a render requested in review),
``EDITING -> REVIEW`` (that render failed before QA while the version under review is undecided; QA failed
goes ``QA -> REVIEW`` then) and reopening (``APPROVED|DELIVERED -> EDITING``, with ``creative.approve`` and a
reason). ``GENERATING`` is reserved:
Phase 2 neither enters nor leaves it. Every other change is a 409, and so is a status this code does not
know (fail closed).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from app.core.errors import Conflict


class ProjectStatus(StrEnum):
    DRAFT = "DRAFT"
    BRIEF_APPROVED = "BRIEF_APPROVED"
    PLANNED = "PLANNED"
    GENERATING = "GENERATING"
    EDITING = "EDITING"
    QA = "QA"
    REVIEW = "REVIEW"
    APPROVED = "APPROVED"
    DELIVERED = "DELIVERED"


_S = ProjectStatus
TRANSITIONS: Mapping[ProjectStatus, frozenset[ProjectStatus]] = {
    _S.DRAFT: frozenset({_S.BRIEF_APPROVED}),
    _S.BRIEF_APPROVED: frozenset({_S.PLANNED}),
    _S.PLANNED: frozenset({_S.EDITING}),
    _S.GENERATING: frozenset(),
    _S.EDITING: frozenset({_S.QA, _S.REVIEW}),
    _S.QA: frozenset({_S.REVIEW, _S.EDITING}),
    _S.REVIEW: frozenset({_S.APPROVED, _S.EDITING}),
    _S.APPROVED: frozenset({_S.DELIVERED, _S.EDITING}),
    _S.DELIVERED: frozenset({_S.EDITING}),
}
# An approved or delivered project's content (selection, briefs, storyboards, renders) changes only after
# it is reopened, so what was approved stays what the project shows.
CONTENT_LOCKED = frozenset({_S.APPROVED, _S.DELIVERED})
# Requesting changes and reopening each start the next revision round; the database bounds the count.
MAX_REVISION_ROUND = 1000


def parse_status(value: str) -> ProjectStatus | None:
    try:
        return ProjectStatus(value)
    except ValueError:
        return None


def require_transition(current: str, target: ProjectStatus) -> None:
    status = parse_status(current)
    if status is None or target not in TRANSITIONS[status]:
        raise Conflict(
            f"A project cannot go from {current or 'an unknown status'} to {target.value}.",
            code="INVALID_PROJECT_TRANSITION",
        )


def next_revision_round(current: int) -> int:
    """The round after ``current``; past the last one a project is a 409 (make a new project instead)."""
    if current >= MAX_REVISION_ROUND:
        raise Conflict("The project has used all its revision rounds.", code="REVISION_LIMIT")
    return current + 1
