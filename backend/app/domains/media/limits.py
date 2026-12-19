"""Media limits (docs/phase-2/DESIGN.md section 6).

The defaults are ceilings: configuration may lower the byte and duration limits, never raise them
(``BaseAppSettings`` validates this at start-up). Dimensions, frame rate and stream counts are fixed.
This module has no dependencies so that settings, the API and the media worker can all import it.
"""

from __future__ import annotations

from dataclasses import dataclass

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB

# ClamAV 1.5 scans files of at most 2 GiB - 3 bytes (measured with clamd 1.5.5 on 2026-12-12: a stream of
# 2_147_483_645 bytes is scanned, one of 2_147_483_646 is reported as Heuristics.Limits.Exceeded.MaxFileSize).
# Every accepted upload must be scannable, so the "2 GiB" video ceiling stops 3 bytes short of it.
CLAMAV_MAX_FILE_BYTES = 2 * GIB - 3
MAX_VIDEO_BYTES = CLAMAV_MAX_FILE_BYTES
MAX_IMAGE_BYTES = 50 * MIB
MAX_AUDIO_BYTES = 200 * MIB
MAX_VIDEO_SECONDS = 600
MAX_AUDIO_SECONDS = 900
MAX_RENDER_INPUT_BYTES = 8 * GIB


@dataclass(frozen=True, slots=True)
class MediaLimits:
    video_max_bytes: int = MAX_VIDEO_BYTES
    video_max_seconds: int = MAX_VIDEO_SECONDS
    # A landscape 4K frame is 3840x2160; a portrait one 2160x3840. Limits apply to the display size.
    video_max_long_side: int = 3840
    video_max_short_side: int = 2160
    video_max_fps: int = 60
    video_max_video_streams: int = 1
    video_max_audio_streams: int = 2
    image_max_bytes: int = MAX_IMAGE_BYTES
    image_max_side: int = 8192
    image_max_pixels: int = 40_000_000
    audio_max_bytes: int = MAX_AUDIO_BYTES
    audio_max_seconds: int = MAX_AUDIO_SECONDS
    render_max_input_bytes: int = MAX_RENDER_INPUT_BYTES
