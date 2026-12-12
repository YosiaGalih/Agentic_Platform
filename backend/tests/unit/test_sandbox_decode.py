"""What a full decode reports (docs/phase-2/DESIGN.md section 6.2): FFmpeg's ``-progress`` output read into a
bounded report, and the rules the decoded duration and picture count are checked against."""

from __future__ import annotations

from typing import Any

import pytest
from app.media_sandbox.decode import DecodeReport, check_decode, parse_progress
from app.media_sandbox.probe import MAX_INTEGER, MAX_SECONDS
from app.media_sandbox.protocol import MediaKindName, SandboxLimits
from pydantic import ValidationError

LIMITS = SandboxLimits()
MINUTE_OF_AUDIO = SandboxLimits(audio_max_seconds=60)

# As FFmpeg 9.1 writes it for a 2 s clip decoded to the null muxer (one report a period, then the last).
CLIP_PROGRESS = b"""frame=31
fps=0.00
stream_0_0_q=-0.0
bitrate=N/A
total_size=N/A
out_time_us=1000000
out_time_ms=1000000
out_time=00:00:01.000000
dup_frames=0
drop_frames=0
speed=1.99x
progress=continue
frame=60
fps=0.00
stream_0_0_q=-0.0
bitrate=N/A
total_size=N/A
out_time_us=2000000
out_time_ms=2000000
out_time=00:00:02.000000
dup_frames=0
drop_frames=0
speed=  12x
progress=end
"""
SONG_PROGRESS = b"bitrate=N/A\ntotal_size=N/A\nout_time_us=180024000\nspeed= 400x\nprogress=end\n"


def test_the_last_report_of_a_decode_is_read() -> None:
    assert parse_progress(CLIP_PROGRESS) == DecodeReport(duration_s=2.0, frames=60)
    assert parse_progress(SONG_PROGRESS) == DecodeReport(duration_s=180.024, frames=None)  # no video stream


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (b"", None),
        (CLIP_PROGRESS.replace(b"progress=end", b"progress=continue"), None),  # cut short
        (b"frame=0\nout_time_us=N/A\nprogress=end\n", DecodeReport(duration_s=None, frames=0)),
        (
            b"frame=1\nout_time_us=-9223372036854775807\nprogress=end\n",
            DecodeReport(duration_s=None, frames=1),
        ),
        (
            b"frame=99999999999999999\nout_time_us=9999999999999999999\nprogress=end\n",
            DecodeReport(duration_s=MAX_SECONDS, frames=MAX_INTEGER),
        ),
        (b"\x00\xff garbage\nframe=x\nframe=7\nnot a line\nout_time_us=280000\nprogress=end\n", None),
    ],
    ids=["nothing", "no final report", "nothing decoded", "no time", "huge", "noise"],
)
def test_odd_progress_output(stdout: bytes, expected: DecodeReport | None) -> None:
    parsed = parse_progress(stdout)
    if stdout.startswith(b"\x00"):
        assert parsed == DecodeReport(duration_s=0.28, frames=7)  # only well formed lines count
    else:
        assert parsed == expected


@pytest.mark.parametrize(
    ("kind", "demuxer", "report", "limits", "expected"),
    [
        ("VIDEO", "mov", {"duration_s": 600.4, "frames": 18_012}, LIMITS, []),
        ("VIDEO", "mov", {"duration_s": 600.6, "frames": 18_018}, LIMITS, ["TOO_LONG"]),
        ("VIDEO", "mov", {"duration_s": 900.0, "frames": 0}, LIMITS, ["DECODE_FAILED", "TOO_LONG"]),
        ("VIDEO", "mov", {"duration_s": None, "frames": 30}, LIMITS, ["DURATION_UNKNOWN"]),
        ("AUDIO", "mp3", {"duration_s": 900.5, "frames": None}, LIMITS, []),
        ("AUDIO", "mp3", {"duration_s": 901.0, "frames": None}, LIMITS, ["TOO_LONG"]),
        ("AUDIO", "wav", {"duration_s": 61.0, "frames": None}, MINUTE_OF_AUDIO, ["TOO_LONG"]),
        ("AUDIO", "mov", {"duration_s": None, "frames": None}, LIMITS, ["DURATION_UNKNOWN"]),
        ("IMAGE", "png_pipe", {"duration_s": 0.04, "frames": 1}, LIMITS, []),
        ("IMAGE", "png_pipe", {"duration_s": 0.08, "frames": 2}, LIMITS, ["MULTIPLE_IMAGES"]),
        ("IMAGE", "jpeg_pipe", {"duration_s": 0.12, "frames": 3}, LIMITS, []),
        ("IMAGE", "jpeg_pipe", {"duration_s": None, "frames": 0}, LIMITS, ["DECODE_FAILED"]),
        ("IMAGE", "png_pipe", {"duration_s": None, "frames": None}, LIMITS, ["DECODE_FAILED"]),
    ],
)
def test_the_decode_rules(
    kind: MediaKindName, demuxer: str, report: dict[str, Any], limits: SandboxLimits, expected: list[str]
) -> None:
    assert check_decode(DecodeReport.model_validate(report), kind, demuxer, limits) == expected


@pytest.mark.parametrize(
    "report",
    [
        {"duration_s": float("nan"), "frames": 1},
        {"duration_s": float("inf"), "frames": 1},
        {"duration_s": -1.0, "frames": 1},
        {"duration_s": MAX_SECONDS + 1, "frames": 1},
        {"duration_s": 1.0, "frames": -1},
        {"duration_s": 1.0, "frames": MAX_INTEGER + 1},
        {"duration_s": 1.0, "frames": 1, "reasons": []},
        {"duration_s": 1.0},
    ],
)
def test_the_worker_refuses_a_decode_report_the_sandbox_could_not_have_made(report: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DecodeReport.model_validate(report)
