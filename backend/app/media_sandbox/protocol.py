"""Spool protocol, version 1, between the media dispatcher and the sandbox (docs/phase-2/DESIGN.md section 4).

Layout of one job, all names fixed or validated (``SafeName``)::

    <spool>/jobs/<job_id>/job.json      written last by the dispatcher (temporary file, then rename)
    <spool>/jobs/<job_id>/in/<input>    input files, written by the dispatcher
    <spool>/jobs/<job_id>/out/          created empty by the dispatcher; the sandbox writes its outputs here
    <spool>/jobs/<job_id>/claim         created by the sandbox with O_CREAT|O_EXCL: one sandbox per job
    <spool>/jobs/<job_id>/result.json   written last by the sandbox (temporary file, then rename)

    <spool>/jobs/<job_id>/work/         created by the sandbox for the intermediate files of a render, and
                                        removed by it when the render ends

Both sides validate what they read with these models: extra fields, another version, unsafe names, unknown
demuxers and limits above the ceilings of section 6 are refused. The sandbox builds each argv from the
validated values; a job file never contains a command, a path or an option.

A client preview (``PreviewStep``, Phase 4) is a job of its own too: a probe of the version, then the preview,
which re-encodes it at 720p with two watermark texts the sandbox writes itself and probes what it made.

A render (``RenderStep``) is a job of its own: its inputs are described from what the dispatcher stored when
each file was accepted, and its timeline is in whole milliseconds and percentages, so that the dispatcher's
``Decimal`` storyboard and the builder agree on every number. The QA of a render output (``QaStep``) runs in a
second job, after the probe and the decode of that output.

A scene document (Phase 7, ``app.media_sandbox.scene``) is drawn in a job of its own, once as a sheet of
stills (``SceneStillsStep``) and once as a video (``SceneVideoStep``). The document is an input file, never
part of ``job.json``; the video goes through the same QA as a render, without a sound stream. When a person
makes it final with music, ``SoundtrackStep`` puts the sound beside the pictures, which stay as they are."""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Final, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

PROTOCOL_VERSION: Final = 1
JOBS_DIR = "jobs"
JOB_FILE = "job.json"
RESULT_FILE = "result.json"
CLAIM_FILE = "claim"
INPUT_DIR = "in"
OUTPUT_DIR = "out"
WORK_DIR = "work"
RENDER_OUTPUT = "render.mp4"
STILLS_OUTPUT = "stills.jpg"
MAX_JOB_FILE_BYTES = 64 * 1024
MAX_RESULT_FILE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 4 * 1024**3
MAX_SCENE_DOCUMENT_BYTES = 512 * 1024
MAX_STILLS_BYTES = 1024 * 1024
MAX_SCENE_FINDINGS = 30  # per scene; a scene has at most eight texts

# Lower case, starts with a letter or digit, at most 64 characters, no path separator, no "..".
SAFE_NAME_PATTERN = r"^[a-z0-9][a-z0-9_.-]{0,63}$"
CODE_PATTERN = r"^[A-Z][A-Z0-9_]{0,59}$"


def _no_parent_reference(name: str) -> str:
    if ".." in name:
        raise ValueError("a name must not contain '..'")
    return name


SafeName = Annotated[str, StringConstraints(pattern=SAFE_NAME_PATTERN), AfterValidator(_no_parent_reference)]
Code = Annotated[str, StringConstraints(pattern=CODE_PATTERN)]
ToolName = Annotated[str, StringConstraints(pattern=r"^[a-z]{1,16}$")]
ToolVersion = Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")]

MediaKindName = Literal["VIDEO", "IMAGE", "AUDIO"]
# The demuxers of app.domains.media.declarations.FORMATS: the only ones the sandbox will ever use.
Demuxer = Literal["mov", "png_pipe", "jpeg_pipe", "mp3", "wav"]
DEMUXER_KINDS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "mov": frozenset({"VIDEO", "AUDIO"}),  # MP4/MOV video, M4A audio
        "png_pipe": frozenset({"IMAGE"}),
        "jpeg_pipe": frozenset({"IMAGE"}),
        "mp3": frozenset({"AUDIO"}),
        "wav": frozenset({"AUDIO"}),
    }
)


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SandboxLimits(_Message):
    """Media limits of section 6 for one job. The defaults are the ceilings: a job can only lower them."""

    video_max_seconds: int = Field(default=600, ge=1, le=600)
    video_max_long_side: int = Field(default=3840, ge=2, le=3840)
    video_max_short_side: int = Field(default=2160, ge=2, le=2160)
    video_max_fps: int = Field(default=60, ge=1, le=60)
    video_max_audio_streams: int = Field(default=2, ge=0, le=2)
    image_max_side: int = Field(default=8192, ge=2, le=8192)
    image_max_pixels: int = Field(default=40_000_000, ge=4, le=40_000_000)
    audio_max_seconds: int = Field(default=900, ge=1, le=900)


def _check_kind(demuxer: str, kind: str) -> None:
    if kind not in DEMUXER_KINDS[demuxer]:
        raise ValueError(f"the {demuxer} demuxer does not read {kind} files")


class ProbeStep(_Message):
    """ffprobe the input with the pinned demuxer and check it against the limits of ``expected_kind``."""

    op: Literal["probe"]
    input: SafeName
    demuxer: Demuxer
    expected_kind: MediaKindName

    @model_validator(mode="after")
    def _kind_matches_demuxer(self) -> ProbeStep:
        _check_kind(self.demuxer, self.expected_kind)
        return self


class DecodeStep(_Message):
    """Decode every video and audio stream of the input completely, every picture within the pixel budget of
    ``kind``; any decoder error fails the step, and so does what the decode reveals against the limits."""

    op: Literal["decode"]
    input: SafeName
    demuxer: Demuxer
    kind: MediaKindName
    timeout_s: int = Field(ge=10, le=7200)

    @model_validator(mode="after")
    def _kind_matches_demuxer(self) -> DecodeStep:
        _check_kind(self.demuxer, self.kind)
        return self


class DerivativesStep(_Message):
    """Thumbnail (JPEG, at most 640 px) for video and images; preview (MP4 480p, first 30 s) for video."""

    op: Literal["derivatives"]
    input: SafeName
    demuxer: Demuxer
    kind: MediaKindName

    @model_validator(mode="after")
    def _kind_matches_demuxer(self) -> DerivativesStep:
        _check_kind(self.demuxer, self.kind)
        return self


# ------------------------------------------------------------- render (docs/phase-2/DESIGN.md 6.3 and 7)
RenderProfileName = Literal["landscape_1080p", "vertical_1080p", "square_1080"]
# Width and height of each output profile (app.domains.creative.profiles.RenderProfile names them).
PROFILE_SIZES: Mapping[str, tuple[int, int]] = MappingProxyType(
    {"landscape_1080p": (1920, 1080), "vertical_1080p": (1080, 1920), "square_1080": (1080, 1080)}
)
MAX_RENDER_SCENES = 30
MAX_RENDER_MS = 180_000
MIN_SCENE_MS = 500
MIN_TRANSITION_MS = 250
MAX_TRANSITION_MS = 2_000
MAX_FADE_MS = 5_000
MAX_SOURCE_MS = 900_000  # the longest upload (an audio file) the limits of section 6 accept
TEXT_MAX_CHARACTERS = 120
TEXT_MAX_LINES = 2
# Joiners keep emoji sequences and some scripts intact (app.core.text.clean_visible_text keeps them too).
_JOINERS = frozenset((chr(0x200C), chr(0x200D)))
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs", "Zl", "Zp"})


def _overlay_text(value: str) -> str:
    """The checks of ``app.core.text.clean_visible_text``, again: the storyboard stored the text already
    cleaned, and the sandbox refuses anything else rather than draw it."""
    if not value.strip() or len(value) > TEXT_MAX_CHARACTERS or value.count("\n") >= TEXT_MAX_LINES:
        raise ValueError(f"overlay text: 1 to {TEXT_MAX_CHARACTERS} characters on {TEXT_MAX_LINES} lines")
    for character in value:
        if character == "\n":
            continue
        category = unicodedata.category(character)
        if category in _REFUSED_CATEGORIES or (category == "Cf" and character not in _JOINERS):
            raise ValueError("overlay text holds a control or invisible character")
    return value


OverlayText = Annotated[str, AfterValidator(_overlay_text)]


class RenderInput(_Message):
    """One input file of a render, as the dispatcher stored it when the file was accepted (probe and decode).
    The builder sizes and times the render from these values, never from what the file says."""

    name: SafeName
    kind: MediaKindName
    demuxer: Demuxer
    display_width: int | None = Field(default=None, ge=2, le=8192)
    display_height: int | None = Field(default=None, ge=2, le=8192)
    duration_ms: int | None = Field(default=None, ge=1, le=MAX_SOURCE_MS)
    has_audio: bool

    @model_validator(mode="after")
    def _described_for_its_kind(self) -> RenderInput:
        _check_kind(self.demuxer, self.kind)
        if self.kind != "AUDIO" and (self.display_width is None or self.display_height is None):
            raise ValueError(f"{self.name} needs its display size")
        if self.kind != "IMAGE" and self.duration_ms is None:
            raise ValueError(f"{self.name} needs its decoded duration")
        if self.has_audio != (self.kind == "AUDIO") and self.kind != "VIDEO":
            raise ValueError(f"an {self.kind} input {'has' if self.kind == 'AUDIO' else 'has no'} audio")
        return self


class RenderText(_Message):
    content: OverlayText
    position: Literal["TOP", "CENTER", "BOTTOM"]
    size: Literal["S", "M", "L"]


class RenderScene(_Message):
    """A scene of the timeline: ``length_ms`` of its input from ``start_ms`` (0 for an image), crossfades
    included. ``transition`` is how it follows the previous scene; ``transition_ms`` is 0 for a cut."""

    input: SafeName
    start_ms: int = Field(ge=0, le=MAX_SOURCE_MS)
    length_ms: int = Field(ge=MIN_SCENE_MS, le=MAX_RENDER_MS)
    fit: Literal["FIT", "FILL"]
    keep_audio: bool
    audio_volume_pct: int = Field(ge=0, le=100)
    transition: Literal["CUT", "CROSSFADE"]
    transition_ms: int = Field(ge=0, le=MAX_TRANSITION_MS)
    text: RenderText | None = None

    @model_validator(mode="after")
    def _transition_has_its_length(self) -> RenderScene:
        if self.transition == "CUT" and self.transition_ms != 0:
            raise ValueError("a cut has no transition length")
        if self.transition == "CROSSFADE" and self.transition_ms < MIN_TRANSITION_MS:
            raise ValueError(f"a crossfade lasts at least {MIN_TRANSITION_MS} ms")
        return self


class RenderMusic(_Message):
    input: SafeName
    volume_pct: int = Field(ge=0, le=100)
    fade_in_ms: int = Field(ge=0, le=MAX_FADE_MS)
    fade_out_ms: int = Field(ge=0, le=MAX_FADE_MS)


def timeline_ms(scenes: tuple[RenderScene, ...]) -> int:
    """How long the timeline plays: the scenes, minus the crossfades where two scenes overlap."""
    return sum(scene.length_ms - scene.transition_ms for scene in scenes)


def music_played_ms(music_duration_ms: int, total_ms: int) -> int:
    """How much of the music plays: the timeline, or the whole track in hundredths (the storyboard rule)."""
    return min(music_duration_ms // 10 * 10, total_ms)


class RenderStep(_Message):
    """Render the timeline into ``out/render.mp4`` (section 6.3). The rules of the storyboard (section 7) are
    checked again on the numbers the sandbox receives: it does not trust the dispatcher's arithmetic."""

    op: Literal["render"]
    profile: RenderProfileName
    inputs: tuple[RenderInput, ...] = Field(min_length=1, max_length=MAX_RENDER_SCENES + 1)
    scenes: tuple[RenderScene, ...] = Field(min_length=1, max_length=MAX_RENDER_SCENES)
    music: RenderMusic | None = None
    timeout_s: int = Field(ge=60, le=7200)

    @model_validator(mode="after")
    def _timeline_fits(self) -> RenderStep:
        by_name: dict[str, RenderInput] = {}
        for item in self.inputs:
            if item.name in by_name:
                raise ValueError(f"{item.name} is listed twice")
            by_name[item.name] = item
        used = set()
        for index, scene in enumerate(self.scenes):
            source = by_name.get(scene.input)
            if source is None or source.kind == "AUDIO":
                raise ValueError(f"scene {index} needs a video or image input")
            used.add(scene.input)
            if source.kind == "IMAGE" and scene.start_ms != 0:
                raise ValueError(f"scene {index} shows an image from its start")
            if source.duration_ms is not None and scene.start_ms + scene.length_ms > source.duration_ms:
                raise ValueError(f"scene {index} plays past the end of {scene.input}")
            outgoing = self.scenes[index + 1].transition_ms if index + 1 < len(self.scenes) else 0
            if scene.transition_ms + outgoing >= scene.length_ms:
                raise ValueError(f"scene {index} is not longer than its crossfades")
        if self.scenes[0].transition != "CUT":
            raise ValueError("the first scene has no scene before it to crossfade from")
        total = timeline_ms(self.scenes)
        if total > MAX_RENDER_MS:
            raise ValueError(f"the timeline lasts more than {MAX_RENDER_MS} ms")
        if self.music is not None:
            music = by_name.get(self.music.input)
            if music is None or music.kind != "AUDIO" or music.duration_ms is None:
                raise ValueError("the music needs an audio input")
            used.add(self.music.input)
            if self.music.fade_in_ms + self.music.fade_out_ms > music_played_ms(music.duration_ms, total):
                raise ValueError("the music fades do not fit the music played")
        if used != set(by_name):
            raise ValueError("every input of a render is used by its timeline")
        return self


# ------------------------------------------------------- client preview (docs/phase-4/DESIGN.md section 5.11)
# The preview of each render profile: the short side at 720 px, the shape of the render kept.
PREVIEW_SIZES: Mapping[str, tuple[int, int]] = MappingProxyType(
    {"landscape_1080p": (1280, 720), "vertical_1080p": (720, 1280), "square_1080": (720, 720)}
)
# Not "preview.mp4": that is the 480p derivative of an upload, whose output cap the worker applies by name.
PREVIEW_OUTPUT = "client-preview.mp4"
# The client video's code (``PNW-2026-0001-V01``): drawn from a text file only, never put in an argv or graph.
PreviewLabel = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]{1,40}$")]


class PreviewStep(_Message):
    """Re-encode a rendered version into ``out/client-preview.mp4``: scaled to
    ``PREVIEW_SIZES[profile]``, with "PREVIEW" large in the centre and "PREVIEW · <label>" small at the
    bottom, then probe the result. The version must be of its profile's size (the probe before it says so);
    the preview must be of its own size and last as long as the version (within 100 ms)."""

    op: Literal["preview"]
    input: SafeName
    demuxer: Literal["mov"]
    profile: RenderProfileName
    label: PreviewLabel
    timeout_s: int = Field(ge=60, le=7200)


# ------------------------------------------------- a photo that goes out (docs/phase-8/DESIGN.md section 8)
PHOTO_OUTPUT = "photo.jpg"


class PhotoCopyStep(_Message):
    """Draw the photo probed before it onto white as a JPEG, ``out/photo.jpg``: upright, at most 2160 px on
    its longest side, with nothing of the original but its picture."""

    op: Literal["photo_copy"]
    input: SafeName
    demuxer: Literal["png_pipe", "jpeg_pipe"]


# ------------------------------------------------- a video that goes out (docs/phase-10/DESIGN.md section 6)
VIDEO_COPY_OUTPUT = "video-copy"


class VideoCopyStep(_Message):
    """Pack the video probed before it into a fresh file of the same kind, ``out/video-copy``: its pictures
    and its first sound as they are, without a word, a time or another track of the original."""

    op: Literal["video_copy"]
    input: SafeName
    container: Literal["mp4", "mov"]


class SceneStillsStep(_Message):
    """Draw three moments of every scene of ``in/<input>`` onto one sheet, ``out/stills.jpg``, and report what
    is wrong with them (``app.media_sandbox.scene.measure``)."""

    op: Literal["scene_stills"]
    input: SafeName
    timeout_s: int = Field(ge=30, le=1800)


class SceneVideoStep(_Message):
    """Draw every frame of ``in/<input>`` into ``out/render.mp4``, a video without sound of the profile's
    size."""

    op: Literal["scene_video"]
    input: SafeName
    profile: RenderProfileName
    timeout_s: int = Field(ge=60, le=7200)


# Shorter than this is a sound effect, not music that can be repeated.
MIN_MUSIC_MS = 1_000


class SoundtrackStep(_Message):
    """Put music under the silent video ``in/<input>`` and write ``out/render.mp4``: the pictures are copied
    as they are, the music plays from its start, again from its start when it is shorter than the video, at an
    even loudness, and fades out at the end. Both lengths are what the dispatcher stored when the files were
    accepted."""

    op: Literal["soundtrack"]
    input: SafeName
    duration_ms: int = Field(ge=MIN_SCENE_MS, le=MAX_RENDER_MS)
    music: SafeName
    music_demuxer: Literal["mov", "mp3", "wav"]
    music_ms: int = Field(ge=MIN_MUSIC_MS, le=MAX_SOURCE_MS)
    fade_out_ms: int = Field(ge=0, le=MAX_FADE_MS)
    timeout_s: int = Field(ge=60, le=7200)

    @model_validator(mode="after")
    def _two_files_and_a_fade_that_fits(self) -> SoundtrackStep:
        if self.music == self.input:
            raise ValueError("the music is another file than the video")
        if self.fade_out_ms > self.duration_ms:
            raise ValueError("the fade is longer than the video")
        return self


class QaThresholds(_Message):
    """Section 8: a render fails QA outside these bounds; loudness outside its range is only a warning."""

    duration_tolerance_ms: int = Field(default=100, ge=0, le=1000)
    black_max_pct: int = Field(default=50, ge=0, le=100)
    freeze_max_pct: int = Field(default=50, ge=0, le=100)
    loudness_min_lufs: int = Field(default=-23, ge=-70, le=0)
    loudness_max_lufs: int = Field(default=-9, ge=-70, le=0)

    @model_validator(mode="after")
    def _range_is_ordered(self) -> QaThresholds:
        if self.loudness_min_lufs > self.loudness_max_lufs:
            raise ValueError("the loudness range is reversed")
        return self


class QaStep(_Message):
    """Check a render output against its plan (section 8), after a probe and a decode of the same file in the
    same job. ``still_ms`` is how long the timeline shows still images: a still is not a frozen video. Without
    ``audio`` the file must have no sound stream at all."""

    op: Literal["qa"]
    input: SafeName
    demuxer: Literal["mov"]
    profile: RenderProfileName
    expected_duration_ms: int = Field(ge=MIN_SCENE_MS, le=MAX_RENDER_MS)
    still_ms: int = Field(default=0, ge=0, le=MAX_RENDER_MS)
    audio: bool = True
    thresholds: QaThresholds = Field(default_factory=QaThresholds)
    timeout_s: int = Field(ge=60, le=7200)

    @model_validator(mode="after")
    def _stills_fit(self) -> QaStep:
        if self.still_ms > self.expected_duration_ms:
            raise ValueError("the stills last longer than the video")
        return self


Step = Annotated[
    ProbeStep
    | DecodeStep
    | DerivativesStep
    | RenderStep
    | QaStep
    | PreviewStep
    | PhotoCopyStep
    | VideoCopyStep
    | SceneStillsStep
    | SceneVideoStep
    | SoundtrackStep,
    Field(discriminator="op"),
]


class JobEnvelope(_Message):
    version: Literal[1]
    job_id: uuid.UUID
    steps: tuple[Step, ...] = Field(min_length=1, max_length=4)
    limits: SandboxLimits

    @model_validator(mode="after")
    def _steps_are_consistent(self) -> JobEnvelope:
        if len(self.steps) > 1 and any(isinstance(step, RenderStep) for step in self.steps):
            raise ValueError("a render is a job of its own")
        if len(self.steps) > 1 and any(
            isinstance(step, SceneStillsStep | SceneVideoStep) for step in self.steps
        ):
            raise ValueError("a drawing is a job of its own")
        if len(self.steps) > 1 and any(isinstance(step, SoundtrackStep) for step in self.steps):
            raise ValueError("a soundtrack is a job of its own")
        if any(isinstance(step, PreviewStep) for step in self.steps):
            match self.steps:
                case (ProbeStep() as probe, PreviewStep() as preview) if (
                    probe.input == preview.input and probe.demuxer == "mov" and probe.expected_kind == "VIDEO"
                ):
                    return self
            raise ValueError("a preview is a job of its own: a probe of its version, then the preview")
        if any(isinstance(step, PhotoCopyStep) for step in self.steps):
            match self.steps:
                case (ProbeStep() as probe, PhotoCopyStep() as copy) if (
                    probe.input == copy.input
                    and probe.demuxer == copy.demuxer
                    and probe.expected_kind == "IMAGE"
                ):
                    return self
            raise ValueError("a copy of a photo is a job of its own: a probe of the photo, then the copy")
        if any(isinstance(step, VideoCopyStep) for step in self.steps):
            match self.steps:
                case (ProbeStep() as probe, VideoCopyStep() as film) if (
                    probe.input == film.input and probe.demuxer == "mov" and probe.expected_kind == "VIDEO"
                ):
                    return self
            raise ValueError("a copy of a video is a job of its own: a probe of the video, then the copy")
        probed: dict[str, ProbeStep] = {}
        decoded: set[str] = set()
        for step in self.steps:
            if isinstance(
                step,
                RenderStep
                | PreviewStep
                | PhotoCopyStep
                | VideoCopyStep
                | SceneStillsStep
                | SceneVideoStep
                | SoundtrackStep,
            ):  # their jobs were checked above
                continue
            earlier = probed.get(step.input)
            if earlier is not None and earlier.demuxer != step.demuxer:
                raise ValueError(f"{step.input} is read with two demuxers")
            if isinstance(step, ProbeStep):
                probed[step.input] = step
                continue
            kind = "VIDEO" if isinstance(step, QaStep) else step.kind
            if earlier is not None and earlier.expected_kind != kind:
                raise ValueError(f"{step.input} is read as two kinds")
            if isinstance(step, DecodeStep):
                decoded.add(step.input)
            # Derivatives are sized from the probe (display size after rotation and pixel aspect ratio).
            elif isinstance(step, DerivativesStep) and earlier is None:
                raise ValueError(f"derivatives of {step.input} need an earlier probe of the same kind")
            # QA judges the decode (errors, decoded duration) and sizes its checks from the probe.
            elif isinstance(step, QaStep) and (earlier is None or step.input not in decoded):
                raise ValueError(f"the QA of {step.input} needs an earlier probe and decode of it")
        return self


class OutputFile(_Message):
    name: SafeName
    size: int = Field(ge=0, le=MAX_OUTPUT_BYTES)


class StepResult(_Message):
    op: Literal[
        "probe",
        "decode",
        "derivatives",
        "render",
        "qa",
        "preview",
        "photo_copy",
        "video_copy",
        "scene_stills",
        "scene_video",
        "soundtrack",
    ]
    ok: bool
    code: Code  # "OK" or the reason the step failed (or "SKIPPED" after an earlier failure)
    report: dict[str, JsonValue] = Field(default_factory=dict)
    outputs: tuple[OutputFile, ...] = Field(default=(), max_length=4)


class JobResult(_Message):
    version: Literal[1]
    job_id: uuid.UUID
    code: Code  # "OK" when every step ran (each step has its own result), otherwise why none could run
    steps: tuple[StepResult, ...] = Field(default=(), max_length=4)
    tool_versions: dict[ToolName, ToolVersion] = Field(default_factory=dict, max_length=4)


@dataclass(frozen=True, slots=True)
class JobLayout:
    """The paths of one job directory. Names come from validated models or from the constants above."""

    directory: Path

    @classmethod
    def of(cls, spool: Path, job_id: uuid.UUID) -> JobLayout:
        return cls(spool / JOBS_DIR / str(job_id))

    @property
    def job_file(self) -> Path:
        return self.directory / JOB_FILE

    @property
    def result_file(self) -> Path:
        return self.directory / RESULT_FILE

    @property
    def claim_file(self) -> Path:
        return self.directory / CLAIM_FILE

    @property
    def input_dir(self) -> Path:
        return self.directory / INPUT_DIR

    @property
    def output_dir(self) -> Path:
        return self.directory / OUTPUT_DIR

    def input(self, name: str) -> Path:
        return self.input_dir / name

    def output(self, name: str) -> Path:
        return self.output_dir / name
