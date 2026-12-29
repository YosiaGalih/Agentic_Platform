"""Values over time. Time comes only from the frame number, so the same frame is always the same picture."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from itertools import pairwise
from typing import Final

from app.media_sandbox.scene.model import KeyFrame

EASES: Final[Mapping[str, Callable[[float], float]]] = {
    "linear": lambda u: u,
    "in": lambda u: u**3,
    "out": lambda u: 1 - (1 - u) ** 3,
    "in_out": lambda u: u * u * (3 - 2 * u),
    "back": lambda u: 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2,
    "bounce": lambda u: 1 - abs(math.cos(u * math.pi * 2.5)) * (1 - u) ** 2,
    "hold": lambda u: 0.0 if u < 1 else 1.0,
}


def ease(name: str, u: float) -> float:
    return EASES[name](min(1.0, max(0.0, u)))


def value_at(track: float | tuple[KeyFrame, ...], t: float) -> float:
    """The value of a track at ``t``: held before its first and after its last key frame."""
    if isinstance(track, int | float):
        return float(track)
    if t < track[0].t:
        return track[0].value
    for before, after in pairwise(track):
        if t < after.t:
            share = (t - before.t) / (after.t - before.t)
            return before.value + (after.value - before.value) * ease(after.ease, share)
    return track[-1].value


def swing(amount: float, rate: float, phase: float, t: float) -> float:
    return amount * math.sin(t * rate * math.tau + phase)
