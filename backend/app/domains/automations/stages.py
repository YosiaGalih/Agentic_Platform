"""The stages of an automation and what moves it between them (docs/phase-6/DESIGN.md section 5.4).

People start a trial, activate, renew and stop; only the scheduler suspends. The database holds every role to
the same moves (``app.guard_automation``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from app.core.errors import Conflict

CONSENT_LASTS = timedelta(days=90)
APPROVAL_EXPIRED = "APPROVAL_EXPIRED"  # the one suspension that a renewal lifts, back to the former stage

SUCCESSES_NEEDED = 3
RATED_NEEDED = 6
USED_PERCENT_NEEDED = 50


class Stage(StrEnum):
    OFF = "OFF"
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"

    @property
    def live(self) -> bool:
        return self in (Stage.TRIAL, Stage.ACTIVE)


class Command(StrEnum):
    START_TRIAL = "START_TRIAL"
    ACTIVATE = "ACTIVATE"
    RENEW = "RENEW"
    STOP = "STOP"
    SUSPEND = "SUSPEND"  # the scheduler's


class StageChanged(Conflict):
    code = "AUTOMATION_STAGE_CHANGED"
    message = "The automation is no longer in that stage. Reload and try again."


def next_stage(
    current: Stage,
    command: Command,
    before_suspension: Stage | None = None,
    suspension_reason: str | None = None,
) -> Stage:
    match command, current:
        case Command.STOP, _:
            return Stage.OFF
        case Command.START_TRIAL, Stage.OFF | Stage.SUSPENDED:
            return Stage.TRIAL
        case Command.ACTIVATE, Stage.TRIAL:
            return Stage.ACTIVE
        case Command.RENEW, Stage.TRIAL | Stage.ACTIVE:
            return current
        case Command.RENEW, Stage.SUSPENDED if (
            suspension_reason == APPROVAL_EXPIRED and before_suspension is not None
        ):
            return before_suspension
        case Command.SUSPEND, Stage.TRIAL | Stage.ACTIVE:
            return Stage.SUSPENDED
    raise StageChanged()


@dataclass(frozen=True)
class Evidence:
    """What a trial has shown so far, against what activation needs: periods that went well, or for an
    automation that uses AI its rated ideas and how many of them were used. ``other`` counts the rated ideas
    of another model or prompt, which say nothing about this one."""

    needed: int
    done: int
    used: int | None = None
    needed_percent: int | None = None
    violated: bool = False
    other: int = 0

    @property
    def missing(self) -> list[str]:
        """What activation still lacks, in words; nobody can skip it, the Owner included."""
        found = []
        if self.done < self.needed:
            what = "kali berhasil" if self.needed_percent is None else "ide dinilai"
            aside = f" ({self.other} dari model atau instruksi lain tidak dihitung)" if self.other else ""
            found.append(f"{self.done} dari {self.needed} {what}{aside}")
        if self.needed_percent is not None and self.done:
            used = (self.used or 0) * 100
            if used < self.needed_percent * self.done:
                found.append(f"{used // self.done} % ide dipakai, minimal {self.needed_percent} %")
        if self.violated:
            found.append("ada usulan di luar daftar tool atau tanpa izin")
        return found

    @property
    def enough(self) -> bool:
        return not self.missing
