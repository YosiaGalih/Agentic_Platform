"""The copy of a photo that goes out (docs/phase-8/DESIGN.md section 8), in the sandbox.

A phone writes into every photo where and with what it was taken; whoever downloads a post's photo from us
must not find that in it. So the picture is drawn anew: decoded, turned upright, made at most 2160 px on its
longest side, laid on white (a product cut out of its background is transparent, and a JPEG is not) and
written as a plain baseline JPEG. No metadata, no comment, no colour profile and no embedded thumbnail are
copied; the encoder signs nothing (``+bitexact``). The worker reads the result again and accepts nothing but a
picture (``app.domains.media.jpeg``).

Known limit: a colour profile is dropped, not applied, so a photo in a wide colour space (Display P3 of some
phones) looks slightly paler. The command is made of fixed tokens, the numbers computed here and paths this
package chose; nothing of the photo's name or text gets near it."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options, max_pixels
from app.media_sandbox.files import OutputInvalid, fresh_output, written_output
from app.media_sandbox.limits import MIB, Execute, ProcessLimits, failure_code, stderr_excerpt
from app.media_sandbox.probe import ProbeReport
from app.media_sandbox.protocol import PHOTO_OUTPUT, JobLayout, PhotoCopyStep, SandboxLimits, StepResult

MAX_SIDE = 2160
# Noise at 2160 x 2160 is about 6 MB at this quality; anything above the limit is not a photo of ours.
OUTPUT_LIMIT_BYTES = 16 * MIB
COPY_LIMITS = ProcessLimits(timeout_s=120, cpu_seconds=240, file_size_bytes=OUTPUT_LIMIT_BYTES)


def _even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def copy_size(width: int, height: int) -> tuple[int, int]:
    """The size of the copy of a photo shown ``width`` x ``height``: never enlarged, always even."""
    scale = min(1.0, MAX_SIDE / max(width, height))
    return _even(width * scale), _even(height * scale)


def copy_argv(source: Path, target: Path, demuxer: str, size: tuple[int, int], budget: int) -> list[str]:
    width, height = size
    return [
        *ffmpeg_prefix(),
        "-threads",
        THREADS,
        *input_options(demuxer, max_pixels=budget),
        "-i",
        file_url(source),
        "-filter_complex",
        f"color=white:s={width}x{height}:r=1,format=rgb24[paper];"
        f"[0:V:0]scale={width}:{height}:flags=lanczos,setsar=1,format=rgba[photo];"
        "[paper][photo]overlay=format=gbrp:shortest=1,"
        "scale=out_color_matrix=bt601:out_range=full:flags=accurate_rnd+full_chroma_int,"
        "format=yuvj420p[copy]",
        "-map",
        "[copy]",
        "-frames:v",
        "1",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-q:v",
        "2",
        "-f",
        "mjpeg",
        "-n",
        file_url(target),
    ]


def _result(code: str, report: Mapping[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": "photo_copy", "ok": code == "OK", "code": code, "report": dict(report or {}), **extra}
    )


def run_photo_copy(
    step: PhotoCopyStep,
    source: Path,
    layout: JobLayout,
    report: ProbeReport,
    limits: SandboxLimits,
    execute: Execute,
) -> StepResult:
    """Make ``out/photo.jpg`` from the photo probed as ``report``."""
    if report.display_width is None or report.display_height is None:
        return _result("PHOTO_SOURCE_INVALID")
    size = copy_size(report.display_width, report.display_height)
    try:
        target = fresh_output(layout, PHOTO_OUTPUT)
        run = execute(copy_argv(source, target, step.demuxer, size, max_pixels("IMAGE", limits)), COPY_LIMITS)
        failure = failure_code(run, "PHOTO")
        if failure is not None:
            return _result(failure, {"error": stderr_excerpt(run.stderr)})
        written = written_output(target)
    except (OutputInvalid, FileNotFoundError) as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    if written.size >= OUTPUT_LIMIT_BYTES:
        return _result("PHOTO_TOO_LARGE", {"size": written.size})
    return _result("OK", {"width": size[0], "height": size[1]}, outputs=(written.model_dump(),))
