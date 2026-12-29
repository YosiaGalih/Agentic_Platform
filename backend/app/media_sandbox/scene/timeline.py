"""The scenes in frames. A video lasts exactly as long as its scenes together: while a scene enters, the scene
before runs on underneath instead of being cut short."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.media_sandbox.scene.model import SceneItem
from app.media_sandbox.scene.motion import ease

FRAMES_PER_SECOND: Final = 30
STILLS_PER_SCENE: Final = 3
_STILL_AT: Final = (0.2, 0.55, 0.92)  # shares of the part of a scene that shows it alone


@dataclass(frozen=True, slots=True)
class Entry:
    scene: int
    start: int  # frames
    frames: int
    kind: str
    overlap: int  # frames of its transition


@dataclass(frozen=True, slots=True)
class Timeline:
    entries: tuple[Entry, ...]
    frame_count: int

    @property
    def seconds(self) -> float:
        return self.frame_count / FRAMES_PER_SECOND


@dataclass(frozen=True, slots=True)
class Shown:
    """A scene in one frame: its own time, and how far it has entered (1 is all the way)."""

    scene: int
    t: float
    kind: str
    progress: float


def timeline(scenes: Sequence[SceneItem]) -> Timeline:
    entries: list[Entry] = []
    start = 0
    elapsed = 0.0
    for index, scene in enumerate(scenes):
        elapsed += scene.seconds
        end = round(elapsed * FRAMES_PER_SECOND)  # from the running total: rounding does not add up
        transition = scene.data.transition
        overlap = 0
        if index and transition.kind != "cut" and transition.seconds is not None:
            overlap = min(round(transition.seconds * FRAMES_PER_SECOND), end - start - 1)
        entries.append(Entry(index, start, end - start, transition.kind if overlap else "cut", overlap))
        start = end
    return Timeline(tuple(entries), start)


def at(plan: Timeline, frame: int) -> tuple[Shown, ...]:
    """The scenes to draw for a frame, the one underneath first."""
    index = next(i for i, entry in enumerate(plan.entries) if frame < entry.start + entry.frames)
    entry = plan.entries[index]
    t = (frame - entry.start) / FRAMES_PER_SECOND
    if frame - entry.start >= entry.overlap:
        return (Shown(index, t, "cut", 1.0),)
    before = plan.entries[index - 1]
    return (
        Shown(index - 1, (frame - before.start) / FRAMES_PER_SECOND, "cut", 1.0),
        Shown(index, t, entry.kind, ease("in_out", (frame - entry.start) / entry.overlap)),
    )


def still_times(entry: Entry) -> tuple[float, ...]:
    """When a scene is looked at: three moments in which it is on screen alone."""
    alone = entry.frames - entry.overlap
    return tuple((entry.overlap + alone * share) / FRAMES_PER_SECOND for share in _STILL_AT)
