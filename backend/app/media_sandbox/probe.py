"""ffprobe a file and check it against the media rules of docs/phase-2/DESIGN.md section 6.

``parse_probe`` turns ffprobe's JSON into a small ``ProbeReport`` (no tags, no file-controlled text);
``check_probe`` returns the reasons, as ``[A-Z_]`` codes, why the file is refused (empty: accepted).

Display size: phones store portrait video as landscape frames plus a display rotation, and some cameras use
non-square pixels. Limits and derivatives use the size the file is displayed at: width times the sample aspect
ratio, swapped when the rotation is 90 or 270 degrees (images carry their EXIF orientation on the frame).
Stream rules: attachments and unknown stream types are refused; subtitles, data tracks (timecode and camera
metadata, which phones and cameras add) and cover art are ignored and never reach a derivative or a render.

Both sizes are checked: the display size above, and the coded size the decoder works at. A file whose
pixels are stretched for display (a sample aspect ratio below 1) must not slip a picture larger than the
limits past them. Every number of a report is bounded (finite, not negative, fits a database integer): the
worker validates the report again, so a sandbox that misbehaves cannot hand it NaN, a negative size or an
unbounded name.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.media_sandbox.commands import ffprobe_prefix, file_url, input_options
from app.media_sandbox.protocol import MediaKindName, SandboxLimits

MAX_STREAMS = 16  # streams a file may declare in total; more is refused (TOO_MANY_STREAMS)
# Bounds of every report. Larger values are clamped when a report is built (they are refused anyway, with
# the reason that names them) and refused when one is validated.
MAX_INTEGER: Final = 2**31 - 1  # a PostgreSQL INTEGER
MAX_SECONDS: Final = 10_000_000.0
MAX_FPS: Final = 1_000_000.0
# The measured average of a variable frame rate clip jitters around its nominal rate: a 60 fps phone clip
# can average 60.02. Half a frame per second absorbs that, and every common rate above a 60 fps limit
# (72, 90, 100, 119.88, 120, 240) is still refused.
FPS_TOLERANCE = 0.5
ROTATION_TOLERANCE = 0.5  # degrees

VIDEO_CODECS = frozenset({"h264", "hevc", "prores"})
PCM_CODECS = frozenset(
    {
        "pcm_u8",
        "pcm_s16le",
        "pcm_s16be",
        "pcm_s24le",
        "pcm_s24be",
        "pcm_s32le",
        "pcm_s32be",
        "pcm_f32le",
        "pcm_f32be",
    }
)
VIDEO_AUDIO_CODECS = PCM_CODECS | {"aac"}
AUDIO_CODECS = PCM_CODECS | {"aac", "mp3"}
IMAGE_CODECS = frozenset({"png", "mjpeg"})
HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})  # PQ and HLG
IGNORED_STREAM_TYPES = frozenset({"subtitle", "data"})

_ENTRIES = (
    "format=format_name,duration,nb_streams"
    ":stream=index,codec_type,codec_name,width,height,sample_aspect_ratio,avg_frame_rate,r_frame_rate,"
    "duration,channels,sample_rate,color_transfer"
    ":stream_disposition=attached_pic:stream_side_data=rotation:stream_tags=rotate"
)
_IMAGE_ENTRIES = ":frame=media_type:frame_side_data=rotation"
_NAME_PATTERN = r"^[a-z0-9_,.-]{1,64}$"
_NAME = re.compile(_NAME_PATTERN)

Name = Annotated[str, StringConstraints(pattern=_NAME_PATTERN)]
Count = Annotated[int, Field(ge=0, le=MAX_INTEGER)]
Size = Annotated[int, Field(ge=1, le=MAX_INTEGER)]
Seconds = Annotated[float, Field(ge=0, le=MAX_SECONDS, allow_inf_nan=False)]
Rate = Annotated[float, Field(gt=0, le=MAX_FPS, allow_inf_nan=False)]


def probe_argv(source: Path, demuxer: str, kind: MediaKindName) -> list[str]:
    # No -max_pixels: ffprobe decodes the first picture only (within -max_alloc and the process limits), and
    # the size it reports is what the limits are checked against. A picture the decoder refused would have no
    # size to report, and an oversized photo would read as DIMENSIONS_UNKNOWN instead of IMAGE_TOO_LARGE.
    argv = [*ffprobe_prefix(), *input_options(demuxer, max_pixels=None)]
    if kind == "IMAGE":
        # The EXIF orientation of a JPEG is side data of the decoded frame: read the first (only) frame.
        argv += ["-show_entries", _ENTRIES + _IMAGE_ENTRIES, "-read_intervals", "%+#1"]
    else:
        argv += ["-show_entries", _ENTRIES]
    return [*argv, "-of", "json=compact=1", "-i", file_url(source)]


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ProbeStream(Report):
    index: Count
    codec_type: Name
    codec_name: Name | None = None
    width: Size | None = None  # the coded size, before the sample aspect ratio and the rotation
    height: Size | None = None
    duration_s: Seconds | None = None  # its own; the file lasts as long as its longest track
    fps: Rate | None = None
    channels: Size | None = None
    sample_rate: Size | None = None
    attached_pic: bool = False


class ProbeReport(Report):
    format_name: Name
    duration_s: Seconds | None
    stream_count: Count  # as the file declares it
    streams: tuple[ProbeStream, ...] = Field(max_length=MAX_STREAMS)
    display_width: Size | None
    display_height: Size | None
    rotation: Literal[-1, 0, 90, 180, 270]  # counter-clockwise degrees (-1: not a quarter turn)
    fps: Rate | None
    has_audio: bool
    hdr: bool

    @property
    def primary_video(self) -> ProbeStream | None:
        return next((s for s in self.streams if s.codec_type == "video" and not s.attached_pic), None)


def _name(value: Any) -> str | None:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,12}", value):
        return int(value)
    return None


def _bounded(value: Any, minimum: int) -> int | None:
    """An integer of ffprobe's output: unknown below ``minimum``, clamped above ``MAX_INTEGER``."""
    number = _int(value)
    return None if number is None or number < minimum else min(number, MAX_INTEGER)


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    numeric = isinstance(value, int | float)
    if not (numeric or (isinstance(value, str) and re.fullmatch(r"-?\d{1,12}(\.\d{1,9})?", value))):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _ratio(value: Any, separator: str) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(rf"(\d{{1,9}}){re.escape(separator)}(\d{{1,9}})", value)
    if match is None:
        return None
    numerator, denominator = int(match[1]), int(match[2])
    return (numerator, denominator) if numerator > 0 and denominator > 0 else None


def _rate(stream: Mapping[str, Any]) -> float | None:
    # The average rate: the nominal r_frame_rate of variable frame rate phone video can be far higher.
    for key in ("avg_frame_rate", "r_frame_rate"):
        rate = _ratio(stream.get(key), "/")
        if rate is not None:
            return min(MAX_FPS, max(0.001, round(rate[0] / rate[1], 3)))
    return None


def _rotation(side_data: Any) -> float | None:
    if isinstance(side_data, list):
        for item in side_data:
            if isinstance(item, Mapping):
                rotation = _float(item.get("rotation"))
                if rotation is not None:
                    return rotation
    return None


def _stream(raw: Mapping[str, Any]) -> ProbeStream | None:
    index = _bounded(raw.get("index"), 0)
    codec_type = _name(raw.get("codec_type")) or "unknown"
    if index is None:
        return None
    disposition = raw.get("disposition")
    attached = isinstance(disposition, Mapping) and _int(disposition.get("attached_pic")) == 1
    duration = _float(raw.get("duration"))
    return ProbeStream(
        index=index,
        codec_type=codec_type,
        codec_name=_name(raw.get("codec_name")),
        width=_bounded(raw.get("width"), 1),
        height=_bounded(raw.get("height"), 1),
        duration_s=None if duration is None or duration < 0 else round(min(duration, MAX_SECONDS), 3),
        fps=_rate(raw) if codec_type == "video" else None,
        channels=_bounded(raw.get("channels"), 1),
        sample_rate=_bounded(raw.get("sample_rate"), 1),
        attached_pic=attached,
    )


def _display_size(raw: Mapping[str, Any], rotation: int) -> tuple[int | None, int | None]:
    width, height = _bounded(raw.get("width"), 1), _bounded(raw.get("height"), 1)
    if width is None or height is None:
        return None, None
    aspect = _ratio(raw.get("sample_aspect_ratio"), ":")
    if aspect is not None and aspect != (1, 1):
        width = min(MAX_INTEGER, max(1, round(width * aspect[0] / aspect[1])))
    if rotation % 180 == 90:
        width, height = height, width
    return width, height


def parse_probe(raw: Mapping[str, Any], kind: MediaKindName) -> ProbeReport:
    """Build the report from ffprobe's JSON (``probe_argv``). Unknown or malformed values become ``None``."""
    still = kind == "IMAGE"  # an image has no duration or frame rate, whatever the demuxer reports
    format_value = raw.get("format")
    format_section: Mapping[str, Any] = format_value if isinstance(format_value, Mapping) else {}
    raw_streams = [s for s in raw.get("streams") or [] if isinstance(s, Mapping)]
    declared = _bounded(format_section.get("nb_streams"), 0)
    streams = tuple(s for s in (_stream(item) for item in raw_streams[:MAX_STREAMS]) if s is not None)

    primary_raw = next(
        (
            s
            for s in raw_streams
            if s.get("codec_type") == "video"
            and not (
                isinstance(s.get("disposition"), Mapping) and _int(s["disposition"].get("attached_pic")) == 1
            )
        ),
        None,
    )
    rotation_degrees = 0.0
    if primary_raw is not None:
        rotation_degrees = _rotation(primary_raw.get("side_data_list")) or 0.0
        if rotation_degrees == 0.0:
            # Legacy tag: clockwise degrees.
            tags = primary_raw.get("tags")
            legacy = _float(tags.get("rotate")) if isinstance(tags, Mapping) else None
            rotation_degrees = -(legacy or 0.0)
        if rotation_degrees == 0.0:
            frames = raw.get("frames")
            first = (
                frames[0] if isinstance(frames, list) and frames and isinstance(frames[0], Mapping) else {}
            )
            rotation_degrees = _rotation(first.get("side_data_list")) or 0.0
    quarter_turns = round(rotation_degrees / 90)
    # Only quarter turns can be displayed without resampling; anything else is refused (rotation -1).
    rotation = (
        (quarter_turns * 90) % 360 if abs(rotation_degrees - quarter_turns * 90) <= ROTATION_TOLERANCE else -1
    )
    display_width, display_height = (
        _display_size(primary_raw, rotation) if primary_raw is not None else (None, None)
    )

    durations = [_float(format_section.get("duration"))] + [_float(s.get("duration")) for s in raw_streams]
    known = [min(d, MAX_SECONDS) for d in durations if d is not None and d >= 0]
    transfer = primary_raw.get("color_transfer") if primary_raw is not None else None
    return ProbeReport(
        format_name=_name(format_section.get("format_name")) or "unknown",
        duration_s=round(max(known), 3) if known and not still else None,
        stream_count=declared if declared is not None else min(len(raw_streams), MAX_INTEGER),
        streams=streams,
        display_width=display_width,
        display_height=display_height,
        rotation=rotation,
        fps=_rate(primary_raw) if primary_raw is not None and not still else None,
        has_audio=any(s.codec_type == "audio" for s in streams),
        hdr=transfer in HDR_TRANSFERS,
    )


def _add(reasons: list[str], code: str) -> None:
    if code not in reasons:
        reasons.append(code)


def check_probe(report: ProbeReport, expected_kind: MediaKindName, limits: SandboxLimits) -> list[str]:
    """Why the file is refused for ``expected_kind`` (empty list: it is accepted)."""
    reasons: list[str] = []
    if report.stream_count > MAX_STREAMS or len(report.streams) > MAX_STREAMS:
        _add(reasons, "TOO_MANY_STREAMS")
    for stream in report.streams:
        if stream.codec_type not in ("video", "audio", *IGNORED_STREAM_TYPES):
            _add(reasons, "STREAM_NOT_ALLOWED")  # attachments (embedded fonts, files) and unknown types
    videos = [s for s in report.streams if s.codec_type == "video" and not s.attached_pic]
    audios = [s for s in report.streams if s.codec_type == "audio"]
    if expected_kind == "VIDEO":
        _check_video(report, videos, audios, limits, reasons)
    elif expected_kind == "IMAGE":
        _check_image(report, videos, audios, limits, reasons)
    else:
        _check_audio(report, videos, audios, limits, reasons)
    return reasons


def _check_duration(report: ProbeReport, maximum: int, reasons: list[str]) -> None:
    if report.duration_s is None:
        _add(reasons, "DURATION_UNKNOWN")
    elif report.duration_s > maximum:
        _add(reasons, "TOO_LONG")


def _check_codecs(streams: Sequence[ProbeStream], allowed: frozenset[str], reasons: list[str]) -> None:
    if any(s.codec_name not in allowed for s in streams):
        _add(reasons, "CODEC_NOT_ALLOWED")


def _check_video(
    report: ProbeReport,
    videos: Sequence[ProbeStream],
    audios: Sequence[ProbeStream],
    limits: SandboxLimits,
    reasons: list[str],
) -> None:
    if not videos:
        _add(reasons, "NO_VIDEO_STREAM")
    elif len(videos) > 1:
        _add(reasons, "TOO_MANY_VIDEO_STREAMS")
    if len(audios) > limits.video_max_audio_streams:
        _add(reasons, "TOO_MANY_AUDIO_STREAMS")
    _check_codecs(videos, VIDEO_CODECS, reasons)
    _check_codecs(audios, VIDEO_AUDIO_CODECS, reasons)
    if report.rotation < 0:
        _add(reasons, "ROTATION_NOT_ALLOWED")
    if videos:
        coded = (videos[0].width, videos[0].height)
        for width, height in ((report.display_width, report.display_height), coded):
            if width is None or height is None:
                _add(reasons, "DIMENSIONS_UNKNOWN")
            elif (
                max(width, height) > limits.video_max_long_side
                or min(width, height) > limits.video_max_short_side
            ):
                _add(reasons, "RESOLUTION_TOO_HIGH")
        if report.fps is None:
            _add(reasons, "FPS_UNKNOWN")
        elif report.fps > limits.video_max_fps + FPS_TOLERANCE:
            _add(reasons, "FPS_TOO_HIGH")
    _check_duration(report, limits.video_max_seconds, reasons)


def _check_image(
    report: ProbeReport,
    videos: Sequence[ProbeStream],
    audios: Sequence[ProbeStream],
    limits: SandboxLimits,
    reasons: list[str],
) -> None:
    if not videos:
        _add(reasons, "NO_VIDEO_STREAM")
    elif len(videos) > 1:
        _add(reasons, "TOO_MANY_VIDEO_STREAMS")
    if audios:
        _add(reasons, "STREAM_NOT_ALLOWED")
    _check_codecs(videos, IMAGE_CODECS, reasons)
    if report.rotation < 0:
        _add(reasons, "ROTATION_NOT_ALLOWED")
    if videos:
        coded = (videos[0].width, videos[0].height)
        for width, height in ((report.display_width, report.display_height), coded):
            if width is None or height is None:
                _add(reasons, "DIMENSIONS_UNKNOWN")
            elif max(width, height) > limits.image_max_side or width * height > limits.image_max_pixels:
                _add(reasons, "IMAGE_TOO_LARGE")


def _check_audio(
    report: ProbeReport,
    videos: Sequence[ProbeStream],
    audios: Sequence[ProbeStream],
    limits: SandboxLimits,
    reasons: list[str],
) -> None:
    if videos:
        _add(reasons, "STREAM_NOT_ALLOWED")  # cover art (attached_pic) is fine, a video track is not
    if not audios:
        _add(reasons, "NO_AUDIO_STREAM")
    elif len(audios) > 1:
        _add(reasons, "TOO_MANY_AUDIO_STREAMS")
    _check_codecs(audios, AUDIO_CODECS, reasons)
    _check_duration(report, limits.audio_max_seconds, reasons)


HDR_SOURCE = "HDR_SOURCE"
DATA_STREAMS_IGNORED = "DATA_STREAMS_IGNORED"
# Every code ``warnings`` can return, in the order it returns them. The API shows only these.
WARNING_CODES = (HDR_SOURCE, DATA_STREAMS_IGNORED)


def warnings(report: ProbeReport) -> list[str]:
    found = []
    if report.hdr:
        found.append(HDR_SOURCE)  # accepted; colour conversion of HDR is best effort (section 6.2)
    if any(s.codec_type == "data" for s in report.streams):
        found.append(DATA_STREAMS_IGNORED)
    return found
