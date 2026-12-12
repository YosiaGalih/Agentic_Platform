"""Spool protocol, version 1, between the media dispatcher and the sandbox (docs/phase-2/DESIGN.md section 4).

Layout of one job, all names fixed or validated (``SafeName``)::

    <spool>/jobs/<job_id>/job.json      written last by the dispatcher (temporary file, then rename)
    <spool>/jobs/<job_id>/in/<input>    input files, written by the dispatcher
    <spool>/jobs/<job_id>/out/          created empty by the dispatcher; the sandbox writes its outputs here
    <spool>/jobs/<job_id>/claim         created by the sandbox with O_CREAT|O_EXCL: one sandbox per job
    <spool>/jobs/<job_id>/result.json   written last by the sandbox (temporary file, then rename)

Both sides validate what they read with these models: extra fields, another version, unsafe names, unknown
demuxers and limits above the ceilings of section 6 are refused. The sandbox builds each argv from the
validated values; a job file never contains a command, a path or an option.
"""

from __future__ import annotations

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
MAX_JOB_FILE_BYTES = 64 * 1024
MAX_RESULT_FILE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 4 * 1024**3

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


Step = Annotated[ProbeStep | DecodeStep | DerivativesStep, Field(discriminator="op")]


class JobEnvelope(_Message):
    version: Literal[1]
    job_id: uuid.UUID
    steps: tuple[Step, ...] = Field(min_length=1, max_length=4)
    limits: SandboxLimits

    @model_validator(mode="after")
    def _steps_are_consistent(self) -> JobEnvelope:
        probed: dict[str, ProbeStep] = {}
        for step in self.steps:
            earlier = probed.get(step.input)
            if earlier is not None and earlier.demuxer != step.demuxer:
                raise ValueError(f"{step.input} is read with two demuxers")
            if isinstance(step, ProbeStep):
                probed[step.input] = step
            elif earlier is not None and earlier.expected_kind != step.kind:
                raise ValueError(f"{step.input} is read as two kinds")
            # Derivatives are sized from the probe (display size after rotation and pixel aspect ratio).
            elif isinstance(step, DerivativesStep) and earlier is None:
                raise ValueError(f"derivatives of {step.input} need an earlier probe of the same kind")
        return self


class OutputFile(_Message):
    name: SafeName
    size: int = Field(ge=0, le=MAX_OUTPUT_BYTES)


class StepResult(_Message):
    op: Literal["probe", "decode", "derivatives"]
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
