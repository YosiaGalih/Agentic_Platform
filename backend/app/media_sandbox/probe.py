"""ffprobe a file and check it against the media rules of docs/phase-2/DESIGN.md section 6.

``parse_probe`` turns ffprobe's JSON into a small ``ProbeReport`` (no tags, no file-controlled text);
``check_probe`` returns the reasons, as ``[A-Z_]`` codes, why the file is refused (empty: accepted).

Display size: phones store portrait video as landscape frames plus a display rotation, and some cameras use
non-square pixels. Limits and derivatives use the size the file is displayed at: width times the sample aspect
ratio, swapped when the rotation is 90 or 270 degrees (images carry their EXIF orientation on the frame).
Stream rules: attachments and unknown stream types are refused; subtitles, data tracks (timecode and camera
metadata, which phones and cameras add) and cover art are ignored and never reach a derivative or a render.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.media_sandbox.commands import ffprobe_prefix, file_url, input_options
from app.media_sandbox.protocol import MediaKindName, SandboxLimits

MAX_STREAMS = 16  # streams a file may declare in total; more is refused (TOO_MANY_STREAMS)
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
_NAME = re.compile(r"[a-z0-9_,.-]{1,64}")


def probe_argv(source: Path, demuxer: str, kind: MediaKindName) -> list[str]:
    argv = [*ffprobe_prefix(), *input_options(demuxer)]
    if kind == "IMAGE":
        # The EXIF orientation of a JPEG is side data of the decoded frame: read the first (only) frame.
        argv += ["-show_entries", _ENTRIES + _IMAGE_ENTRIES, "-read_intervals", "%+#1"]
    else:
        argv += ["-show_entries", _ENTRIES]
    return [*argv, "-of", "json=compact=1", "-i", file_url(source)]


class _Report(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProbeStream(_Report):
    index: int
    codec_type: str
    codec_name: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    channels: int | None = None
    sample_rate: int | None = None
    attached_pic: bool = False


class ProbeReport(_Report):
    format_name: str
    duration_s: float | None
    stream_count: int  # as the file declares it
    streams: tuple[ProbeStream, ...]  # at most MAX_STREAMS
    display_width: int | None
    display_height: int | None
    rotation: int  # counter-clockwise degrees: 0, 90, 180 or 270 (-1: not a quarter turn)
    fps: float | None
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
            return round(rate[0] / rate[1], 3)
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
    index = _int(raw.get("index"))
    codec_type = _name(raw.get("codec_type")) or "unknown"
    if index is None:
        return None
    disposition = raw.get("disposition")
    attached = isinstance(disposition, Mapping) and _int(disposition.get("attached_pic")) == 1
    return ProbeStream(
        index=index,
        codec_type=codec_type,
        codec_name=_name(raw.get("codec_name")),
        width=_int(raw.get("width")),
        height=_int(raw.get("height")),
        fps=_rate(raw) if codec_type == "video" else None,
        channels=_int(raw.get("channels")),
        sample_rate=_int(raw.get("sample_rate")),
        attached_pic=attached,
    )


def _display_size(raw: Mapping[str, Any], rotation: int) -> tuple[int | None, int | None]:
    width, height = _int(raw.get("width")), _int(raw.get("height"))
    if width is None or height is None or width <= 0 or height <= 0:
        return None, None
    aspect = _ratio(raw.get("sample_aspect_ratio"), ":")
    if aspect is not None and aspect != (1, 1):
        width = max(1, round(width * aspect[0] / aspect[1]))
    if rotation % 180 == 90:
        width, height = height, width
    return width, height


def parse_probe(raw: Mapping[str, Any], kind: MediaKindName) -> ProbeReport:
    """Build the report from ffprobe's JSON (``probe_argv``). Unknown or malformed values become ``None``."""
    still = kind == "IMAGE"  # an image has no duration or frame rate, whatever the demuxer reports
    format_value = raw.get("format")
    format_section: Mapping[str, Any] = format_value if isinstance(format_value, Mapping) else {}
    raw_streams = [s for s in raw.get("streams") or [] if isinstance(s, Mapping)]
    declared = _int(format_section.get("nb_streams"))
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
    known = [d for d in durations if d is not None and d >= 0]
    transfer = primary_raw.get("color_transfer") if primary_raw is not None else None
    return ProbeReport(
        format_name=_name(format_section.get("format_name")) or "unknown",
        duration_s=round(max(known), 3) if known and not still else None,
        stream_count=declared if declared is not None else len(raw_streams),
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
        if report.display_width is None or report.display_height is None:
            _add(reasons, "DIMENSIONS_UNKNOWN")
        else:
            long_side = max(report.display_width, report.display_height)
            short_side = min(report.display_width, report.display_height)
            if long_side > limits.video_max_long_side or short_side > limits.video_max_short_side:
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
        if report.display_width is None or report.display_height is None:
            _add(reasons, "DIMENSIONS_UNKNOWN")
        elif (
            max(report.display_width, report.display_height) > limits.image_max_side
            or report.display_width * report.display_height > limits.image_max_pixels
        ):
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
