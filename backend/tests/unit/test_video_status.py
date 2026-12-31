"""The states of a video version and what a failure is called."""

from __future__ import annotations

import re

import pytest
from app.domains.video.status import (
    FAILURE_TEXT,
    FINAL_FAILURE_TEXT,
    FINISHED,
    RUNNING,
    TRANSITIONS,
    Failure,
    FinalFailure,
    VersionStatus,
    may_move,
)

S = VersionStatus
FORWARD = {
    (S.QUEUED, S.PLANNING),
    (S.PLANNING, S.DESIGNING),
    (S.PLANNING, S.WRITING),
    (S.PLANNING, S.STILLS),
    (S.DESIGNING, S.WRITING),
    (S.DESIGNING, S.STILLS),
    (S.WRITING, S.STILLS),
    (S.STILLS, S.REVIEWING),
    (S.STILLS, S.DRAWING),
    (S.REVIEWING, S.WRITING),
    (S.REVIEWING, S.DRAWING),
    (S.DRAWING, S.READY),
    (S.READY, S.DRAWING),  # its file was removed and is drawn again
}


def test_every_status_is_either_running_or_finished() -> None:
    assert set(S) == RUNNING | FINISHED
    assert not RUNNING & FINISHED
    assert set(TRANSITIONS) == set(S)


@pytest.mark.parametrize("before", S)
@pytest.mark.parametrize("after", S)
def test_a_version_moves_only_along_the_table(before: VersionStatus, after: VersionStatus) -> None:
    stops = before in RUNNING and after in {S.FAILED, S.CANCELLED}
    resumes = before is S.FAILED and after in RUNNING
    assert may_move(before, after) is ((before, after) in FORWARD or stops or resumes)


def test_failure_codes_fit_their_column() -> None:
    assert all(re.fullmatch(r"[A-Z][A-Z0-9_]{2,59}", code) for code in Failure)


def test_every_failure_has_a_sentence_for_people() -> None:
    assert set(FAILURE_TEXT) == set(Failure)
    assert set(FINAL_FAILURE_TEXT) == set(FinalFailure)
    sentences = [*FAILURE_TEXT.values(), *FINAL_FAILURE_TEXT.values()]
    assert all(text.endswith(".") and "_" not in text for text in sentences)
