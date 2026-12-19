"""The creative project state machine (docs/phase-2/DESIGN.md section 5.2): every allowed transition, and
every other pair refused."""

from __future__ import annotations

import itertools

import pytest
from app.core.errors import Conflict
from app.domains.creative.status import (
    CONTENT_LOCKED,
    TRANSITIONS,
    ProjectStatus,
    require_transition,
)

S = ProjectStatus
# The plan's table (docs/phase-2/IMPLEMENTATION_PLAN.md, Task 8), written out independently of the code.
ALLOWED = {
    (S.DRAFT, S.BRIEF_APPROVED),
    (S.BRIEF_APPROVED, S.PLANNED),
    (S.PLANNED, S.EDITING),
    (S.EDITING, S.QA),
    # A render requested in review that fails puts the project back in review, while the version under
    # review is still undecided (the media worker only; app.guard_project_update holds it to that).
    (S.EDITING, S.REVIEW),
    (S.QA, S.REVIEW),
    (S.QA, S.EDITING),
    (S.REVIEW, S.APPROVED),
    (S.REVIEW, S.EDITING),
    (S.APPROVED, S.DELIVERED),
    (S.APPROVED, S.EDITING),  # reopen
    (S.DELIVERED, S.EDITING),  # reopen
}


def test_the_statuses_are_the_ones_the_database_accepts() -> None:
    assert [status.value for status in ProjectStatus] == [
        "DRAFT",
        "BRIEF_APPROVED",
        "PLANNED",
        "GENERATING",
        "EDITING",
        "QA",
        "REVIEW",
        "APPROVED",
        "DELIVERED",
    ]


def test_the_table_is_exactly_the_plan() -> None:
    assert {(current, target) for current, targets in TRANSITIONS.items() for target in targets} == ALLOWED
    assert TRANSITIONS[S.GENERATING] == frozenset()  # reserved: neither entered nor left in Phase 2


@pytest.mark.parametrize(("current", "target"), sorted(ALLOWED))
def test_an_allowed_transition_passes(current: ProjectStatus, target: ProjectStatus) -> None:
    require_transition(current.value, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [pair for pair in itertools.product(ProjectStatus, ProjectStatus) if pair not in ALLOWED],
)
def test_every_other_pair_is_refused(current: ProjectStatus, target: ProjectStatus) -> None:
    with pytest.raises(Conflict) as refused:
        require_transition(current.value, target)
    assert refused.value.code == "INVALID_PROJECT_TRANSITION"


@pytest.mark.parametrize("current", ["", "draft", "ARCHIVED", "DRAFT "])
def test_a_status_the_code_does_not_know_is_refused(current: str) -> None:
    with pytest.raises(Conflict) as refused:
        require_transition(current, S.EDITING)
    assert refused.value.code == "INVALID_PROJECT_TRANSITION"


def test_content_is_locked_once_approved_until_reopened() -> None:
    assert frozenset({S.APPROVED, S.DELIVERED}) == CONTENT_LOCKED
