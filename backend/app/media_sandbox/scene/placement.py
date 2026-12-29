"""Where the copies of a ``repeat`` and the ``particles`` of a group are. Every random number comes from the
seed in the data, so the same data gives the same places on every machine."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Final

from app.media_sandbox.scene.model import Particles, Repeat

_FADE_IN_SECONDS: Final = 0.4
_BURST_SECONDS: Final = 1.8


@dataclass(frozen=True, slots=True)
class Copy:
    x: float
    y: float
    rotate: float = 0.0
    scale: float = 1.0


def _generator(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  # nosec B311 - places in a drawing, nothing secret


def copies(repeat: Repeat) -> tuple[Copy, ...]:
    """The places of a repeat, the ones further back first."""
    generator = _generator(repeat.seed)
    step = repeat.step or (0.0, 0.0)
    placed: list[Copy] = []
    for index in range(repeat.count):
        rotate = 0.0
        match repeat.layout:
            case "row":
                x, y = index * step[0], index * step[1]
            case "grid":
                columns = repeat.columns or 1
                x, y = index % columns * step[0], index // columns * step[1]
            case "ring":
                turn = index / repeat.count * 360
                x = math.sin(math.radians(turn)) * (repeat.radius or 0.0)
                y = -math.cos(math.radians(turn)) * (repeat.radius or 0.0)
                rotate = turn if repeat.turn else 0.0
            case _:
                left, top, width, height = repeat.area or (0.0, 0.0, 0.0, 0.0)
                x, y = left + generator.random() * width, top + generator.random() * height
        jitter = repeat.jitter
        placed.append(
            Copy(
                repeat.x + x + generator.uniform(-1, 1) * jitter.x,
                repeat.y + y + generator.uniform(-1, 1) * jitter.y,
                rotate + generator.uniform(-1, 1) * jitter.rotate,
                1 + generator.uniform(-1, 1) * jitter.scale,
            )
        )
    if repeat.layout == "scatter":
        placed.sort(key=lambda copy: copy.y)  # a pile: what lies lower lies in front
    return tuple(placed)


@dataclass(frozen=True, slots=True)
class Grain:
    """The fixed properties of one particle: numbers from 0 to 1 and a phase."""

    across: float
    along: float
    depth: float
    phase: float


@dataclass(frozen=True, slots=True)
class Speck:
    """One particle at one time."""

    x: float
    y: float
    size: float
    rotate: float
    opacity: float


def grains(group: Particles) -> tuple[Grain, ...]:
    generator = _generator(group.seed)
    return tuple(
        Grain(generator.random(), generator.random(), generator.random(), generator.random() * math.tau)
        for _ in range(group.count)
    )


def specks(group: Particles, made: tuple[Grain, ...], t: float) -> list[Speck]:
    """Where the particles are at ``t``. Before ``at`` there are none."""
    age = t - group.at
    if age < 0:
        return []
    arrived = min(1.0, age / _FADE_IN_SECONDS) if group.at > 0 and group.motion != "burst" else 1.0
    left, top, width, height = group.area
    small, large = group.size
    found: list[Speck] = []
    for grain in made:
        speed = group.speed * (0.6 + 0.8 * grain.depth)
        x = left + grain.across * width
        opacity = arrived
        match group.motion:
            case "fall":
                x += math.sin(t * 1.2 + grain.phase) * 14
                y = top + (grain.along * height + age * speed) % height if height else top
            case "rise":
                x += math.sin(t * 1.5 + grain.phase) * 12
                y = top + height - ((grain.along * height + age * speed) % height if height else 0)
                opacity *= min(1.0, (y - top) / (height * 0.25 + 1))
            case "burst":
                distance = speed * 4 * (1 - math.exp(-2.2 * age))
                x = left + width / 2 + math.cos(grain.phase) * distance
                y = top + height / 2 + math.sin(grain.phase) * distance + 220 * age * age
                opacity *= max(0.0, 1 - age / _BURST_SECONDS) if age > 0 else 0.0
            case _:
                x += math.cos(t * 0.5 + grain.phase) * 18
                y = top + grain.along * height + math.sin(t * 0.7 + grain.phase) * 18
                opacity *= 0.6 + 0.4 * math.sin(t * 1.3 + grain.phase)
        if opacity > 0:
            spin = math.degrees(grain.phase) + t * group.spin * (1 if grain.depth > 0.5 else -1)
            found.append(Speck(x, y, small + (large - small) * grain.depth, spin, opacity))
    return found


def reach(group: Particles) -> tuple[float, float, float, float]:
    """The left, top, right and bottom the middles of the particles stay in, generously."""
    left, top, width, height = group.area
    if group.motion == "burst":
        far = group.speed * 1.4 * 4
        middle_x, middle_y = left + width / 2, top + height / 2
        return middle_x - far, middle_y - far, middle_x + far, middle_y + far + 220 * _BURST_SECONDS**2
    return left - 20, top - 20, left + width + 20, top + height + 20
