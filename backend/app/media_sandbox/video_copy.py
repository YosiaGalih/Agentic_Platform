"""The copy of a video that goes out (docs/phase-10/DESIGN.md section 6), in the sandbox.

A phone writes into every video where, when and with what it was taken: in words beside the film, in tracks of
their own (the place at every moment) and, some cameras, in messages between the pictures. So the film is
packed anew: its picture track and its first sound, copied as they are and not compressed again, into a fresh
file of the same kind. Nothing else comes along: no words, no time, no chapter, no other track, and no
message between the pictures of H.264 and HEVC (they carry nothing a player needs to show the film). The
result is probed: it must be the same film.

What stays: the header of an HEVC stream may name the program that compressed it. The worker reads the result
again and accepts nothing but a film without a place in it (``app.domains.media.container``). The command is
made of fixed tokens and paths this package chose; nothing of the video's name or words gets near it."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options, max_pixels
from app.media_sandbox.files import OutputInvalid, fresh_output, written_output
from app.media_sandbox.limits import (
    GIB,
    PROBE_LIMITS,
    Execute,
    ProcessLimits,
    failure_code,
    stderr_excerpt,
)
from app.media_sandbox.probe import ProbeReport, check_probe, parse_probe, probe_argv
from app.media_sandbox.protocol import VIDEO_COPY_OUTPUT, JobLayout, SandboxLimits, StepResult, VideoCopyStep

# What the virus scanner reads at most (``app.domains.media.limits.CLAMAV_MAX_FILE_BYTES``).
OUTPUT_LIMIT_BYTES: Final = 2 * GIB - 3
COPY_LIMITS: Final = ProcessLimits(timeout_s=900, cpu_seconds=900, file_size_bytes=OUTPUT_LIMIT_BYTES)
# The dropped tracks may have been a little longer than the film.
DURATION_TOLERANCE_S: Final = 1.0
# The messages between the pictures, by codec.
_MESSAGES: Final[Mapping[str, str]] = {"h264": "6", "hevc": "39-40"}


def copy_argv(source: Path, target: Path, codec: str | None, container: str, budget: int) -> list[str]:
    messages = _MESSAGES.get(codec or "")
    return [
        *ffmpeg_prefix(),
        "-threads",
        THREADS,
        *input_options("mov", max_pixels=budget),
        "-i",
        file_url(source),
        "-map",
        "0:V:0",
        "-map",
        "0:a:0?",
        "-c",
        "copy",
        *([] if messages is None else ["-bsf:v", f"filter_units=remove_types={messages}"]),
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-write_tmcd",
        "0",
        "-fflags",
        "+bitexact",
        "-movflags",
        "+faststart",
        "-f",
        container,
        "-n",
        file_url(target),
    ]


def is_same_film(source: ProbeReport, made: ProbeReport) -> bool:
    """Whether ``made`` is the film of ``source`` with its first sound, and nothing else."""
    before, after = source.primary_video, made.primary_video
    sounds = [stream for stream in made.streams if stream.codec_type == "audio"]
    if before is None or after is None or source.duration_s is None or made.duration_s is None:
        return False
    return (
        (after.codec_name, after.width, after.height, made.rotation)
        == (before.codec_name, before.width, before.height, source.rotation)
        and (made.display_width, made.display_height) == (source.display_width, source.display_height)
        and len(sounds) == int(source.has_audio)
        and made.stream_count == len(made.streams) == 1 + len(sounds)
        and abs(made.duration_s - source.duration_s) <= DURATION_TOLERANCE_S
    )


def _result(code: str, report: Mapping[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": "video_copy", "ok": code == "OK", "code": code, "report": dict(report or {}), **extra}
    )


def _probed(target: Path, limits: SandboxLimits, execute: Execute) -> ProbeReport | None:
    run = execute(probe_argv(target, "mov", "VIDEO"), PROBE_LIMITS)
    if failure_code(run, "PROBE") is not None:
        return None
    try:
        raw = json.loads(run.stdout)
    except ValueError:
        return None
    report = parse_probe(raw, "VIDEO") if isinstance(raw, dict) else None
    return None if report is None or check_probe(report, "VIDEO", limits) else report


def run_video_copy(
    step: VideoCopyStep,
    source: Path,
    layout: JobLayout,
    report: ProbeReport,
    limits: SandboxLimits,
    execute: Execute,
) -> StepResult:
    """Make ``out/video-copy`` from the video probed as ``report``."""
    codec = None if report.primary_video is None else report.primary_video.codec_name
    try:
        target = fresh_output(layout, VIDEO_COPY_OUTPUT)
        argv = copy_argv(source, target, codec, step.container, max_pixels("VIDEO", limits))
        run = execute(argv, COPY_LIMITS)
        failure = failure_code(run, "VIDEO")
        if failure is not None:
            return _result(failure, {"error": stderr_excerpt(run.stderr)})
        written = written_output(target)
    except (OutputInvalid, FileNotFoundError) as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    made = _probed(target, limits, execute)
    if made is None or not is_same_film(report, made):
        return _result("VIDEO_COPY_DIFFERS")
    return _result("OK", {"output": made.model_dump(mode="json")}, outputs=(written.model_dump(),))
