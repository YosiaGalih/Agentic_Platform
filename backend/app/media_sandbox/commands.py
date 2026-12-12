"""The fixed parts of every ffprobe/FFmpeg argv (docs/phase-2/DESIGN.md section 6.2).

- Absolute paths to the pinned static binaries (``mwader/static-ffmpeg:9.1``, copied into the sandbox image).
- ``-hide_banner -v error -max_alloc 268435456``; FFmpeg also gets ``-nostdin -nostats`` (ffprobe has no
  ``-nostdin`` option and never reads stdin; both run with stdin closed).
- Each input: ``-protocol_whitelist file``, the demuxer pinned from the declared format (``-f``), external
  references off for MOV/MP4, and a ``file:`` URL inside the job directory. Never a URL, a playlist, the
  ``concat`` demuxer or an ``image2`` pattern.
- Thread counts are explicit: FFmpeg would otherwise size its thread pools from the host's CPU count, which
  can exceed the sandbox's process limit.
"""

from __future__ import annotations

from pathlib import Path

FFMPEG = "/usr/local/bin/ffmpeg"
FFPROBE = "/usr/local/bin/ffprobe"
MAX_ALLOC_BYTES = 268_435_456
THREADS = "2"


def ffprobe_prefix() -> list[str]:
    return [FFPROBE, "-hide_banner", "-v", "error", "-max_alloc", str(MAX_ALLOC_BYTES), "-threads", "1"]


def ffmpeg_prefix() -> list[str]:
    return [
        FFMPEG,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        "error",
        "-max_alloc",
        str(MAX_ALLOC_BYTES),
        "-filter_threads",
        THREADS,
    ]


def input_options(demuxer: str) -> list[str]:
    """Options placed before each ``-i``: local files only and the pinned demuxer."""
    options = ["-protocol_whitelist", "file", "-f", demuxer]
    if demuxer == "mov":
        # Both are off by default; stated here so that a changed default cannot open other local files.
        options += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return options


def file_url(path: Path) -> str:
    if not path.is_absolute():
        raise ValueError("media paths must be absolute")
    return f"file:{path}"


def decode_argv(source: Path, demuxer: str) -> list[str]:
    """Decode every video stream (cover art excluded) and audio stream to nothing; stop at the first error."""
    return [
        *ffmpeg_prefix(),
        "-xerror",
        "-threads",
        THREADS,
        *input_options(demuxer),
        "-i",
        file_url(source),
        "-map",
        "0:V?",
        "-map",
        "0:a?",
        "-f",
        "null",
        "-",
    ]


def version_argv(binary: str) -> list[str]:
    return [binary, "-hide_banner", "-version"]
