"""Watermarked 720p client previews (docs/phase-4/DESIGN.md section 5.11, ADR-013, ADR-014).

A preview is made from a rendered version, in one FFmpeg process:

- The picture is scaled to the profile's preview size (``PREVIEW_SIZES``: the short side at 720 px), so a
  vertical or square render keeps its shape. The version must be of its profile's render size, unturned (the
  probe before the step says so): anything else would be stretched, and is refused
  (``PREVIEW_SOURCE_MISMATCH``).
- Two watermarks are drawn with ``drawtext``: "PREVIEW" large in the centre, semi-transparent, and
  "PREVIEW · <video code>" small at the bottom. Both texts are written by this module into the sandbox's
  private scratch directory and read with ``expansion=none``; the code itself (``PreviewLabel``: capitals,
  digits, dashes) never reaches an argv or a filtergraph. Font sizes are whole pixels computed here from the
  short side, made smaller when a line would not fit the width.
- H.264 at a capped bit rate, the sound in AAC, the index first (``+faststart``), no metadata or chapters; the
  file stops at ``OUTPUT_LIMIT_BYTES`` (``-fs``).

The step then probes its own output: the preview must be of its size and last as long as the version within
``DURATION_TOLERANCE_MS``. The media worker checks the reported probe again against the version it stored.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options, max_pixels
from app.media_sandbox.files import OutputInvalid, fresh_output, written_output
from app.media_sandbox.filtergraph import CHARACTER_EM, TEXT_WIDTH_SHARE, graph_path
from app.media_sandbox.limits import MIB, PROBE_LIMITS, Execute, ProcessLimits, failure_code, stderr_excerpt
from app.media_sandbox.probe import ProbeReport, check_probe, parse_probe, probe_argv
from app.media_sandbox.protocol import (
    PREVIEW_OUTPUT,
    PREVIEW_SIZES,
    PROFILE_SIZES,
    JobLayout,
    PreviewStep,
    SandboxLimits,
    StepResult,
)

FONT = Path(__file__).resolve().parent / "fonts" / "NotoSans-Bold.ttf"
GRAPH_FILE = "preview.txt"
CENTER_FILE = "preview_center.txt"
LABEL_FILE = "preview_label.txt"
CENTER_TEXT = "PREVIEW"
VIDEO_BIT_RATE = "1500k"
VIDEO_MAX_RATE = "2000k"
VIDEO_BUFFER = "3000k"
AUDIO_BIT_RATE = "128k"
# A render lasts at most 180 s: about 50 MB at the capped rates. Twice that and more is room enough.
OUTPUT_LIMIT_BYTES = 128 * MIB
DURATION_TOLERANCE_MS = 100
CENTER_ALPHA = "0.35"
LABEL_ALPHA = "0.6"
CENTER_SIZE_DIVISOR = 6  # of the short side
LABEL_SIZE_DIVISOR = 30
LABEL_MARGIN_SHARE = Fraction(4, 100)  # of the height, below the bottom line
MIN_FONT_SIZE = 8

Check = Callable[[], None]


def label_text(label: str) -> str:
    return f"{CENTER_TEXT} \u00b7 {label}"


def _fitted(base: int, text: str, width: int) -> int:
    fitting = int(width * TEXT_WIDTH_SHARE / (CHARACTER_EM * len(text)))
    return max(MIN_FONT_SIZE, min(base, fitting))


def font_sizes(profile: str, label: str) -> tuple[int, int]:
    """The centre and bottom font sizes in pixels: a sixth and a thirtieth of the short side, each made
    smaller when its line would not fit the preview's width."""
    width, height = PREVIEW_SIZES[profile]
    short = min(width, height)
    return (
        _fitted(short // CENTER_SIZE_DIVISOR, CENTER_TEXT, width),
        _fitted(short // LABEL_SIZE_DIVISOR, label_text(label), width),
    )


@dataclass(frozen=True, slots=True)
class PreviewPaths:
    source: Path  # in/<version>
    output: Path  # out/client-preview.mp4
    scratch: Path  # private to the sandbox: the graph and the watermark texts
    font: Path = FONT


@dataclass(frozen=True, slots=True)
class PreviewPlan:
    files: Mapping[str, str]  # name in the scratch directory: content
    argv: tuple[str, ...]


def _drawtext(paths: PreviewPaths, text_file: str, size: int, alpha: str, y: str) -> str:
    return ":".join(
        (
            f"drawtext=fontfile={graph_path(paths.font)}",
            f"textfile={graph_path(paths.scratch / text_file)}",
            "expansion=none",
            f"fontsize={size}",
            f"fontcolor=white@{alpha}",
            f"borderw={max(1, size // 24)}",
            f"bordercolor=black@{alpha}",
            "x=(w-text_w)/2",
            f"y={y}",
        )
    )


def watermark_graph(profile: str, label: str, paths: PreviewPaths) -> str:
    width, height = PREVIEW_SIZES[profile]
    center, bottom = font_sizes(profile, label)
    margin = int(height * LABEL_MARGIN_SHARE)
    chain = ",".join(
        (
            f"scale={width}:{height}:flags=bicubic",
            "setsar=1",
            "format=yuv420p",
            _drawtext(paths, CENTER_FILE, center, CENTER_ALPHA, "(h-text_h)/2"),
            _drawtext(paths, LABEL_FILE, bottom, LABEL_ALPHA, f"h-text_h-{margin}"),
        )
    )
    return f"[0:V:0]{chain}[v]\n"


def build_preview(step: PreviewStep, paths: PreviewPaths, limits: SandboxLimits) -> PreviewPlan:
    """The command and the private files of a preview, from the step alone (nothing is read or written)."""
    files = {
        GRAPH_FILE: watermark_graph(step.profile, step.label, paths),
        CENTER_FILE: CENTER_TEXT,
        LABEL_FILE: label_text(step.label),
    }
    argv = [
        *ffmpeg_prefix(),
        "-filter_complex_threads",
        THREADS,
        "-threads",
        THREADS,
        *input_options(step.demuxer, max_pixels=max_pixels("VIDEO", limits)),
        "-i",
        file_url(paths.source),
        "-/filter_complex",
        graph_path(paths.scratch / GRAPH_FILE),
        "-map",
        "[v]",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-profile:v",
        "high",
        "-b:v",
        VIDEO_BIT_RATE,
        "-maxrate",
        VIDEO_MAX_RATE,
        "-bufsize",
        VIDEO_BUFFER,
        "-threads",
        THREADS,
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BIT_RATE,
        "-ac",
        "2",
        "-ar",
        "48000",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-fs",
        str(OUTPUT_LIMIT_BYTES),
        "-f",
        "mp4",
        "-n",
        file_url(paths.output),
    ]
    return PreviewPlan(files, tuple(argv))


# ---------------------------------------------------------------------------------------- running
def _result(code: str, report: Mapping[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": "preview", "ok": code == "OK", "code": code, "report": dict(report or {}), **extra}
    )


def _private_file(path: Path, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def _milliseconds(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


def _size(report: ProbeReport) -> dict[str, Any]:
    return {
        "width": report.display_width,
        "height": report.display_height,
        "rotation": report.rotation,
        "duration_ms": _milliseconds(report.duration_s),
    }


def _probe_output(output: Path, limits: SandboxLimits, execute: Execute) -> ProbeReport | str:
    """The preview's probe, or why it could not be read as a video within the limits."""
    run = execute(probe_argv(output, "mov", "VIDEO"), PROBE_LIMITS)
    failure = failure_code(run, "PREVIEW_PROBE")
    if failure is not None:
        return failure
    try:
        raw = json.loads(run.stdout)
    except ValueError:
        return "PREVIEW_PROBE_FAILED"
    if not isinstance(raw, dict):
        return "PREVIEW_PROBE_FAILED"
    report = parse_probe(raw, "VIDEO")
    reasons = check_probe(report, "VIDEO", limits)
    return f"PREVIEW_{reasons[0]}"[:60] if reasons else report


def run_preview(
    step: PreviewStep,
    layout: JobLayout,
    source: ProbeReport,
    limits: SandboxLimits,
    execute: Execute,
    check: Check,
    *,
    scratch_root: Path,
    font: Path = FONT,
) -> StepResult:
    """Make ``out/client-preview.mp4`` from the version probed as ``source``. ``check`` runs before each
    process and raises once nobody waits for the job (``JobAbandoned`` propagates; the scratch files are
    removed)."""
    found = _size(source)
    if (source.display_width, source.display_height) != PROFILE_SIZES[step.profile] or source.rotation != 0:
        return _result("PREVIEW_SOURCE_MISMATCH", {"source": found})
    try:
        output = fresh_output(layout, PREVIEW_OUTPUT)
    except OutputInvalid as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    scratch: Path | None = None
    try:
        scratch = Path(tempfile.mkdtemp(prefix="preview-", dir=scratch_root))
        plan = build_preview(step, PreviewPaths(layout.input(step.input), output, scratch, font), limits)
        for name, content in plan.files.items():
            _private_file(scratch / name, content)
        check()
        run = execute(
            plan.argv,
            ProcessLimits(
                timeout_s=step.timeout_s,
                cpu_seconds=2 * step.timeout_s + 60,
                file_size_bytes=OUTPUT_LIMIT_BYTES + 64 * MIB,  # -fs stops the output first
            ),
        )
        failure = failure_code(run, "PREVIEW")
        if failure is not None:
            return _result(failure, {"error": stderr_excerpt(run.stderr)})
        written = written_output(output)
        if written.size >= OUTPUT_LIMIT_BYTES:
            return _result("PREVIEW_OUTPUT_TOO_LARGE", {"size": written.size})
        check()
        made = _probe_output(output, limits, execute)
        if isinstance(made, str):
            return _result(made)
        report = {"source": found, "output": made.model_dump(mode="json")}
        if (made.display_width, made.display_height) != PREVIEW_SIZES[step.profile] or made.rotation != 0:
            return _result("PREVIEW_SIZE_MISMATCH", report)
        made_ms, source_ms = _milliseconds(made.duration_s), _milliseconds(source.duration_s)
        if made_ms is None or source_ms is None or abs(made_ms - source_ms) > DURATION_TOLERANCE_MS:
            return _result("PREVIEW_DURATION_MISMATCH", report)
        return _result("OK", report, outputs=(written.model_dump(),))
    except OutputInvalid as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    except OSError as exc:  # a file of the preview could not be written (a full scratch, for one)
        return _result("PREVIEW_FAILED", {"error": errno.errorcode.get(exc.errno or 0, type(exc).__name__)})
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
