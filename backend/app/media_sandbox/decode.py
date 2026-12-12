"""What the full decode of a file reports, and the rules it is checked against (docs/phase-2/DESIGN.md section
6.2).

The probe reads headers and the first picture; the decode reads the whole file, so it is the decode that
says how long a file plays and how many pictures it holds. FFmpeg's ``-progress`` output (``key=value``
lines; the last report ends with ``progress=end``) gives the decoded video frames and the end of the last
decoded frame or sample. ``check_decode`` returns the reasons, as codes, why the file is refused (empty:
accepted). The sandbox checks a decode and the worker checks the report again, as with the probe.

- Video and audio: the decoded duration must be known and within the limit, with half a second of slack for
  the last frame and audio padding. Headers that claim less than the file plays do not get it past the limit,
  and the decoded duration is the one stored: it is what a render can read.
- Images: at least one picture. A PNG holds exactly one: two PNG files glued together are not a PNG, and the
  second picture would be one nobody reviewed. A JPEG may carry more (the MPF previews of cameras, the gain
  map of an Ultra HDR photo); they are decoded within the pixel budget too, and only the first is used.
- Video: at least one decoded frame.
"""

from __future__ import annotations

import re
from typing import Final

from app.media_sandbox.probe import MAX_INTEGER, MAX_SECONDS, Count, Report, Seconds
from app.media_sandbox.protocol import MediaKindName, SandboxLimits

DURATION_SLACK_SECONDS: Final = 0.5
_LINE = re.compile(rb"([a-z0-9_]{1,32})=(\S{1,32})")
_UNSIGNED = re.compile(rb"\d{1,19}")


class DecodeReport(Report):
    duration_s: Seconds | None  # the end of the last decoded frame or sample; None if nothing was decoded
    frames: Count | None  # decoded video frames; None for a file without a video stream


def parse_progress(stdout: bytes) -> DecodeReport | None:
    """The last report of ``-progress``; ``None`` when there is no final report (``progress=end``)."""
    frames: int | None = None
    microseconds: int | None = None
    ended = False
    for line in stdout.splitlines():
        match = _LINE.fullmatch(line.strip())
        if match is None:
            continue
        key, value = match[1], match[2]
        number = int(value) if _UNSIGNED.fullmatch(value) else None  # "N/A" or a negative time: unknown
        if key == b"frame":
            frames = number
        elif key == b"out_time_us":
            microseconds = number
        elif key == b"progress":
            ended = value == b"end"
    if not ended:
        return None
    return DecodeReport(
        duration_s=None if microseconds is None else min(MAX_SECONDS, round(microseconds / 1_000_000, 3)),
        frames=None if frames is None else min(frames, MAX_INTEGER),
    )


def check_decode(report: DecodeReport, kind: MediaKindName, demuxer: str, limits: SandboxLimits) -> list[str]:
    """Why the decoded file is refused for ``kind`` (empty list: it is accepted)."""
    if kind == "IMAGE":
        if not report.frames:
            return ["DECODE_FAILED"]
        if report.frames > 1 and demuxer == "png_pipe":
            return ["MULTIPLE_IMAGES"]
        return []
    reasons = []
    if kind == "VIDEO" and not report.frames:
        reasons.append("DECODE_FAILED")
    maximum = limits.video_max_seconds if kind == "VIDEO" else limits.audio_max_seconds
    if report.duration_s is None:
        reasons.append("DURATION_UNKNOWN")
    elif report.duration_s > maximum + DURATION_SLACK_SECONDS:
        reasons.append("TOO_LONG")
    return reasons
