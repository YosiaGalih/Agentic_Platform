"""The fixed parts of every ffprobe/FFmpeg argv (docs/phase-2/DESIGN.md section 6.2).

- Absolute paths to the pinned static binaries (``mwader/static-ffmpeg:9.1``, copied into the sandbox image).
- ``-hide_banner -v error -max_alloc 268435456``; FFmpeg also gets ``-nostdin -nostats`` (ffprobe has no
  ``-nostdin`` option and never reads stdin; both run with stdin closed).
- Each input: ``-protocol_whitelist file``, the demuxer pinned from the declared format (``-f``), external
  references off for MOV/MP4, and a ``file:`` URL inside the job directory. Never a URL, a playlist, the
  ``concat`` demuxer or an ``image2`` pattern.
- Each FFmpeg input also gets ``-max_pixels``: the decoder refuses any picture larger than the limits of the
  file's kind, wherever it is in the file (a second PNG glued to the first, a mid-stream change of the H.264
  sequence parameters). The probe only reads the first picture.
- Thread counts are explicit: FFmpeg would otherwise size its thread pools from the host's CPU count, which
  can exceed the sandbox's process limit.
"""

from __future__ import annotations

from pathlib import Path

from app.media_sandbox.protocol import MediaKindName, SandboxLimits

FFMPEG = "/usr/local/bin/ffmpeg"
FFPROBE = "/usr/local/bin/ffprobe"
MAX_ALLOC_BYTES = 268_435_456
THREADS = "2"
# libavcodec checks a picture's width rounded up to its stride alignment (at most 64) times its height.
DECODER_ALIGNMENT = 64
# -progress writes one report per period and a last one at the end: at most 720 in the longest decode (two
# hours), each a few hundred bytes, within the 1 MiB the runner keeps of stdout.
PROGRESS_PERIOD_SECONDS = 10


def max_pixels(kind: MediaKindName, limits: SandboxLimits) -> int:
    """The ``-max_pixels`` budget of every picture decoded from a file of ``kind``.

    The limits plus one alignment's worth of columns, so that every picture the limits accept decodes in
    either orientation (2160 x 3840 is checked as 2176 x 3840). Audio files carry only cover art, which gets
    the image budget."""
    if kind == "VIDEO":
        return limits.video_max_long_side * (limits.video_max_short_side + DECODER_ALIGNMENT)
    return limits.image_max_pixels + DECODER_ALIGNMENT * limits.image_max_side


def ffprobe_prefix() -> list[str]:
    return [FFPROBE, "-hide_banner", "-v", "error", "-max_alloc", str(MAX_ALLOC_BYTES), "-threads", "1"]


def ffmpeg_prefix(log_level: str = "error") -> list[str]:
    """``log_level`` is ``error`` except for the QA analysis, which reads what its filters log at ``info``."""
    return [
        FFMPEG,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        log_level,
        "-max_alloc",
        str(MAX_ALLOC_BYTES),
        "-filter_threads",
        THREADS,
    ]


def input_options(demuxer: str, *, max_pixels: int | None) -> list[str]:
    """Options placed before each ``-i``: local files only, the pinned demuxer and the decoders' pixel budget
    (``None`` only for ffprobe, see ``app.media_sandbox.probe.probe_argv``)."""
    options = ["-protocol_whitelist", "file", "-f", demuxer]
    if demuxer == "mov":
        # Both are off by default; stated here so that a changed default cannot open other local files.
        options += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    if max_pixels is not None:
        options += ["-max_pixels", str(max_pixels)]
    return options


def file_url(path: Path) -> str:
    if not path.is_absolute():
        raise ValueError("media paths must be absolute")
    return f"file:{path}"


def decode_argv(source: Path, demuxer: str, max_pixels: int) -> list[str]:
    """Decode every video stream (cover art excluded) and audio stream to nothing; stop at the first error.
    ``-progress`` reports on stdout what was decoded (``app.media_sandbox.decode``)."""
    return [
        *ffmpeg_prefix(),
        "-xerror",
        "-threads",
        THREADS,
        *input_options(demuxer, max_pixels=max_pixels),
        "-i",
        file_url(source),
        "-map",
        "0:V?",
        "-map",
        "0:a?",
        "-progress",
        "pipe:1",
        "-stats_period",
        str(PROGRESS_PERIOD_SECONDS),
        "-f",
        "null",
        "-",
    ]


def version_argv(binary: str) -> list[str]:
    return [binary, "-hide_banner", "-version"]
