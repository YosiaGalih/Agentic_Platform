"""Derivatives of an accepted file (docs/phase-2/DESIGN.md section 5.1): what the library shows before anyone
opens the original.

- ``thumb.jpg``: one frame (video: at 1 s, or mid-clip for shorter clips; image: the image), longest side at
  most 640 px, display orientation and pixel aspect ratio applied.
- ``preview.mp4`` (video only): the first 30 s, short side at most 480 px, H.264 + AAC, at most 30 fps,
  ``+faststart``, the video bit rate capped (``-maxrate``/``-bufsize``) and the file size bounded (``-fs``).

Sizes are computed here from the probe's display size, never taken from the job file. No metadata, chapters,
subtitles or data tracks are copied. HDR sources are converted without tone mapping (best effort, section
6.2). Each output has a ceiling (``MAX_OUTPUT_BYTES``): the sandbox refuses an output above it
(``DERIVATIVE_TOO_LARGE``), and the worker treats one that still reaches it as a broken sandbox.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options
from app.media_sandbox.probe import ProbeReport

THUMBNAIL_NAME = "thumb.jpg"
PREVIEW_NAME = "preview.mp4"
THUMBNAIL_MAX_SIDE = 640
PREVIEW_MAX_SHORT_SIDE = 480
PREVIEW_MAX_SECONDS = 30
PREVIEW_MAX_FPS = 30
THUMBNAIL_AT_SECONDS = 1.0
# 30 s at 4 Mbit/s plus the 8 Mbit buffer is about 16 MB, whatever the picture: noise at an 8:1 aspect ratio
# (480 x 3840) would otherwise reach hundreds of megabytes. -fs stops the muxer well before the ceiling.
PREVIEW_MAX_RATE = "4M"
PREVIEW_BUFFER_SIZE = "8M"
PREVIEW_FILE_LIMIT_BYTES = 48 * 1024 * 1024
# A 640 px JPEG at quality 3 is well under a megabyte.
MAX_OUTPUT_BYTES: Mapping[str, int] = MappingProxyType(
    {THUMBNAIL_NAME: 8 * 1024 * 1024, PREVIEW_NAME: 64 * 1024 * 1024}
)

_STRIP = ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]


def _even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def thumbnail_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, THUMBNAIL_MAX_SIDE / max(width, height))
    return _even(width * scale), _even(height * scale)


def preview_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, PREVIEW_MAX_SHORT_SIDE / min(width, height))
    return _even(width * scale), _even(height * scale)


def _display_size(report: ProbeReport) -> tuple[int, int]:
    if report.display_width is None or report.display_height is None:
        raise ValueError("derivatives need the display size from the probe")
    return report.display_width, report.display_height


def thumbnail_argv(
    source: Path, target: Path, demuxer: str, report: ProbeReport, max_pixels: int
) -> list[str]:
    width, height = thumbnail_size(*_display_size(report))
    seek: list[str] = []
    if report.duration_s:  # video; an image has no duration
        seek = ["-ss", f"{min(THUMBNAIL_AT_SECONDS, report.duration_s / 2):.3f}"]
    return [
        *ffmpeg_prefix(),
        "-threads",
        THREADS,
        *input_options(demuxer, max_pixels=max_pixels),
        *seek,
        "-i",
        file_url(source),
        "-map",
        "0:V:0",
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:flags=bicubic,setsar=1",
        "-an",
        *_STRIP,
        "-q:v",
        "3",
        "-f",
        "mjpeg",
        "-n",
        file_url(target),
    ]


def preview_argv(source: Path, target: Path, demuxer: str, report: ProbeReport, max_pixels: int) -> list[str]:
    width, height = preview_size(*_display_size(report))
    return [
        *ffmpeg_prefix(),
        "-threads",
        THREADS,
        *input_options(demuxer, max_pixels=max_pixels),
        "-i",
        file_url(source),
        "-map",
        "0:V:0",
        "-map",
        "0:a:0?",
        "-t",
        str(PREVIEW_MAX_SECONDS),
        "-vf",
        f"scale={width}:{height}:flags=bicubic,setsar=1,format=yuv420p",
        "-fpsmax",
        str(PREVIEW_MAX_FPS),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-maxrate",
        PREVIEW_MAX_RATE,
        "-bufsize",
        PREVIEW_BUFFER_SIZE,
        "-profile:v",
        "high",
        "-threads",
        THREADS,
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-ac",
        "2",
        "-ar",
        "48000",
        *_STRIP,
        "-movflags",
        "+faststart",
        "-fs",
        str(PREVIEW_FILE_LIMIT_BYTES),
        "-f",
        "mp4",
        "-n",
        file_url(target),
    ]
