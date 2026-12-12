"""Media checks on ffprobe output (docs/phase-2/DESIGN.md section 6): stream rules, codec allowlists,
limits on the display size (after rotation and pixel aspect ratio) and on the coded size, frame rate,
duration and image size, and the bounds of every report. The inputs are ffprobe JSON documents as
``probe_argv`` asks for them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox.probe import (
    MAX_FPS,
    MAX_INTEGER,
    MAX_SECONDS,
    MAX_STREAMS,
    ProbeReport,
    check_probe,
    parse_probe,
    probe_argv,
    warnings,
)
from app.media_sandbox.protocol import MediaKindName, SandboxLimits
from pydantic import ValidationError

LIMITS = SandboxLimits()


def video_stream(**overrides: Any) -> dict[str, Any]:
    stream = {
        "index": 0,
        "codec_name": "h264",
        "codec_type": "video",
        "width": 1920,
        "height": 1080,
        "sample_aspect_ratio": "1:1",
        "r_frame_rate": "30/1",
        "avg_frame_rate": "30/1",
        "duration": "12.000000",
        "disposition": {"attached_pic": 0},
        "tags": {},
    }
    stream.update(overrides)
    return stream


def audio_stream(index: int = 1, **overrides: Any) -> dict[str, Any]:
    stream = {
        "index": index,
        "codec_name": "aac",
        "codec_type": "audio",
        "sample_rate": "48000",
        "channels": 2,
        "r_frame_rate": "0/0",
        "avg_frame_rate": "0/0",
        "duration": "12.000000",
        "disposition": {"attached_pic": 0},
        "tags": {},
    }
    stream.update(overrides)
    return stream


def document(*streams: dict[str, Any], duration: str | None = "12.000000", **extra: Any) -> dict[str, Any]:
    fmt: dict[str, Any] = {"nb_streams": len(streams), "format_name": "mov,mp4,m4a,3gp,3g2,mj2"}
    if duration is not None:
        fmt["duration"] = duration
    return {"streams": list(streams), "format": fmt, **extra}


def reasons(raw: dict[str, Any], kind: MediaKindName = "VIDEO", limits: SandboxLimits = LIMITS) -> list[str]:
    return check_probe(parse_probe(raw, kind), kind, limits)


def report(raw: dict[str, Any], kind: MediaKindName = "VIDEO") -> ProbeReport:
    return parse_probe(raw, kind)


def test_a_phone_clip_is_accepted_and_reported() -> None:
    parsed = report(document(video_stream(), audio_stream()))
    assert check_probe(parsed, "VIDEO", LIMITS) == []
    assert (parsed.display_width, parsed.display_height, parsed.rotation) == (1920, 1080, 0)
    assert (parsed.fps, parsed.duration_s, parsed.has_audio, parsed.hdr) == (30.0, 12.0, True, False)
    assert parsed.format_name == "mov,mp4,m4a,3gp,3g2,mj2"
    assert [s.codec_name for s in parsed.streams] == ["h264", "aac"]
    assert parsed.primary_video is not None
    assert parsed.primary_video.index == 0


@pytest.mark.parametrize("codec", ["h264", "hevc", "prores"])
def test_allowed_video_codecs(codec: str) -> None:
    assert reasons(document(video_stream(codec_name=codec))) == []


@pytest.mark.parametrize("codec", ["aac", "pcm_s16le", "pcm_s24be", "pcm_f32le"])
def test_allowed_audio_codecs_in_video(codec: str) -> None:
    assert reasons(document(video_stream(), audio_stream(codec_name=codec))) == []


@pytest.mark.parametrize(
    "raw",
    [
        document(video_stream(codec_name="vp9")),
        document(video_stream(codec_name="av1")),
        document(video_stream(codec_name="mjpeg")),
        document(video_stream(codec_name=None)),
        document(video_stream(), audio_stream(codec_name="mp3")),
        document(video_stream(), audio_stream(codec_name="opus")),
    ],
    ids=["vp9", "av1", "mjpeg", "unknown", "mp3 audio", "opus audio"],
)
def test_other_codecs_are_refused(raw: dict[str, Any]) -> None:
    assert reasons(raw) == ["CODEC_NOT_ALLOWED"]


def test_attachments_and_unknown_stream_types_are_refused() -> None:
    attachment = {"index": 2, "codec_type": "attachment", "codec_name": "ttf"}
    unknown = {"index": 2, "codec_type": "something"}
    untyped = {"index": 2}
    for extra in (attachment, unknown, untyped):
        assert reasons(document(video_stream(), audio_stream(), extra)) == ["STREAM_NOT_ALLOWED"]


def test_subtitles_data_tracks_and_cover_art_are_ignored() -> None:
    raw = document(
        video_stream(),
        audio_stream(),
        {"index": 2, "codec_type": "subtitle", "codec_name": "mov_text"},
        {
            "index": 3,
            "codec_type": "data",
            "codec_name": None,
        },  # timecode or camera metadata ("tmcd", "mebx")
        video_stream(index=4, codec_name="mjpeg", width=600, height=600, disposition={"attached_pic": 1}),
    )
    parsed = report(raw)
    assert check_probe(parsed, "VIDEO", LIMITS) == []
    assert warnings(parsed) == ["DATA_STREAMS_IGNORED"]
    assert parsed.primary_video is not None
    assert parsed.primary_video.index == 0


def test_cover_art_before_the_video_does_not_become_the_primary_stream() -> None:
    cover = video_stream(index=0, codec_name="png", width=500, height=500, disposition={"attached_pic": 1})
    parsed = report(document(cover, video_stream(index=1, width=1280, height=720)))
    assert check_probe(parsed, "VIDEO", LIMITS) == []
    assert (parsed.display_width, parsed.display_height) == (1280, 720)
    assert parsed.primary_video is not None
    assert parsed.primary_video.index == 1


def test_stream_counts() -> None:
    assert reasons(document(video_stream(), video_stream(index=1))) == ["TOO_MANY_VIDEO_STREAMS"]
    assert reasons(document(audio_stream(index=0))) == ["NO_VIDEO_STREAM"]
    three_audio = document(video_stream(), audio_stream(1), audio_stream(2), audio_stream(3))
    assert reasons(three_audio) == ["TOO_MANY_AUDIO_STREAMS"]
    assert reasons(document(video_stream(), audio_stream(1), audio_stream(2))) == []
    assert reasons(
        document(video_stream(), audio_stream()), limits=SandboxLimits(video_max_audio_streams=0)
    ) == ["TOO_MANY_AUDIO_STREAMS"]


def test_too_many_streams_in_total() -> None:
    subtitles = [{"index": i, "codec_type": "subtitle", "codec_name": "mov_text"} for i in range(1, 30)]
    raw = document(video_stream(), *subtitles)
    parsed = report(raw)
    assert len(parsed.streams) == MAX_STREAMS
    assert parsed.stream_count == 30
    assert check_probe(parsed, "VIDEO", LIMITS) == ["TOO_MANY_STREAMS"]


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (3840, 2160, []),
        (2160, 3840, []),
        (4096, 2160, ["RESOLUTION_TOO_HIGH"]),
        (3840, 2161, ["RESOLUTION_TOO_HIGH"]),
        (2160, 3841, ["RESOLUTION_TOO_HIGH"]),
        (7680, 4320, ["RESOLUTION_TOO_HIGH"]),
    ],
)
def test_resolution_limits_apply_to_the_display_size(width: int, height: int, expected: list[str]) -> None:
    assert reasons(document(video_stream(width=width, height=height))) == expected


def test_rotation_swaps_the_display_size() -> None:
    portrait = report(document(video_stream(side_data_list=[{"rotation": 90}])))
    assert (portrait.display_width, portrait.display_height, portrait.rotation) == (1080, 1920, 90)
    clockwise = report(document(video_stream(side_data_list=[{"rotation": -90}])))
    assert (clockwise.display_width, clockwise.display_height, clockwise.rotation) == (1080, 1920, 270)
    upside_down = report(document(video_stream(side_data_list=[{"rotation": 180}])))
    assert (upside_down.display_width, upside_down.display_height, upside_down.rotation) == (1920, 1080, 180)
    nearly = report(document(video_stream(side_data_list=[{"rotation": -90.00000000001}])))
    assert nearly.rotation == 270
    # The legacy "rotate" tag is clockwise.
    tagged = report(document(video_stream(tags={"rotate": "90"})))
    assert (tagged.display_width, tagged.display_height, tagged.rotation) == (1080, 1920, 270)
    # A 4K portrait clip stored as landscape frames is within the limits.
    assert reasons(document(video_stream(width=3840, height=2160, side_data_list=[{"rotation": 90}]))) == []


@pytest.mark.parametrize("rotation", [45, -30.5, 91])
def test_rotations_other_than_quarter_turns_are_refused(rotation: float) -> None:
    parsed = report(document(video_stream(side_data_list=[{"rotation": rotation}])))
    assert parsed.rotation == -1
    assert check_probe(parsed, "VIDEO", LIMITS) == ["ROTATION_NOT_ALLOWED"]


def test_the_sample_aspect_ratio_corrects_the_display_width() -> None:
    hdv = report(document(video_stream(width=1440, height=1080, sample_aspect_ratio="4:3")))
    assert (hdv.display_width, hdv.display_height) == (1920, 1080)
    # Unknown aspect ratio ("0:1", "N/A") counts as square pixels.
    for unknown in ("0:1", "N/A", None):
        parsed = report(document(video_stream(width=1440, height=1080, sample_aspect_ratio=unknown)))
        assert (parsed.display_width, parsed.display_height) == (1440, 1080)
    # Anamorphic 4K that displays wider than 3840 px is refused.
    assert reasons(document(video_stream(width=3840, height=2160, sample_aspect_ratio="4:3"))) == [
        "RESOLUTION_TOO_HIGH"
    ]


def test_the_coded_size_must_fit_the_limits_too() -> None:
    # Squeezed for display (sample aspect ratio 1:4): shown at 2160 x 3840, decoded at 8640 x 3840.
    squeezed = report(document(video_stream(width=8640, height=3840, sample_aspect_ratio="1:4")))
    assert (squeezed.display_width, squeezed.display_height) == (2160, 3840)
    assert check_probe(squeezed, "VIDEO", LIMITS) == ["RESOLUTION_TOO_HIGH"]
    # A 240 MP photo that displays as 3750 x 8000 (30 MP).
    photo = image("mjpeg", 30000, 8000)
    photo["streams"][0]["sample_aspect_ratio"] = "1:8"
    parsed = report(photo, "IMAGE")
    assert (parsed.display_width, parsed.display_height) == (3750, 8000)
    assert check_probe(parsed, "IMAGE", LIMITS) == ["IMAGE_TOO_LARGE"]
    # What cameras and phones make still passes: anamorphic HDV, and portrait 4K stored as landscape frames.
    assert reasons(document(video_stream(width=1440, height=1080, sample_aspect_ratio="4:3"))) == []
    phone = document(video_stream(width=3840, height=2160, side_data_list=[{"rotation": 90}]))
    assert reasons(phone) == []


@pytest.mark.parametrize(
    ("avg", "nominal", "expected"),
    [
        ("30000/1001", "30000/1001", []),
        ("60000/1001", "60000/1001", []),
        ("60/1", "60/1", []),
        ("120/1", "120/1", ["FPS_TOO_HIGH"]),
        ("120000/1001", "120000/1001", ["FPS_TOO_HIGH"]),
        ("72/1", "72/1", ["FPS_TOO_HIGH"]),
        # Timestamp jitter in the average of a 60 fps clip is not a higher frame rate.
        ("1200000/19996", "60/1", []),
        ("6049/100", "6049/100", []),
        ("6051/100", "6051/100", ["FPS_TOO_HIGH"]),
        # Variable frame rate phone video: a high nominal rate, an ordinary average.
        ("29970/1000", "120/1", []),
        ("0/0", "50/1", []),
        ("0/0", "0/0", ["FPS_UNKNOWN"]),
    ],
)
def test_frame_rate(avg: str, nominal: str, expected: list[str]) -> None:
    assert reasons(document(video_stream(avg_frame_rate=avg, r_frame_rate=nominal))) == expected


def test_duration() -> None:
    assert reasons(document(video_stream(duration="600.000000"), duration="600.000000")) == []
    assert reasons(document(video_stream(duration="601.000000"), duration="601.000000")) == ["TOO_LONG"]
    # The longest of the container and its streams counts.
    assert reasons(document(video_stream(duration="700.0"), duration="12.0")) == ["TOO_LONG"]
    assert reasons(document(video_stream(duration=None), duration=None)) == ["DURATION_UNKNOWN"]
    assert reasons(document(video_stream(), duration="12.0"), limits=SandboxLimits(video_max_seconds=10)) == [
        "TOO_LONG"
    ]


@pytest.mark.parametrize(
    "stream",
    [
        video_stream(width=None, height=None),
        video_stream(width="1920", height="wide"),
        video_stream(width=-1920, height=1080),
        video_stream(width=True, height=1080),
        video_stream(width=0, height=1080),
    ],
)
def test_unknown_dimensions_are_refused(stream: dict[str, Any]) -> None:
    assert "DIMENSIONS_UNKNOWN" in reasons(document(stream))


def test_hdr_sources_are_accepted_with_a_warning() -> None:
    for transfer in ("arib-std-b67", "smpte2084"):
        parsed = report(document(video_stream(codec_name="hevc", color_transfer=transfer)))
        assert parsed.hdr is True
        assert check_probe(parsed, "VIDEO", LIMITS) == []
        assert warnings(parsed) == ["HDR_SOURCE"]
    assert report(document(video_stream(color_transfer="bt709"))).hdr is False


def image(codec: str = "png", width: int = 4000, height: int = 3000, **extra: Any) -> dict[str, Any]:
    stream = {
        "index": 0,
        "codec_name": codec,
        "codec_type": "video",
        "width": width,
        "height": height,
        "sample_aspect_ratio": "1:1",
        "r_frame_rate": "25/1",
        "avg_frame_rate": "25/1",
        "disposition": {"attached_pic": 0},
    }
    return {
        "streams": [stream],
        "format": {"nb_streams": 1, "format_name": f"{codec}_pipe"},
        **extra,
    }


def test_images() -> None:
    photo = report(image(), "IMAGE")
    assert check_probe(photo, "IMAGE", LIMITS) == []
    assert (photo.display_width, photo.display_height, photo.fps, photo.duration_s) == (
        4000,
        3000,
        None,
        None,
    )
    assert reasons(image("mjpeg"), "IMAGE") == []
    assert reasons(image("gif"), "IMAGE") == ["CODEC_NOT_ALLOWED"]
    assert reasons(image(width=9000, height=100), "IMAGE") == ["IMAGE_TOO_LARGE"]
    assert reasons(image(width=8192, height=4882), "IMAGE") == []  # 39.99 MP
    assert reasons(image(width=8000, height=5001), "IMAGE") == ["IMAGE_TOO_LARGE"]  # 40.008 MP
    assert reasons(image(), "IMAGE", SandboxLimits(image_max_side=2000)) == ["IMAGE_TOO_LARGE"]


def test_the_exif_orientation_of_a_photo_is_its_display_orientation() -> None:
    raw = image(
        "mjpeg", 4000, 3000, frames=[{"media_type": "video", "side_data_list": [{"rotation": -90}, {}]}]
    )
    parsed = report(raw, "IMAGE")
    assert (parsed.display_width, parsed.display_height, parsed.rotation) == (3000, 4000, 270)
    assert check_probe(parsed, "IMAGE", LIMITS) == []


def test_an_image_with_sound_or_without_a_picture_is_refused() -> None:
    with_sound = image()
    with_sound["streams"].append(audio_stream())
    assert reasons(with_sound, "IMAGE") == ["STREAM_NOT_ALLOWED"]
    assert reasons({"streams": [], "format": {"nb_streams": 0}}, "IMAGE") == ["NO_VIDEO_STREAM"]


def music(*streams: dict[str, Any], duration: str = "180.0") -> dict[str, Any]:
    return {
        "streams": list(streams),
        "format": {"nb_streams": len(streams), "format_name": "mp3", "duration": duration},
    }


def test_audio() -> None:
    mp3 = audio_stream(0, codec_name="mp3")
    assert reasons(music(mp3), "AUDIO") == []
    assert reasons(music(audio_stream(0, codec_name="pcm_s16le")), "AUDIO") == []
    assert reasons(music(audio_stream(0, codec_name="aac")), "AUDIO") == []
    assert reasons(music(audio_stream(0, codec_name="vorbis")), "AUDIO") == ["CODEC_NOT_ALLOWED"]
    assert reasons(music(mp3, duration="901.0"), "AUDIO") == ["TOO_LONG"]
    assert reasons(music(mp3, duration="900.0"), "AUDIO") == []
    assert reasons(music(), "AUDIO") == ["NO_AUDIO_STREAM"]
    assert reasons(music(mp3, audio_stream(1, codec_name="mp3")), "AUDIO") == ["TOO_MANY_AUDIO_STREAMS"]
    # Album art is cover art, a real video track is not.
    cover = video_stream(index=1, codec_name="mjpeg", width=500, height=500, disposition={"attached_pic": 1})
    assert reasons(music(mp3, cover), "AUDIO") == []
    assert reasons(music(mp3, video_stream(index=1)), "AUDIO") == ["STREAM_NOT_ALLOWED"]


def test_malformed_ffprobe_output_never_raises() -> None:
    for raw in (
        {},
        {"streams": "nope", "format": []},
        {"streams": [None, 1, "x", {"index": "zero"}], "format": {"duration": "1e309"}},
        {"streams": [video_stream(side_data_list="weird", tags=["x"], disposition=None)]},
    ):
        parsed = parse_probe(raw, "VIDEO")
        assert isinstance(check_probe(parsed, "VIDEO", LIMITS), list)
    assert report({"streams": [], "format": {"duration": "1e309"}}).duration_s is None
    assert report({"streams": [video_stream(codec_name="H264 <script>")]}).streams[0].codec_name is None


def test_absurd_values_are_clamped_and_refused_for_what_they_are() -> None:
    huge = 10**12 - 1  # twelve digits: the most ffprobe's output is read as
    raw = document(
        video_stream(
            width=huge,
            height=huge,
            sample_aspect_ratio="999999999:1",
            avg_frame_rate="999999999/1",
            duration=str(huge),
        ),
        duration=str(huge),
    )
    raw["format"]["nb_streams"] = huge
    parsed = report(raw)
    assert parsed.streams[0].width == parsed.streams[0].height == MAX_INTEGER
    assert (parsed.display_width, parsed.display_height) == (MAX_INTEGER, MAX_INTEGER)
    assert (parsed.duration_s, parsed.fps, parsed.stream_count) == (MAX_SECONDS, MAX_FPS, MAX_INTEGER)
    assert check_probe(parsed, "VIDEO", LIMITS) == [
        "TOO_MANY_STREAMS",
        "RESOLUTION_TOO_HIGH",
        "FPS_TOO_HIGH",
        "TOO_LONG",
    ]
    # What the sandbox reports, the worker can validate again.
    assert ProbeReport.model_validate(parsed.model_dump(mode="json")) == parsed
    assert report(document(video_stream(index=-1))).streams == ()


@pytest.mark.parametrize(
    "change",
    [
        {"duration_s": float("nan")},
        {"duration_s": float("inf")},
        {"duration_s": -1.0},
        {"fps": float("nan")},
        {"fps": 0.0},
        {"display_width": -1920},
        {"display_width": 0},
        {"display_height": MAX_INTEGER + 1},
        {"rotation": 45},
        {"format_name": "<script>alert(1)</script>"},
        {"format_name": "x" * 65},
        {"stream_count": -1},
        {"streams": [{"index": 0, "codec_type": "video"}] * (MAX_STREAMS + 1)},
        {"streams": [{"index": 0, "codec_type": "video", "width": -1}]},
        {"streams": [{"index": 0, "codec_type": "video", "codec_name": "H264 \u202e"}]},
        {"streams": [{"index": -1, "codec_type": "video"}]},
        {"streams": [{"index": 0, "codec_type": "audio", "sample_rate": float("inf")}]},
    ],
    ids=lambda change: next(iter(change)),
)
def test_the_worker_refuses_a_report_the_sandbox_could_not_have_made(change: dict[str, Any]) -> None:
    valid = report(document(video_stream(), audio_stream())).model_dump(mode="json")
    assert ProbeReport.model_validate(valid).duration_s == 12.0
    with pytest.raises(ValidationError):
        ProbeReport.model_validate({**valid, **change})


@pytest.mark.parametrize(
    ("demuxer", "kind"), [("mov", "VIDEO"), ("png_pipe", "IMAGE"), ("jpeg_pipe", "IMAGE"), ("mp3", "AUDIO")]
)
def test_probe_argv(demuxer: str, kind: MediaKindName) -> None:
    source = Path("/spool/jobs/x/in/original")
    argv = probe_argv(source, demuxer, kind)
    assert argv[0] == "/usr/local/bin/ffprobe"
    assert argv[1:9] == [
        "-hide_banner",
        "-v",
        "error",
        "-max_alloc",
        "268435456",
        "-threads",
        "1",
        "-protocol_whitelist",
    ]
    assert argv[9] == "file"
    assert argv[argv.index("-f") + 1] == demuxer
    assert argv.index("-f") < argv.index("-i")
    assert argv[-2:] == ["-i", f"file:{source}"]
    assert ("-enable_drefs" in argv) == (demuxer == "mov")
    assert ("-read_intervals" in argv) == (kind == "IMAGE")
    assert "-max_pixels" not in argv  # the size of the first picture is what the limits check
    assert not any(token in " ".join(argv) for token in ("http", "concat", "%d", "pipe:"))


def test_probe_argv_needs_an_absolute_path() -> None:
    with pytest.raises(ValueError, match="absolute"):
        probe_argv(Path("in/original"), "mov", "VIDEO")
