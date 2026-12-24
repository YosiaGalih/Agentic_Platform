"""Typed storyboards (docs/phase-2/DESIGN.md section 7): the timeline a render is built from.

A storyboard is data, never code. Whoever wrote it (a person through the API, or from Task 10 an agent's
tool call, which is model output), it is checked twice:

- **Shape** (``StoryboardSpec``): unknown fields, types, ranges, the overlay text, and the rules that need
  no data (an IMAGE scene has a duration and no trim, a VIDEO scene the opposite, ``in_s < out_s``, the
  first scene starts with a cut). Seconds and volumes become ``Decimal`` hundredths (half up), so the
  stored storyboard, its hash and the render all use the same numbers. Booleans and strings are not
  numbers.
- **Fit** (``validate_storyboard``): every scene and the music use a current, usable version of an asset
  selected for the project, of the right kind; trims stay inside the clip; every scene lasts at least
  0.5 s and is longer than the crossfades into and out of it; the video lasts at most 180 s once
  crossfades overlap; the music fades fit the music actually played; the inputs fit the render limit.
  All failures are reported together, each with its field path (``scenes.3.out_s``), as a 409
  ``STORYBOARD_INVALID``.

A ``transition`` is how a scene follows the previous one: ``CROSSFADE`` overlaps the two by ``transition_s``
seconds. ``transition_s`` is ignored for a cut.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    PlainValidator,
    WithJsonSchema,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.errors import Conflict, FieldError
from app.core.text import TextRejected, clean_visible_text
from app.domains.agents.canonical import payload_hash
from app.domains.creative.catalog import CatalogEntry
from app.domains.creative.profiles import RenderProfile
from app.domains.media.limits import MAX_VIDEO_SECONDS, MediaLimits

HUNDREDTH = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_SCENES = 30
MAX_TOTAL_SECONDS = Decimal(180)
MIN_SCENE_SECONDS = Decimal("0.5")
TEXT_MAX_LENGTH = 120
TEXT_MAX_LINES = 2
MAX_FIELD_ERRORS = 50


# ---------------------------------------------------------------------- numbers
def _hundredths(minimum: str, maximum: str) -> Callable[[Any], Decimal]:
    low, high = Decimal(minimum), Decimal(maximum)

    def validate(value: Any) -> Decimal:
        if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
            raise PydanticCustomError("decimal_type", "Input should be a number")
        if (isinstance(value, float) and not math.isfinite(value)) or (
            isinstance(value, Decimal) and not value.is_finite()
        ):
            raise PydanticCustomError("finite_number", "Input should be a finite number")
        number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        # Far out of range is rejected before rounding, which would need more digits than the context has.
        if number < low - 1 or number > high + 1:
            raise _out_of_range(number, low, high)
        number = number.quantize(HUNDREDTH, rounding=ROUND_HALF_UP)
        if not low <= number <= high:
            raise _out_of_range(number, low, high)
        return number

    return validate


def _out_of_range(number: Decimal, low: Decimal, high: Decimal) -> PydanticCustomError:
    if number < low:
        return PydanticCustomError(
            "greater_than_equal", "Input should be greater than or equal to {ge}", {"ge": float(low)}
        )
    return PydanticCustomError(
        "less_than_equal", "Input should be less than or equal to {le}", {"le": float(high)}
    )


_AS_NUMBER = PlainSerializer(float, return_type=float, when_used="json")


def _number_schema(minimum: str, maximum: str) -> WithJsonSchema:
    return WithJsonSchema({"type": "number", "minimum": float(minimum), "maximum": float(maximum)})


_TRIM_MAX = str(MAX_VIDEO_SECONDS)  # the longest video an upload may be (configuration can only lower it)
TrimSeconds = Annotated[
    Decimal, PlainValidator(_hundredths("0", _TRIM_MAX)), _AS_NUMBER, _number_schema("0", _TRIM_MAX)
]
ImageSeconds = Annotated[
    Decimal, PlainValidator(_hundredths("0.5", "60")), _AS_NUMBER, _number_schema("0.5", "60")
]
TransitionSeconds = Annotated[
    Decimal, PlainValidator(_hundredths("0.25", "2")), _AS_NUMBER, _number_schema("0.25", "2")
]
FadeSeconds = Annotated[Decimal, PlainValidator(_hundredths("0", "5")), _AS_NUMBER, _number_schema("0", "5")]
Volume = Annotated[Decimal, PlainValidator(_hundredths("0", "1")), _AS_NUMBER, _number_schema("0", "1")]


# ---------------------------------------------------------------------- shape
def _overlay_text(value: str) -> str:
    try:
        return clean_visible_text(value, max_length=TEXT_MAX_LENGTH, max_lines=TEXT_MAX_LINES)
    except TextRejected as exc:
        raise PydanticCustomError(exc.code, "The overlay text is not allowed.") from exc


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TextOverlay(_Spec):
    """Plain text drawn over the scene: at most 120 characters on at most 2 lines, nothing invisible."""

    content: Annotated[str, Field(max_length=1000), AfterValidator(_overlay_text)]
    position: Literal["TOP", "CENTER", "BOTTOM"]
    size: Literal["S", "M", "L"]


class Scene(_Spec):
    """One clip of the timeline. VIDEO scenes take an optional trim (``in_s``/``out_s``, the whole clip by
    default); IMAGE scenes a ``duration_s``. ``transition`` is how the scene follows the previous one."""

    asset_version_id: uuid.UUID
    kind: Literal["VIDEO", "IMAGE"]
    in_s: TrimSeconds | None = None
    out_s: TrimSeconds | None = None
    duration_s: ImageSeconds | None = None
    fit: Literal["FIT", "FILL"]
    keep_audio: Annotated[bool, Field(strict=True)]
    audio_volume: Volume
    transition: Literal["CUT", "CROSSFADE"]
    transition_s: TransitionSeconds
    text: TextOverlay | None = None

    @model_validator(mode="after")
    def _timing_fits_the_kind(self) -> Scene:
        if self.kind == "IMAGE":
            if self.duration_s is None:
                raise PydanticCustomError("duration_required", "An IMAGE scene needs duration_s.")
            if self.in_s is not None or self.out_s is not None:
                raise PydanticCustomError("trim_not_allowed", "An IMAGE scene has no in_s or out_s.")
        else:
            if self.duration_s is not None:
                raise PydanticCustomError(
                    "duration_not_allowed", "A VIDEO scene is trimmed with in_s and out_s, not duration_s."
                )
            if self.out_s is not None and (self.in_s or ZERO) >= self.out_s:
                raise PydanticCustomError("out_not_after_in", "out_s must be later than in_s.")
        return self


class Music(_Spec):
    """A music track under the whole video, cut at its end."""

    asset_version_id: uuid.UUID
    volume: Volume
    fade_in_s: FadeSeconds
    fade_out_s: FadeSeconds


class StoryboardSpec(_Spec):
    """The timeline of a video (docs/phase-2/DESIGN.md section 7)."""

    profile: RenderProfile
    scenes: Annotated[list[Scene], Field(min_length=1, max_length=MAX_SCENES)]
    music: Music | None = None

    @field_validator("scenes")
    @classmethod
    def _starts_with_a_cut(cls, scenes: list[Scene]) -> list[Scene]:
        if scenes and scenes[0].transition != "CUT":
            raise PydanticCustomError(
                "first_scene_crossfade", "The first scene has no scene before it to crossfade from."
            )
        return scenes


def spec_document(spec: StoryboardSpec) -> dict[str, Any]:
    """The stored form: JSON numbers, ids as strings, every field present."""
    return spec.model_dump(mode="json")


def storyboard_hash(spec: StoryboardSpec) -> str:
    """SHA-256 of the canonical JSON of the checked storyboard: the same for the same timeline, whatever
    the key order, the number formatting or optional fields given as null."""
    return payload_hash(spec_document(spec))


# ---------------------------------------------------------------------- fit
class StoryboardInvalid(Conflict):
    """The storyboard does not fit the project's assets or the render limits."""

    def __init__(self, errors: list[FieldError]) -> None:
        super().__init__(
            "The storyboard does not fit the project's assets or the render limits.",
            code="STORYBOARD_INVALID",
            field_errors=errors[:MAX_FIELD_ERRORS],
        )


@dataclass(frozen=True, slots=True)
class SceneTiming:
    start_s: Decimal  # where the scene starts in its source (0 for an image)
    length_s: Decimal  # how long it plays, crossfades included


@dataclass(frozen=True, slots=True)
class ValidatedStoryboard:
    total_duration_s: Decimal  # the scenes minus the crossfade overlaps
    input_bytes: int  # every distinct input version, music included
    timings: tuple[SceneTiming, ...]


def validate_storyboard(
    spec: StoryboardSpec,
    catalog: Mapping[uuid.UUID, CatalogEntry],
    *,
    project_id: uuid.UUID,
    limits: MediaLimits,
) -> ValidatedStoryboard:
    """Check that the storyboard fits the project's catalog and the render limits (``StoryboardInvalid``)."""
    errors: list[FieldError] = []
    used: dict[uuid.UUID, CatalogEntry] = {}

    def usable(version_id: uuid.UUID, field: str) -> CatalogEntry | None:
        entry = catalog.get(version_id)
        # Unknown, of another unit, not selected and not current look the same: the catalog is all there is.
        code = "asset_not_in_project" if entry is None else unusable_reason(entry, project_id)
        if entry is None or code is not None:
            errors.append(FieldError(field=field, code=code or "asset_not_in_project"))
            return None
        used[entry.version_id] = entry
        return entry

    timings: list[SceneTiming | None] = []
    for index, scene in enumerate(spec.scenes):
        path = f"scenes.{index}"
        entry = usable(scene.asset_version_id, f"{path}.asset_version_id")
        if entry is not None and entry.kind != scene.kind:
            errors.append(FieldError(field=f"{path}.kind", code="kind_mismatch"))
            entry = None
        timings.append(None if entry is None else _timing(scene, entry, path, errors))

    fades = [
        scene.transition_s if index > 0 and scene.transition == "CROSSFADE" else ZERO
        for index, scene in enumerate(spec.scenes)
    ]
    for index, timing in enumerate(timings):
        if timing is None:
            continue
        overlap = fades[index] + (fades[index + 1] if index + 1 < len(fades) else ZERO)
        if overlap >= timing.length_s:
            errors.append(FieldError(field=f"scenes.{index}", code="crossfade_too_long"))

    total: Decimal | None = None
    known = [timing for timing in timings if timing is not None]
    if len(known) == len(timings):
        total = sum((timing.length_s for timing in known), ZERO) - sum(fades, ZERO)
        if total > MAX_TOTAL_SECONDS:
            errors.append(FieldError(field="scenes", code="total_too_long"))

    if spec.music is not None:
        music = usable(spec.music.asset_version_id, "music.asset_version_id")
        if music is not None and music.kind != "AUDIO":
            errors.append(FieldError(field="music.asset_version_id", code="kind_mismatch"))
        elif music is not None and music.duration_s is None:
            errors.append(FieldError(field="music.asset_version_id", code="asset_not_ready"))
        elif music is not None and music.duration_s is not None and total is not None:
            played = min(_floor(music.duration_s), total)
            if spec.music.fade_in_s + spec.music.fade_out_s > played:
                errors.append(FieldError(field="music", code="fades_too_long"))

    input_bytes = sum(entry.size_bytes for entry in used.values())
    if input_bytes > limits.render_max_input_bytes:
        errors.append(FieldError(field="scenes", code="inputs_too_large"))

    if errors or total is None:
        raise StoryboardInvalid(errors)
    return ValidatedStoryboard(
        total_duration_s=total,
        input_bytes=input_bytes,
        timings=tuple(timing for timing in timings if timing is not None),
    )


def unusable_reason(entry: CatalogEntry, project_id: uuid.UUID) -> str | None:
    """Why a selected asset cannot be used in the project's storyboards (None when it can)."""
    if entry.archived:
        return "asset_archived"
    if not entry.ready:
        return "asset_not_ready"
    if entry.bound_project_id is not None and entry.bound_project_id != project_id:
        return "asset_bound_to_other_project"
    return None


def _timing(scene: Scene, entry: CatalogEntry, path: str, errors: list[FieldError]) -> SceneTiming | None:
    if scene.kind == "IMAGE":
        if scene.duration_s is None:  # the model requires it; fail closed all the same
            errors.append(FieldError(field=f"{path}.duration_s", code="duration_required"))
            return None
        return SceneTiming(start_s=ZERO, length_s=scene.duration_s)
    if entry.duration_s is None:  # every READY video has its decoded duration
        errors.append(FieldError(field=f"{path}.asset_version_id", code="asset_not_ready"))
        return None
    start = scene.in_s if scene.in_s is not None else ZERO
    if scene.out_s is not None and scene.out_s > entry.duration_s:
        errors.append(FieldError(field=f"{path}.out_s", code="beyond_asset_duration"))
        return None
    end = scene.out_s if scene.out_s is not None else _floor(entry.duration_s)
    if start >= end:  # only without out_s: the model already ordered in_s and out_s
        errors.append(FieldError(field=f"{path}.in_s", code="beyond_asset_duration"))
        return None
    if end - start < MIN_SCENE_SECONDS:
        errors.append(FieldError(field=path, code="scene_too_short"))
        return None
    return SceneTiming(start_s=start, length_s=end - start)


def _floor(seconds: Decimal) -> Decimal:
    """Hundredths, never past the end of the media."""
    return seconds.quantize(HUNDREDTH, rounding=ROUND_DOWN)
