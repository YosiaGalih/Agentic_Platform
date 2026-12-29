"""Automatic QA of a render (docs/phase-2/DESIGN.md section 8), run in the sandbox after a probe and a decode
of the same file in the same job.

1. Format (``qa_probe_argv``, ``parse_qa_probe``, ``top_level_boxes``): an MP4 (``ftyp`` brand ``isom``)
   whose index (``moov``) comes before its media (``mdat``), as ``+faststart`` puts it for players that stream
   the file; one H.264 High ``yuv420p`` video stream at the profile's size, square pixels and 30 fps; one AAC
   48 kHz stereo audio stream, or none at all when the plan has no sound (``QaStep.audio``); nothing else.
2. Duration: the decode of the same job (no error at all, ``app.media_sandbox.runner``) and its decoded
   duration within the tolerance of the plan.
3. Analysis (``analysis_argv``, ``parse_analysis``): one more pass over the file measures black pictures
   (``blackdetect``), frozen pictures (``freezedetect``) and the integrated loudness (``ebur128``) from what
   these filters log. Intervals shorter than half a second are not counted, which also bounds the log.
   blackdetect ends a black interval still open at the end of the file at the start of the last picture (a
   FIXME in FFmpeg's own source): that interval counts one frame short.

``qa_verdict`` turns the measures into failures (the step fails with the first) and warnings: loudness outside
its range never fails a render, a person decides. Each stage runs only if the stages before it passed.

Frozen pictures: a still image is frozen by nature. ``still_ms`` (how long the timeline shows still images)
is taken off the frozen time and off the time its share is computed over: what is judged is the frozen share
of the time that should move. A video that hardly moves (a locked-off shot of a calm scene) can still read as
frozen: freezedetect cannot tell it from a stuck decoder, and a person reviews the verdict.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import Field, StringConstraints

from app.media_sandbox.commands import (
    THREADS,
    ffmpeg_prefix,
    ffprobe_prefix,
    file_url,
    input_options,
    max_pixels,
)
from app.media_sandbox.decode import DecodeReport
from app.media_sandbox.filtergraph import FPS, frame_seconds, frames
from app.media_sandbox.limits import KIB, PROBE_LIMITS, Execute, ProcessLimits, failure_code, stderr_excerpt
from app.media_sandbox.probe import Count, Name, Report, Size, _bounded, _name, _ratio
from app.media_sandbox.protocol import PROFILE_SIZES, QaStep, QaThresholds, SandboxLimits, StepResult

Clock = Callable[[], float]

MP4_BRANDS = frozenset({"isom"})  # what FFmpeg's mp4 muxer writes
MAX_TOP_LEVEL_BOXES = 32
BLACK_MIN_SECONDS: Final = "0.5"
BLACK_PICTURE_SHARE: Final = "0.98"  # a picture is black when this share of its pixels is
BLACK_PIXEL_LEVEL: Final = "0.10"  # a pixel is black below this luminance
FREEZE_NOISE: Final = "0.001"  # freezedetect's default: about -60 dB of difference between pictures
FREEZE_MIN_SECONDS: Final = "0.5"
# At most two intervals a second of each kind (half a second minimum), about 150 bytes a line: a 180 s
# render logs well under this. A log that reaches it may have lost its start and is refused.
ANALYSIS_STDERR_BYTES = 512 * KIB
MIN_LUFS: Final = -70.0  # ebur128's absolute gate: what silence measures
MAX_LUFS: Final = 10.0

QaCode = Annotated[str, StringConstraints(pattern=r"^QA_[A-Z0-9_]{1,40}$")]
Profile = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9 ._-]{1,32}$")]
FrameRate = Annotated[str, StringConstraints(pattern=r"^\d{1,9}/\d{1,9}$")]
Loudness = Annotated[float, Field(ge=MIN_LUFS, le=MAX_LUFS, allow_inf_nan=False)]

_QA_ENTRIES = (
    "format=format_name"
    ":stream=index,codec_type,codec_name,profile,pix_fmt,width,height,sample_aspect_ratio,avg_frame_rate,"
    "r_frame_rate,sample_rate,channels"
    ":stream_disposition=attached_pic"
)
_PROFILE = re.compile(r"[A-Za-z0-9 ._-]{1,32}")
_BOX_TYPE = re.compile(rb"[a-z0-9]{4}")
_NUMBER = rb"(-?\d{1,7}(?:\.\d{1,9})?(?:e[-+]?\d{1,3})?)"
_CONTEXT = rb"@ 0x[0-9a-f]{1,16}\] \[info\] "
_BLACK = re.compile(
    rb"\[Parsed_blackdetect_\d{1,3} "
    + _CONTEXT
    + rb"black_start:"
    + _NUMBER
    + rb" black_end:"
    + _NUMBER
    + rb" black_duration:"
    + _NUMBER
)
_FREEZE = re.compile(
    rb"\[Parsed_freezedetect_\d{1,3} "
    + _CONTEXT
    + rb"lavfi\.freezedetect\.freeze_(start|duration|end): "
    + _NUMBER
)
_SUMMARY = re.compile(rb"\[Parsed_ebur128_\d{1,3} " + _CONTEXT + rb"Summary:")
_INTEGRATED = re.compile(rb"\s{1,16}I:\s{1,16}(-?\d{1,3}\.\d) LUFS")


class QaFormat(Report):
    """What the QA probe says the file is (``parse_qa_probe``); unknown values are ``None``."""

    container: Name
    video_streams: Count
    audio_streams: Count
    other_streams: Count
    video_codec: Name | None
    video_profile: Profile | None
    pixel_format: Name | None
    width: Size | None
    height: Size | None
    square_pixels: bool
    frame_rate: FrameRate | None  # the average rate
    nominal_frame_rate: FrameRate | None
    audio_codec: Name | None
    sample_rate: Size | None
    channels: Size | None


class QaAnalysis(Report):
    black_ms: Count
    frozen_ms: Count
    loudness_lufs: Loudness | None  # None: the file has no sound


class QaReport(Report):
    """The QA report of a render, as the worker stores it (validated again there)."""

    format: QaFormat | None = None
    boxes: tuple[Name, ...] = Field(default=(), max_length=MAX_TOP_LEVEL_BOXES)
    duration_ms: Count | None = None
    expected_duration_ms: Count
    still_ms: Count
    analysis: QaAnalysis | None = None
    failures: tuple[QaCode, ...] = Field(default=(), max_length=16)
    warnings: tuple[QaCode, ...] = Field(default=(), max_length=4)


# ---------------------------------------------------------------------------------------- format
def qa_probe_argv(source: Path) -> list[str]:
    return [
        *ffprobe_prefix(),
        *input_options("mov", max_pixels=None),
        "-show_entries",
        _QA_ENTRIES,
        "-of",
        "json=compact=1",
        "-i",
        file_url(source),
    ]


def _frame_rate(value: Any) -> str | None:
    ratio = _ratio(value, "/")
    return None if ratio is None else f"{ratio[0]}/{ratio[1]}"


def parse_qa_probe(raw: Mapping[str, Any]) -> QaFormat:
    format_value = raw.get("format")
    format_section: Mapping[str, Any] = format_value if isinstance(format_value, Mapping) else {}
    streams = [s for s in raw.get("streams") or [] if isinstance(s, Mapping)]

    def attached(stream: Mapping[str, Any]) -> bool:
        disposition = stream.get("disposition")
        return isinstance(disposition, Mapping) and disposition.get("attached_pic") == 1

    videos = [s for s in streams if s.get("codec_type") == "video" and not attached(s)]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    video: Mapping[str, Any] = videos[0] if videos else {}
    audio: Mapping[str, Any] = audios[0] if audios else {}
    profile = video.get("profile")
    aspect = video.get("sample_aspect_ratio")
    return QaFormat(
        container=_name(format_section.get("format_name")) or "unknown",
        video_streams=len(videos),
        audio_streams=len(audios),
        other_streams=len(streams) - len(videos) - len(audios),
        video_codec=_name(video.get("codec_name")),
        video_profile=profile if isinstance(profile, str) and _PROFILE.fullmatch(profile) else None,
        pixel_format=_name(video.get("pix_fmt")),
        width=_bounded(video.get("width"), 1),
        height=_bounded(video.get("height"), 1),
        # ffprobe reports 0:1 (unknown) or 1:1 for square pixels; absent is square too.
        square_pixels=aspect in (None, "0:1", "1:1"),
        frame_rate=_frame_rate(video.get("avg_frame_rate")),
        nominal_frame_rate=_frame_rate(video.get("r_frame_rate")),
        audio_codec=_name(audio.get("codec_name")),
        sample_rate=_bounded(audio.get("sample_rate"), 1),
        channels=_bounded(audio.get("channels"), 1),
    )


def format_failures(found: QaFormat, profile: str, *, audio: bool = True) -> list[str]:
    failures = []
    if "mp4" not in found.container.split(",") or found.other_streams:
        failures.append("QA_CONTAINER_INVALID")
    if (
        found.video_streams != 1
        or found.video_codec != "h264"
        or found.video_profile != "High"
        or found.pixel_format != "yuv420p"
        or not found.square_pixels
    ):
        failures.append("QA_VIDEO_INVALID")
    if (found.width, found.height) != PROFILE_SIZES[profile]:
        failures.append("QA_RESOLUTION_MISMATCH")
    if found.frame_rate != f"{FPS}/1" or found.nominal_frame_rate != f"{FPS}/1":
        failures.append("QA_FRAME_RATE_MISMATCH")
    if not audio:
        if found.audio_streams:
            failures.append("QA_AUDIO_INVALID")
    elif (
        found.audio_streams != 1
        or found.audio_codec != "aac"
        or found.sample_rate != 48_000
        or found.channels != 2
    ):
        failures.append("QA_AUDIO_INVALID")
    return failures


@dataclass(frozen=True, slots=True)
class Boxes:
    types: tuple[str, ...]  # the top-level boxes in file order ("unknown": a type that is not [a-z0-9]{4})
    brand: str | None  # the major brand of the first box when it is ftyp
    complete: bool  # the boxes cover the file exactly


def top_level_boxes(path: Path) -> Boxes:
    """The top-level boxes of an MP4 file, from their headers alone (size, type; 64-bit sizes included).
    O_NONBLOCK: a FIFO swapped in for the file must not hang the sandbox (it is not a regular file)."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        return boxes_of(descriptor)
    finally:
        os.close(descriptor)


def boxes_of(descriptor: int) -> Boxes:
    """``top_level_boxes`` of an open file: the media worker reads its own copy of a render through the
    descriptor it wrote it with, never by name. Reads with ``pread``: the file position does not move."""
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode):
        return Boxes((), None, complete=False)
    size, offset = info.st_size, 0
    types: list[str] = []
    brand = None
    while offset < size and len(types) < MAX_TOP_LEVEL_BOXES:
        header = os.pread(descriptor, 16, offset)
        if len(header) < 8:
            break
        length, header_size = int.from_bytes(header[:4], "big"), 8
        if length == 1:  # a 64-bit size follows the type
            if len(header) < 16:
                break
            length, header_size = int.from_bytes(header[8:16], "big"), 16
        elif length == 0:  # the box runs to the end of the file
            length = size - offset
        if length < header_size or offset + length > size:
            break
        kind = header[4:8].decode("ascii") if _BOX_TYPE.fullmatch(header[4:8]) else "unknown"
        if kind == "ftyp" and not types and length >= header_size + 4:
            major = os.pread(descriptor, 4, offset + header_size)
            brand = major.decode("ascii") if _BOX_TYPE.fullmatch(major) else None
        types.append(kind)
        offset += length
    return Boxes(tuple(types), brand, complete=offset == size)


def box_failures(boxes: Boxes) -> list[str]:
    types = boxes.types
    if (
        not boxes.complete
        or not types
        or types[0] != "ftyp"
        or boxes.brand not in MP4_BRANDS
        or types.count("moov") != 1
        or "mdat" not in types
    ):
        return ["QA_CONTAINER_INVALID"]
    if types.index("moov") > types.index("mdat"):
        return ["QA_NOT_FASTSTART"]
    return []


# -------------------------------------------------------------------------------------- analysis
def analysis_argv(
    source: Path, expected_duration_ms: int, limits: SandboxLimits, *, audio: bool = True
) -> list[str]:
    """One pass over the render: black and frozen pictures, integrated loudness if it has sound. The graph is
    made of this module's constants. ``-reinit_filter 0``: a change of picture parameters mid-stream must not
    restart the filters (ebur128 would then report twice); the file is read a second past its planned end at
    most."""
    graph = (
        f"[0:V:0]blackdetect=d={BLACK_MIN_SECONDS}:pic_th={BLACK_PICTURE_SHARE}:pix_th={BLACK_PIXEL_LEVEL},"
        f"freezedetect=n={FREEZE_NOISE}:d={FREEZE_MIN_SECONDS}[v]"
    )
    if audio:
        graph += ";[0:a:0]ebur128=framelog=quiet[a]"
    return [
        *ffmpeg_prefix("level+info"),
        "-filter_complex_threads",
        THREADS,
        "-threads",
        THREADS,
        *input_options("mov", max_pixels=max_pixels("VIDEO", limits)),
        "-reinit_filter",
        "0",
        "-t",
        frame_seconds(frames(expected_duration_ms) + FPS),
        "-i",
        file_url(source),
        "-filter_complex",
        graph,
        "-map",
        "[v]",
        *(("-map", "[a]") if audio else ()),
        "-f",
        "null",
        "-",
    ]


def _milliseconds(value: bytes) -> int:
    seconds = float(value)
    if not 0 <= seconds <= 1_000_000:  # also refuses nan
        raise ValueError("a time of the log is out of range")
    return round(seconds * 1000)


def parse_analysis(stderr: bytes, duration_ms: int, *, audio: bool = True) -> QaAnalysis:
    """Black and frozen time and the integrated loudness from what the filters logged. A freeze still open at
    the end of the file (freezedetect reports no end for it) lasts until the end. Raises ``ValueError`` when
    the log is not the complete log of one pass (no summary, two summaries, a log that may have been cut)."""
    if len(stderr) >= ANALYSIS_STDERR_BYTES:
        raise ValueError("the analysis log may have been cut")
    black = frozen = 0
    freeze_start: int | None = None
    summaries = 0
    loudness: float | None = None
    for raw_line in stderr.splitlines():
        line = raw_line.rstrip()
        if match := _BLACK.fullmatch(line):
            start, end = _milliseconds(match[1]), _milliseconds(match[2])
            black += max(0, min(end, duration_ms) - min(start, duration_ms))
        elif match := _FREEZE.fullmatch(line):
            moment = _milliseconds(match[2])
            if match[1] == b"start":
                freeze_start = moment
            elif match[1] == b"end" and freeze_start is not None:
                frozen += max(0, min(moment, duration_ms) - min(freeze_start, duration_ms))
                freeze_start = None
        elif _SUMMARY.fullmatch(line):
            summaries += 1
        elif summaries == 1 and loudness is None and (match := _INTEGRATED.fullmatch(line)):
            loudness = float(match[1])
    if freeze_start is not None:
        frozen += max(0, duration_ms - min(freeze_start, duration_ms))
    if audio and (summaries != 1 or loudness is None):
        raise ValueError("the loudness summary is missing")
    if not audio and summaries:
        raise ValueError("a loudness summary nobody asked for")
    return QaAnalysis(
        black_ms=min(black, duration_ms),
        frozen_ms=min(frozen, duration_ms),
        loudness_lufs=None if loudness is None else max(MIN_LUFS, min(MAX_LUFS, loudness)),
    )


# --------------------------------------------------------------------------------------- verdict
def duration_failures(duration_ms: int | None, step: QaStep) -> list[str]:
    tolerance = step.thresholds.duration_tolerance_ms
    if duration_ms is None or abs(duration_ms - step.expected_duration_ms) > tolerance:
        return ["QA_DURATION_MISMATCH"]
    return []


def qa_verdict(analysis: QaAnalysis, duration_ms: int, step: QaStep) -> tuple[list[str], list[str]]:
    """Failures and warnings of the measures. Shares are compared in integers: no rounding decides."""
    thresholds: QaThresholds = step.thresholds
    failures: list[str] = []
    warnings: list[str] = []
    if duration_ms and analysis.black_ms * 100 > thresholds.black_max_pct * duration_ms:
        failures.append("QA_TOO_MUCH_BLACK")
    moving_ms = step.expected_duration_ms - step.still_ms
    frozen_moving_ms = max(0, analysis.frozen_ms - step.still_ms)
    if moving_ms > 0 and frozen_moving_ms * 100 > thresholds.freeze_max_pct * moving_ms:
        failures.append("QA_TOO_MUCH_FROZEN")
    loudness = analysis.loudness_lufs
    if loudness is not None and not (
        thresholds.loudness_min_lufs <= loudness <= thresholds.loudness_max_lufs
    ):
        warnings.append("QA_LOUDNESS_OUT_OF_RANGE")
    return failures, warnings


# ------------------------------------------------------------------------------------------- run
def _result(values: Mapping[str, Any], code: str | None = None, error: str | None = None) -> StepResult:
    report = QaReport.model_validate(values)  # what the sandbox reports is checked like what it receives
    if code is None:
        code = report.failures[0] if report.failures else "OK"
    details: dict[str, Any] = report.model_dump(mode="json")
    if error is not None:
        details["error"] = error
    return StepResult.model_validate({"op": "qa", "ok": code == "OK", "code": code, "report": details})


def _limits(deadline: float, clock: Clock, cap: ProcessLimits | None = None) -> ProcessLimits | None:
    remaining = deadline - clock()
    if remaining < 1:
        return None
    if cap is not None:
        remaining = min(remaining, cap.timeout_s)
    return ProcessLimits(
        timeout_s=remaining, cpu_seconds=int(2 * remaining) + 60, max_stderr_bytes=ANALYSIS_STDERR_BYTES
    )


def _probe(source: Path, deadline: float, clock: Clock, execute: Execute) -> tuple[QaFormat | None, str, str]:
    """The QA probe of ``source``: its format, or ``None`` with the failure code and the error."""
    probe_limits = _limits(deadline, clock, PROBE_LIMITS)
    if probe_limits is None:
        return None, "QA_TIMEOUT", ""
    run = execute(qa_probe_argv(source), probe_limits)
    failure = failure_code(run, "QA_PROBE")
    if failure is not None:
        return None, failure, stderr_excerpt(run.stderr)
    try:
        raw = json.loads(run.stdout)
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        return None, "QA_PROBE_FAILED", stderr_excerpt(run.stderr)
    return parse_qa_probe(raw), "OK", ""


def run_qa(
    step: QaStep,
    source: Path,
    decoded: DecodeReport | None,
    limits: SandboxLimits,
    execute: Execute,
    *,
    clock: Clock = time.monotonic,
) -> StepResult:
    """QA of the render ``source`` against ``step``; ``decoded`` is the decode of the same job."""
    deadline = clock() + step.timeout_s
    values: dict[str, Any] = {"expected_duration_ms": step.expected_duration_ms, "still_ms": step.still_ms}

    found, code, error = _probe(source, deadline, clock, execute)
    if found is None:
        return _result(values, code, error)
    try:
        boxes = top_level_boxes(source)
    except OSError:
        boxes = Boxes((), None, complete=False)
    values["format"] = found
    values["boxes"] = boxes.types
    values["failures"] = format_failures(found, step.profile, audio=step.audio) + box_failures(boxes)
    if values["failures"]:
        return _result(values)

    duration_ms = None
    if decoded is not None and decoded.duration_s is not None:
        duration_ms = round(decoded.duration_s * 1000)
    values["duration_ms"] = duration_ms
    values["failures"] = duration_failures(duration_ms, step)
    if values["failures"] or duration_ms is None:
        return _result(values)

    analysis_limits = _limits(deadline, clock)
    if analysis_limits is None:
        return _result(values, "QA_TIMEOUT")
    argv = analysis_argv(source, step.expected_duration_ms, limits, audio=step.audio)
    run = execute(argv, analysis_limits)
    failure = failure_code(run, "QA_ANALYSIS")
    if failure is not None:
        return _result(values, failure, stderr_excerpt(run.stderr))
    try:
        analysis = parse_analysis(run.stderr, duration_ms, audio=step.audio)
    except ValueError as exc:
        return _result(values, "QA_ANALYSIS_FAILED", str(exc))
    values["analysis"] = analysis
    values["failures"], values["warnings"] = qa_verdict(analysis, duration_ms, step)
    return _result(values)
