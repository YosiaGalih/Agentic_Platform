"""The shape of scene data (docs/phase-7/SCENE_FORMAT.md) and the limits a single value has.

This is the authority on what a model may write: the provider's structured output cannot describe data that
nests in itself, so every answer is read with these models. Unknown fields, numbers that are not finite or not
within ±10,000, and lists over their limit are refused. ``rules`` checks what needs more than one value:
names, counts, sizes. Nothing here can hold code, an address or a file name.

Coordinates are pixels with the origin at the top left, angles are degrees, times are seconds from the start
of the scene."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from itertools import pairwise
from typing import Annotated, Any, Final, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    StringConstraints,
    Tag,
    model_validator,
)

from app.media_sandbox.scene.path import parse_path, same_commands

SIZES: Final[Mapping[str, tuple[int, int]]] = {
    "vertical": (1080, 1920),
    "landscape": (1920, 1080),
    "square": (1080, 1080),
}
MAX_SCENES: Final = 12
MIN_SCENE_SECONDS: Final = 2.0
MAX_SCENE_SECONDS: Final = 12.0
MIN_VIDEO_SECONDS: Final = 5.0
MAX_VIDEO_SECONDS: Final = 60.0
MAX_KEY_FRAMES: Final = 24
MAX_BLUR: Final = 120.0
MAX_TEXT_CHARACTERS: Final = 80
MAX_TEXT_LINES: Final = 4
MAX_GROUP_PARTICLES: Final = 120
MAX_REPEATS: Final = 200
MAX_SYMBOLS: Final = 32
MIN_TRANSITION_SECONDS: Final = 0.3
MAX_TRANSITION_SECONDS: Final = 1.2

Format = Literal["vertical", "landscape", "square"]
Purpose = Literal["social", "stock"]
Ease = Literal["linear", "in", "out", "in_out", "back", "bounce", "hold"]
FontName = Literal["grotesk", "grotesk-medium", "sans", "sans-bold", "serif", "serif-black", "hand"]
Blend = Literal["normal", "multiply", "screen", "overlay", "add", "soft_light"]

Number = Annotated[float, Field(ge=-10_000, le=10_000, allow_inf_nan=False)]
Length = Annotated[float, Field(ge=0, le=10_000, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Seconds = Annotated[float, Field(ge=0, le=60, allow_inf_nan=False)]
Blur = Annotated[float, Field(ge=0, le=MAX_BLUR, allow_inf_nan=False)]
Seed = Annotated[int, Field(ge=0, le=2**31 - 1)]
Point = tuple[Number, Number]
Area = tuple[Number, Number, Length, Length]
Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,39}$")]
Hex = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
# A palette name or six or eight hexadecimal digits, then optionally "/" and an opacity from 0 to 1.
Color = Annotated[
    str,
    StringConstraints(
        pattern=r"^(?:#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?|[A-Za-z][A-Za-z0-9_-]{0,39})"
        r"(?:/(?:0(?:\.[0-9]{1,4})?|1(?:\.0{1,4})?|\.[0-9]{1,4}))?$"
    ),
]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


# ---------------------------------------------------------------- values that move
class KeyFrame(NamedTuple):
    """``[t, value, ease]``: the value at ``t``; ``ease`` is how it arrives there."""

    t: Seconds
    value: Number
    ease: Ease = "in_out"


def _forward(keys: tuple[Any, ...]) -> tuple[Any, ...]:
    if any(later[0] < earlier[0] for earlier, later in pairwise(keys)):
        raise ValueError("key frames go forward in time")
    return keys


Track = Annotated[
    tuple[KeyFrame, ...], Field(min_length=1, max_length=MAX_KEY_FRAMES), AfterValidator(_forward)
]


def _track_or_number(value: object) -> str:
    return "keys" if isinstance(value, list | tuple) else "number"


Animated = Annotated[
    Annotated[Number, Tag("number")] | Annotated[Track, Tag("keys")], Discriminator(_track_or_number)
]


# ---------------------------------------------------------------- paint
Stops = Annotated[tuple[tuple[Unit, Color], ...], Field(min_length=2, max_length=8), AfterValidator(_forward)]


class LinearGradient(_Data):
    type: Literal["linear"]
    from_: Point = Field(alias="from")
    to: Point
    stops: Stops


class RadialGradient(_Data):
    type: Literal["radial"]
    at: Point
    r: Annotated[float, Field(gt=0, le=10_000, allow_inf_nan=False)]
    stops: Stops


def _paint_kind(value: object) -> str | None:
    if isinstance(value, str):
        return "colour"
    kind = value.get("type") if isinstance(value, dict) else getattr(value, "type", None)
    return kind if isinstance(kind, str) else None


Paint = Annotated[
    Annotated[Color, Tag("colour")]
    | Annotated[LinearGradient, Tag("linear")]
    | Annotated[RadialGradient, Tag("radial")],
    Discriminator(_paint_kind),
]


class Stroke(_Data):
    paint: Paint
    width: Annotated[float, Field(gt=0, le=400, allow_inf_nan=False)]
    dash: tuple[Annotated[float, Field(ge=1, le=2_000)], Annotated[float, Field(ge=1, le=2_000)]] | None = (
        None
    )


# ---------------------------------------------------------------- shapes
class _Drawn(_Data):
    """A shape that is filled, outlined or both."""

    fill: Paint | None = None
    stroke: Stroke | None = None
    opacity: Animated = 1.0
    blur: Blur = 0.0
    draw: Animated | None = None  # 0 to 1: only that part of the outline

    @model_validator(mode="after")
    def _visible(self) -> Self:
        if self.fill is None and self.stroke is None:
            raise ValueError("a shape needs a fill or a stroke")
        if self.draw is not None and self.stroke is None:
            raise ValueError("draw needs a stroke")
        return self


class RectGeometry(_Data):
    type: Literal["rect"]
    x: Number = 0.0
    y: Number = 0.0
    w: Length
    h: Length
    r: Length = 0.0


class EllipseGeometry(_Data):
    type: Literal["ellipse"]
    x: Number = 0.0
    y: Number = 0.0
    rx: Length
    ry: Length


def _readable_path(data: str) -> str:
    parse_path(data)
    return data


PathData = Annotated[str, AfterValidator(_readable_path)]


class MorphKey(NamedTuple):
    t: Seconds
    d: PathData
    ease: Ease = "in_out"


class PathGeometry(_Data):
    type: Literal["path"]
    d: PathData | None = None
    morph: (
        Annotated[
            tuple[MorphKey, ...], Field(min_length=1, max_length=MAX_KEY_FRAMES), AfterValidator(_forward)
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _one_drawing(self) -> Self:
        if (self.d is None) == (self.morph is None):
            raise ValueError("a path has either d or morph")
        if self.morph is not None:
            first = parse_path(self.morph[0].d)
            if not all(same_commands(first, parse_path(key.d)) for key in self.morph[1:]):
                raise ValueError("every drawing of a morph has the same commands")
        return self


class WaveGeometry(_Data):
    """The surface of a liquid: filled from ``level`` down to ``y + h``."""

    type: Literal["wave"]
    x: Number = 0.0
    y: Number = 0.0
    w: Length
    h: Length
    level: Animated
    amount: Animated = 8.0


class Rect(RectGeometry, _Drawn):
    pass


class Ellipse(EllipseGeometry, _Drawn):
    pass


class PathShape(PathGeometry, _Drawn):
    pass


class Wave(WaveGeometry, _Drawn):
    pass


def _written(value: str) -> str:
    if not value.strip():
        raise ValueError("a text is not empty")
    if value.count("\n") >= MAX_TEXT_LINES:
        raise ValueError(f"a text has at most {MAX_TEXT_LINES} lines")
    return value


class Text(_Data):
    type: Literal["text"]
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARACTERS), AfterValidator(_written)]
    x: Number
    y: Number  # the baseline of the first line
    size: Annotated[float, Field(ge=8, le=800, allow_inf_nan=False)]
    font: FontName
    fill: Paint
    opacity: Animated = 1.0
    align: Literal["left", "center", "right"] = "center"
    max_width: Annotated[float, Field(ge=40, le=4_000, allow_inf_nan=False)] | None = None
    line_height: Annotated[float, Field(ge=0.8, le=2, allow_inf_nan=False)] = 1.12
    reveal: Literal["none", "words", "rise", "letters", "type", "fade", "pop"] = "none"
    at: Seconds = 0.0


class SymbolUse(_Data):
    type: Literal["symbol"]
    id: Name
    x: Number = 0.0
    y: Number = 0.0
    scale: Animated = 1.0
    rotate: Animated = 0.0
    opacity: Animated = 1.0
    flip: bool = False
    variant: Name | None = None
    tint: Annotated[dict[Name, Color], Field(max_length=14)] = Field(default_factory=dict)
    start: Seconds = 0.0  # its own movements begin this much later


class Particles(_Data):
    type: Literal["particles"]
    count: Annotated[int, Field(ge=1, le=MAX_GROUP_PARTICLES)]
    area: Area
    motion: Literal["drift", "fall", "rise", "burst"] = "drift"
    size: tuple[
        Annotated[float, Field(ge=0.5, le=400, allow_inf_nan=False)],
        Annotated[float, Field(ge=0.5, le=400, allow_inf_nan=False)],
    ] = (6.0, 20.0)
    speed: Annotated[float, Field(ge=0, le=2_000, allow_inf_nan=False)] = 60.0
    seed: Seed = 1
    at: Seconds = 0.0
    spin: Annotated[float, Field(ge=-720, le=720, allow_inf_nan=False)] = 40.0
    blur: Annotated[float, Field(ge=0, le=40, allow_inf_nan=False)] = 0.0
    opacity: Animated = 1.0
    fill: Paint | None = None
    symbol: Name | None = None

    @model_validator(mode="after")
    def _made_of_something(self) -> Self:
        if (self.fill is None) == (self.symbol is None):
            raise ValueError("particles have either a fill or a symbol")
        if self.size[0] > self.size[1]:
            raise ValueError("the size of particles goes from small to large")
        return self


class Jitter(_Data):
    """How far a copy may be from its place; the same seed always gives the same places."""

    x: Length = 0.0
    y: Length = 0.0
    rotate: Annotated[float, Field(ge=0, le=180, allow_inf_nan=False)] = 0.0
    scale: Unit = 0.0


Repeatable = Annotated[Rect | Ellipse | PathShape | Wave | SymbolUse, Field(discriminator="type")]


class Repeat(_Data):
    """One shape many times: in a row, a grid, a ring, or scattered over an area."""

    type: Literal["repeat"]
    of: Repeatable
    count: Annotated[int, Field(ge=2, le=MAX_REPEATS)]
    layout: Literal["row", "grid", "ring", "scatter"]
    x: Number = 0.0
    y: Number = 0.0
    step: Point | None = None
    columns: Annotated[int, Field(ge=1, le=MAX_REPEATS)] | None = None
    radius: Length | None = None
    turn: bool = False
    area: Area | None = None
    seed: Seed = 1
    jitter: Jitter = Field(default_factory=Jitter)

    @model_validator(mode="after")
    def _placed(self) -> Self:
        needed = {
            "row": ("step",),
            "grid": ("step", "columns"),
            "ring": ("radius",),
            "scatter": ("area",),
        }[self.layout]
        for field in needed:
            if getattr(self, field) is None:
                raise ValueError(f"a {self.layout} needs {field}")
        return self


Shape = Annotated[
    Rect | Ellipse | PathShape | Wave | Text | SymbolUse | Particles | Repeat, Field(discriminator="type")
]
Outline = Annotated[RectGeometry | EllipseGeometry | PathGeometry | WaveGeometry, Field(discriminator="type")]


# ---------------------------------------------------------------- layers, symbols, scenes
class Movement(_Data):
    x: Animated | None = None
    y: Animated | None = None
    scale: Animated | None = None
    scale_x: Animated | None = None
    scale_y: Animated | None = None
    rotate: Animated | None = None
    opacity: Animated | None = None


class Swing(NamedTuple):
    """``[amount, cycles per second, phase]`` of a small endless movement."""

    amount: Number
    rate: Annotated[float, Field(ge=0, le=20, allow_inf_nan=False)]
    phase: Number = 0.0


class Wiggle(_Data):
    x: Swing | None = None
    y: Swing | None = None
    rotate: Swing | None = None
    scale: Swing | None = None


class Shadow(_Data):
    dx: Annotated[float, Field(ge=-400, le=400, allow_inf_nan=False)] = 0.0
    dy: Annotated[float, Field(ge=-400, le=400, allow_inf_nan=False)] = 20.0
    blur: Blur
    color: Color


class Follow(_Data):
    """Moves the layer along an outline: ``at`` 0 is its start, 1 its end; ``turn`` points it forward."""

    d: PathData
    at: Animated
    turn: bool = False


class Layer(_Data):
    name: Name | None = None
    hidden: bool = False
    x: Number = 0.0
    y: Number = 0.0
    scale: Number = 1.0
    scale_x: Number = 1.0
    scale_y: Number = 1.0
    rotate: Number = 0.0
    opacity: Unit = 1.0
    pivot: Point = (0.0, 0.0)
    anim: Movement | None = None
    wiggle: Wiggle | None = None
    follow: Follow | None = None
    attach: Name | None = None
    blend: Blend = "normal"
    blur: Blur = 0.0
    shadow: Shadow | None = None
    clip: Outline | None = None
    shapes: tuple[Shape, ...] = ()
    layers: tuple[Layer, ...] = ()


class Variant(_Data):
    show: Annotated[tuple[Name, ...], Field(max_length=20)] = ()
    hide: Annotated[tuple[Name, ...], Field(max_length=20)] = ()


class Symbol(_Data):
    """A drawing around the origin that scenes use again, so that it looks the same everywhere."""

    layers: Annotated[tuple[Layer, ...], Field(min_length=1)]
    variants: Annotated[dict[Name, Variant], Field(max_length=8)] = Field(default_factory=dict)


Symbols = Annotated[dict[Name, Symbol], Field(max_length=MAX_SYMBOLS)]
Palette = Annotated[dict[Name, Hex], Field(min_length=4, max_length=14)]


class SymbolSet(_Data):
    symbols: Symbols


class Camera(_Data):
    zoom: Animated = 1.0
    x: Animated = 0.0
    y: Animated = 0.0


class Transition(_Data):
    """How a scene enters. The scene before keeps running underneath until the transition ends."""

    kind: Literal["cut", "fade", "slide_up", "slide_left", "circle", "wipe"] = "cut"
    seconds: (
        Annotated[float, Field(ge=MIN_TRANSITION_SECONDS, le=MAX_TRANSITION_SECONDS, allow_inf_nan=False)]
        | None
    ) = None

    @model_validator(mode="after")
    def _timed(self) -> Self:
        if self.kind != "cut" and self.seconds is None:
            raise ValueError(f"a {self.kind} needs seconds")
        return self


class SceneData(_Data):
    """What a model writes for one scene. Its length belongs to the plan, not to the drawing."""

    background: Paint
    camera: Camera = Field(default_factory=Camera)
    transition: Transition = Field(default_factory=Transition)
    layers: Annotated[tuple[Layer, ...], Field(min_length=1, max_length=60)]


class SceneItem(_Data):
    seconds: Annotated[float, Field(ge=MIN_SCENE_SECONDS, le=MAX_SCENE_SECONDS, allow_inf_nan=False)]
    data: SceneData


class SceneDocument(_Data):
    """A whole video as the sandbox draws it."""

    version: Literal[1]
    format: Format
    purpose: Purpose
    simulated: bool  # drawn with the mark "SIMULASI": the scenes come from the free simulator
    palette: Palette
    symbols: Symbols
    scenes: Annotated[tuple[SceneItem, ...], Field(min_length=1, max_length=MAX_SCENES)]

    @model_validator(mode="after")
    def _as_long_as_allowed(self) -> Self:
        total = round(sum(scene.seconds for scene in self.scenes), 3)
        if not MIN_VIDEO_SECONDS <= total <= MAX_VIDEO_SECONDS:
            raise ValueError(f"a video lasts {MIN_VIDEO_SECONDS:g} to {MAX_VIDEO_SECONDS:g} seconds")
        return self


def _short(value: Any) -> Any:
    """Whole numbers without ``.0``: every coordinate is a float, and most are whole."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _short(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_short(item) for item in value]
    return value


def canonical_json(data: BaseModel) -> bytes:
    """The stored form: defaults left out, keys sorted, no spaces. Equal data has equal bytes."""
    plain = data.model_dump(mode="json", by_alias=True, exclude_defaults=True)
    return json.dumps(
        _short(plain), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def fingerprint(data: BaseModel) -> str:
    return hashlib.sha256(canonical_json(data)).hexdigest()
