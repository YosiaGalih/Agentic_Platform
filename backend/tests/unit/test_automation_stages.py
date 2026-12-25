"""The stage machine of an automation (docs/phase-6/DESIGN.md section 5.4)."""

from __future__ import annotations

import itertools

import pytest
from app.domains.automations.stages import (
    APPROVAL_EXPIRED,
    Command,
    Evidence,
    Stage,
    StageChanged,
    next_stage,
)

OFF, TRIAL, ACTIVE, SUSPENDED = Stage.OFF, Stage.TRIAL, Stage.ACTIVE, Stage.SUSPENDED
ALLOWED = {
    (OFF, Command.START_TRIAL): TRIAL,
    (SUSPENDED, Command.START_TRIAL): TRIAL,
    (TRIAL, Command.ACTIVATE): ACTIVE,
    (TRIAL, Command.RENEW): TRIAL,
    (ACTIVE, Command.RENEW): ACTIVE,
    (OFF, Command.STOP): OFF,
    (TRIAL, Command.STOP): OFF,
    (ACTIVE, Command.STOP): OFF,
    (SUSPENDED, Command.STOP): OFF,
    (TRIAL, Command.SUSPEND): SUSPENDED,
    (ACTIVE, Command.SUSPEND): SUSPENDED,
}


@pytest.mark.parametrize(("stage", "command"), [*itertools.product(Stage, Command)])
def test_stage_table(stage: Stage, command: Command) -> None:
    before = (ACTIVE, "LOW_USE") if stage is SUSPENDED else (None, None)
    if (stage, command) in ALLOWED:
        assert next_stage(stage, command, *before) is ALLOWED[stage, command]
    else:
        with pytest.raises(StageChanged) as refused:
            next_stage(stage, command, *before)
        assert (refused.value.status_code, refused.value.code) == (409, "AUTOMATION_STAGE_CHANGED")


@pytest.mark.parametrize("before", [TRIAL, ACTIVE])
def test_only_an_expired_consent_is_renewed_to_the_former_stage(before: Stage) -> None:
    assert next_stage(SUSPENDED, Command.RENEW, before, APPROVAL_EXPIRED) is before
    with pytest.raises(StageChanged):
        next_stage(SUSPENDED, Command.RENEW, before, "THREE_FAILURES")


@pytest.mark.parametrize(
    ("evidence", "enough"),
    [
        (Evidence(needed=3, done=2), False),
        (Evidence(needed=3, done=3), True),
        (Evidence(needed=6, done=5, used=5, needed_percent=50), False),
        (Evidence(needed=6, done=6, used=3, needed_percent=50), True),
        (Evidence(needed=6, done=6, used=2, needed_percent=50), False),
        (Evidence(needed=6, done=51, used=25, needed_percent=50), False),  # 49.02 %
        (Evidence(needed=6, done=0, used=0, needed_percent=50), False),
        (Evidence(needed=6, done=6, used=6, needed_percent=50, violated=True), False),
    ],
)
def test_the_evidence_of_a_trial(evidence: Evidence, enough: bool) -> None:
    assert evidence.enough is enough
