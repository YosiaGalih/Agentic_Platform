"""QA of a render (docs/phase-2/DESIGN.md section 8).

The format rules on what ffprobe reports, the MP4 boxes read from crafted files, the analysis log parser on a
log FFmpeg 9.1 wrote in the sandbox, the verdict at its boundaries, and ``run_qa`` with a fake in place of the
tools. ``tests/integration/test_render_sandbox.py`` runs the real tools."""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import qa
from app.media_sandbox.decode import DecodeReport
from app.media_sandbox.limits import CompletedRun, ProcessLimits
from app.media_sandbox.protocol import SandboxLimits

from tests.support.render_steps import qa as qa_document
from tests.support.render_steps import qa_step

# What the QA probe (qa_probe_argv) printed for a landscape render of the sandbox.
RENDER_PROBE: dict[str, Any] = {
    "streams": [
        {
            "index": 0,
            "codec_name": "h264",
            "profile": "High",
            "codec_type": "video",
            "width": 1920,
            "height": 1080,
            "sample_aspect_ratio": "1:1",
            "pix_fmt": "yuv420p",
            "r_frame_rate": "30/1",
            "avg_frame_rate": "30/1",
            "disposition": {"attached_pic": 0},
        },
        {
            "index": 1,
            "codec_name": "aac",
            "profile": "LC",
            "codec_type": "audio",
            "sample_rate": "48000",
            "channels": 2,
            "r_frame_rate": "0/0",
            "avg_frame_rate": "0/0",
            "disposition": {"attached_pic": 0},
        },
    ],
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
}
# What the analysis (analysis_argv) logged for a 4 s file: one second of black, 1.5 s of moving pictures, then
# 1.5 s of one grey picture to the end (that freeze has no end in the log) under a 440 Hz tone. The stream
# lines are shortened; everything else is as FFmpeg 9.1 wrote it.
ANALYSIS_LOG = b"""\
[info] Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:/spool/jobs/0d9b1f43/in/render.mp4':
[info]   Duration: 00:00:04.00, start: 0.000000, bitrate: 253 kb/s
[info]   Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 320x240
[info] Stream mapping:
[info]   Stream #0:0 (h264) -> blackdetect:default
[info]   Stream #0:1 (aac) -> ebur128:default
[Parsed_freezedetect_1 @ 0x7f07fe3c54c0] [info] lavfi.freezedetect.freeze_start: 0
[Parsed_blackdetect_0 @ 0x7f07fe3c53c0] [info] black_start:0 black_end:1 black_duration:1
[Parsed_freezedetect_1 @ 0x7f07fe3c54c0] [info] lavfi.freezedetect.freeze_duration: 1
[Parsed_freezedetect_1 @ 0x7f07fe3c54c0] [info] lavfi.freezedetect.freeze_end: 1
[Parsed_freezedetect_1 @ 0x7f07fe3c54c0] [info] lavfi.freezedetect.freeze_start: 2.5
[Parsed_ebur128_2 @ 0x7f07fe3c55c0] [info] Summary:

  Integrated loudness:
    I:         -21.8 LUFS
    Threshold: -31.8 LUFS

  Loudness range:
    LRA:         0.0 LU
    Threshold: -41.8 LUFS
    LRA low:   -21.8 LUFS
    LRA high:  -21.8 LUFS
[out#0/null @ 0x7f07fe50a6c0] [info] video:50KiB audio:750KiB subtitle:0KiB other streams:0KiB
[info] frame=  120 fps=0.0 q=-0.0 Lsize=N/A time=00:00:04.00 bitrate=N/A speed= 141x elapsed=0:00:00.02
"""
SUMMARY = b"[Parsed_ebur128_2 @ 0x7f07fe3c55c0] [info] Summary:\n\n  Integrated loudness:\n"


def summary(lufs: str) -> bytes:
    return SUMMARY + f"    I:         {lufs} LUFS\n    Threshold: -31.8 LUFS\n".encode()


def black(start: str, end: str) -> bytes:
    line = f"[Parsed_blackdetect_0 @ 0x55d0] [info] black_start:{start} black_end:{end} black_duration:1\n"
    return line.encode()


def freeze(event: str, seconds: str) -> bytes:
    return f"[Parsed_freezedetect_1 @ 0x55d1] [info] lavfi.freezedetect.freeze_{event}: {seconds}\n".encode()


# ---------------------------------------------------------------------------------------- format
def probe_with(**changes: Any) -> dict[str, Any]:
    """RENDER_PROBE with stream fields changed: ``video_<field>`` and ``audio_<field>``; None removes one."""
    raw = copy.deepcopy(RENDER_PROBE)
    for key, value in changes.items():
        kind, field = key.split("_", 1)
        stream = raw["streams"][0 if kind == "video" else 1]
        if value is None:
            stream.pop(field, None)
        else:
            stream[field] = value
    return raw


def test_the_probe_of_a_render_passes_the_format_rules() -> None:
    found = qa.parse_qa_probe(RENDER_PROBE)

    assert found == qa.QaFormat(
        container="mov,mp4,m4a,3gp,3g2,mj2",
        video_streams=1,
        audio_streams=1,
        other_streams=0,
        video_codec="h264",
        video_profile="High",
        pixel_format="yuv420p",
        width=1920,
        height=1080,
        square_pixels=True,
        frame_rate="30/1",
        nominal_frame_rate="30/1",
        audio_codec="aac",
        sample_rate=48_000,
        channels=2,
    )
    assert qa.format_failures(found, "landscape_1080p") == []


@pytest.mark.parametrize(
    ("raw", "profile", "failures"),
    [
        (probe_with(video_profile="Main"), "landscape_1080p", ["QA_VIDEO_INVALID"]),
        (probe_with(video_profile="High 10"), "landscape_1080p", ["QA_VIDEO_INVALID"]),
        (probe_with(video_codec_name="hevc"), "landscape_1080p", ["QA_VIDEO_INVALID"]),
        (probe_with(video_pix_fmt="yuvj420p"), "landscape_1080p", ["QA_VIDEO_INVALID"]),
        (probe_with(video_sample_aspect_ratio="4:3"), "landscape_1080p", ["QA_VIDEO_INVALID"]),
        (probe_with(video_width=1280, video_height=720), "landscape_1080p", ["QA_RESOLUTION_MISMATCH"]),
        (RENDER_PROBE, "vertical_1080p", ["QA_RESOLUTION_MISMATCH"]),
        (RENDER_PROBE, "square_1080", ["QA_RESOLUTION_MISMATCH"]),
        # The raw H.264 muxed without -r 30: its timestamps drifted by one tick of the track.
        (probe_with(video_avg_frame_rate="2626560/87551"), "landscape_1080p", ["QA_FRAME_RATE_MISMATCH"]),
        (probe_with(video_r_frame_rate="60/1"), "landscape_1080p", ["QA_FRAME_RATE_MISMATCH"]),
        (probe_with(video_avg_frame_rate="0/0"), "landscape_1080p", ["QA_FRAME_RATE_MISMATCH"]),
        (probe_with(audio_sample_rate="44100"), "landscape_1080p", ["QA_AUDIO_INVALID"]),
        (probe_with(audio_channels=1), "landscape_1080p", ["QA_AUDIO_INVALID"]),
        (probe_with(audio_codec_name="mp3"), "landscape_1080p", ["QA_AUDIO_INVALID"]),
        (probe_with(video_width=None, video_height=None), "landscape_1080p", ["QA_RESOLUTION_MISMATCH"]),
    ],
)
def test_a_render_that_is_not_what_the_profile_asks_fails_the_format(
    raw: dict[str, Any], profile: str, failures: list[str]
) -> None:
    assert qa.format_failures(qa.parse_qa_probe(raw), profile) == failures


def test_streams_other_than_one_video_and_one_audio_fail_the_format() -> None:
    no_audio = copy.deepcopy(RENDER_PROBE)
    del no_audio["streams"][1]
    two_videos = copy.deepcopy(RENDER_PROBE)
    two_videos["streams"].append({**RENDER_PROBE["streams"][0], "index": 2})
    data = copy.deepcopy(RENDER_PROBE)
    data["streams"].append({"index": 2, "codec_type": "data", "codec_name": "bin_data"})
    cover = copy.deepcopy(RENDER_PROBE)
    cover["streams"].append(
        {**RENDER_PROBE["streams"][0], "index": 2, "codec_name": "png", "disposition": {"attached_pic": 1}}
    )
    matroska = copy.deepcopy(RENDER_PROBE)
    matroska["format"]["format_name"] = "matroska,webm"

    assert qa.format_failures(qa.parse_qa_probe(no_audio), "landscape_1080p") == ["QA_AUDIO_INVALID"]
    assert qa.format_failures(qa.parse_qa_probe(two_videos), "landscape_1080p") == ["QA_VIDEO_INVALID"]
    assert qa.format_failures(qa.parse_qa_probe(data), "landscape_1080p") == ["QA_CONTAINER_INVALID"]
    assert qa.format_failures(qa.parse_qa_probe(cover), "landscape_1080p") == ["QA_CONTAINER_INVALID"]
    assert qa.format_failures(qa.parse_qa_probe(matroska), "landscape_1080p") == ["QA_CONTAINER_INVALID"]


def test_a_video_without_sound_passes_only_when_none_is_expected() -> None:
    silent = copy.deepcopy(RENDER_PROBE)
    del silent["streams"][1]

    assert qa.format_failures(qa.parse_qa_probe(silent), "landscape_1080p", audio=False) == []
    assert qa.format_failures(qa.parse_qa_probe(RENDER_PROBE), "landscape_1080p", audio=False) == [
        "QA_AUDIO_INVALID"
    ]


def test_values_of_the_probe_that_are_not_what_they_should_be_read_as_unknown() -> None:
    hostile = probe_with(
        video_profile="High\n[Parsed_ebur128_0 @ 0x1] Summary:",
        video_codec_name="H264; rm -rf /",
        video_width=-1920,
        video_height="1080px",
        video_avg_frame_rate="30/0",
        video_r_frame_rate=30,
        audio_sample_rate=10**12,
        audio_channels=True,
    )
    hostile["format"] = "mp4"

    found = qa.parse_qa_probe(hostile)

    assert found.container == "unknown"
    assert (found.video_profile, found.video_codec, found.width, found.height) == (None, None, None, None)
    assert (found.frame_rate, found.nominal_frame_rate, found.channels) == (None, None, None)
    assert found.sample_rate == 2**31 - 1  # clamped: the report stays within its bounds
    assert qa.format_failures(found, "landscape_1080p") == [
        "QA_CONTAINER_INVALID",
        "QA_VIDEO_INVALID",
        "QA_RESOLUTION_MISMATCH",
        "QA_FRAME_RATE_MISMATCH",
        "QA_AUDIO_INVALID",
    ]


# ----------------------------------------------------------------------------------------- boxes
def box(kind: bytes, payload: bytes = b"") -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


FTYP = box(b"ftyp", b"isom" + (512).to_bytes(4, "big") + b"isomiso2avc1mp41")
MOOV = box(b"moov", b"\x00" * 40)
MDAT = box(b"mdat", b"\x01" * 64)
FASTSTART = FTYP + MOOV + box(b"free") + MDAT


def boxes_of(tmp_path: Path, content: bytes) -> qa.Boxes:
    path = tmp_path / "render.mp4"
    path.write_bytes(content)
    return qa.top_level_boxes(path)


def test_a_faststart_mp4_has_its_index_before_its_media(tmp_path: Path) -> None:
    boxes = boxes_of(tmp_path, FASTSTART)

    assert boxes == qa.Boxes(("ftyp", "moov", "free", "mdat"), "isom", complete=True)
    assert qa.box_failures(boxes) == []


def test_an_mp4_with_its_index_after_its_media_is_not_faststart(tmp_path: Path) -> None:
    boxes = boxes_of(tmp_path, FTYP + box(b"free") + MDAT + MOOV)

    assert boxes.types == ("ftyp", "free", "mdat", "moov")
    assert qa.box_failures(boxes) == ["QA_NOT_FASTSTART"]


def test_64_bit_sizes_and_a_last_box_that_runs_to_the_end_are_read(tmp_path: Path) -> None:
    large_mdat = (1).to_bytes(4, "big") + b"mdat" + (16 + 64).to_bytes(8, "big") + b"\x02" * 64
    open_mdat = (0).to_bytes(4, "big") + b"mdat" + b"\x03" * 100

    large = boxes_of(tmp_path, FTYP + MOOV + large_mdat)
    open_ended = boxes_of(tmp_path, FTYP + MOOV + open_mdat)

    assert large == qa.Boxes(("ftyp", "moov", "mdat"), "isom", complete=True)
    assert open_ended == qa.Boxes(("ftyp", "moov", "mdat"), "isom", complete=True)
    assert qa.box_failures(large) == qa.box_failures(open_ended) == []


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(FASTSTART[:-10], id="the media is cut short"),
        pytest.param(FASTSTART + b"\x00\x00\x00", id="bytes after the last box"),
        pytest.param(FASTSTART + (4).to_bytes(4, "big") + b"free", id="a box smaller than its header"),
        pytest.param(MOOV + FTYP + MDAT, id="ftyp is not first"),
        pytest.param(box(b"ftyp", b"mp42" + bytes(4)) + MOOV + MDAT, id="another brand"),
        pytest.param(box(b"ftyp", b"qt  " + bytes(4)) + MOOV + MDAT, id="a brand with spaces"),
        pytest.param(box(b"ftyp") + MOOV + MDAT, id="ftyp without a brand"),
        pytest.param(FTYP + MOOV + MOOV + MDAT, id="two indexes"),
        pytest.param(FTYP + MOOV, id="no media"),
        pytest.param(FTYP + MDAT, id="no index"),
        pytest.param(FTYP + MOOV + box(b"free") * 40 + MDAT, id="more boxes than are read"),
        pytest.param(b"", id="empty"),
    ],
)
def test_files_that_are_not_a_complete_mp4_of_the_render_fail_the_container_check(
    tmp_path: Path, content: bytes
) -> None:
    assert qa.box_failures(boxes_of(tmp_path, content)) == ["QA_CONTAINER_INVALID"]


def test_box_types_that_are_not_four_lowercase_characters_read_as_unknown(tmp_path: Path) -> None:
    boxes = boxes_of(tmp_path, FTYP + MOOV + box(b"\xa9too") + box(b"UUID") + MDAT)

    assert boxes.types == ("ftyp", "moov", "unknown", "unknown", "mdat")
    assert qa.box_failures(boxes) == []


def test_links_and_fifos_are_not_read_as_a_render(tmp_path: Path) -> None:
    target = tmp_path / "real.mp4"
    target.write_bytes(FASTSTART)
    link = tmp_path / "link.mp4"
    link.symlink_to(target)
    fifo = tmp_path / "fifo.mp4"
    os.mkfifo(fifo)

    with pytest.raises(OSError, match="Too many levels of symbolic links"):
        qa.top_level_boxes(link)
    # Opened without blocking (nobody writes to the FIFO) and refused: it is not a regular file.
    assert qa.top_level_boxes(fifo) == qa.Boxes((), None, complete=False)


def test_the_worker_reads_the_boxes_of_its_own_copy_through_its_descriptor(tmp_path: Path) -> None:
    with open(tmp_path / "copy.mp4", "w+b") as handle:
        handle.write(FASTSTART)
        handle.seek(5)

        assert qa.boxes_of(handle.fileno()) == qa.Boxes(
            ("ftyp", "moov", "free", "mdat"), "isom", complete=True
        )
        assert handle.tell() == 5  # read with pread: the position the worker uploads from does not move
    read, write = os.pipe()
    try:
        assert qa.boxes_of(read) == qa.Boxes((), None, complete=False)
    finally:
        os.close(read)
        os.close(write)


# -------------------------------------------------------------------------------------- analysis
def test_the_analysis_argv_reads_the_render_once_within_its_limits() -> None:
    argv = qa.analysis_argv(Path("/spool/jobs/x/in/render.mp4"), 4000, SandboxLimits())

    assert argv[argv.index("-v") + 1] == "level+info"
    assert argv[argv.index("-reinit_filter") + 1] == "0"
    assert argv[argv.index("-t") + 1] == "5.000000"  # a second past the planned end
    assert argv[argv.index("-max_pixels") + 1] == str(3840 * (2160 + 64))
    assert argv[argv.index("-filter_complex") + 1] == (
        "[0:V:0]blackdetect=d=0.5:pic_th=0.98:pix_th=0.10,freezedetect=n=0.001:d=0.5[v];"
        "[0:a:0]ebur128=framelog=quiet[a]"
    )
    assert argv[argv.index("-i") + 1] == "file:/spool/jobs/x/in/render.mp4"
    assert argv[-3:] == ["-f", "null", "-"]


def test_a_video_without_sound_is_analysed_without_its_loudness() -> None:
    argv = qa.analysis_argv(Path("/spool/jobs/x/in/render.mp4"), 4000, SandboxLimits(), audio=False)

    assert argv[argv.index("-filter_complex") + 1] == (
        "[0:V:0]blackdetect=d=0.5:pic_th=0.98:pix_th=0.10,freezedetect=n=0.001:d=0.5[v]"
    )
    assert argv.count("-map") == 1
    log = black("0", "1") + freeze("start", "2.5")
    assert qa.parse_analysis(log, 4000, audio=False) == qa.QaAnalysis(
        black_ms=1000, frozen_ms=1500, loudness_lufs=None
    )
    with pytest.raises(ValueError, match="loudness summary"):  # a summary of a sound nobody asked about
        qa.parse_analysis(log + summary("-14.0"), 4000, audio=False)


def test_the_log_of_the_analysis_gives_black_frozen_time_and_loudness() -> None:
    assert qa.parse_analysis(ANALYSIS_LOG, 4000) == qa.QaAnalysis(
        black_ms=1000, frozen_ms=2500, loudness_lufs=-21.8
    )


def test_intervals_count_only_within_the_decoded_duration() -> None:
    # The decode said 3 s: the open freeze from 2.5 s lasts half a second, and black logged past the end does
    # not count.
    log = ANALYSIS_LOG.replace(b"black_end:1 ", b"black_end:9 ")

    assert qa.parse_analysis(ANALYSIS_LOG, 3000) == qa.QaAnalysis(
        black_ms=1000, frozen_ms=1500, loudness_lufs=-21.8
    )
    assert qa.parse_analysis(log, 3000).black_ms == 3000


def test_a_freeze_end_without_its_start_and_silence_are_read_as_they_are() -> None:
    log = freeze("end", "2") + freeze("duration", "2") + summary("-70.0")

    assert qa.parse_analysis(log, 4000) == qa.QaAnalysis(black_ms=0, frozen_ms=0, loudness_lufs=-70.0)
    assert qa.parse_analysis(summary("-120.7"), 4000).loudness_lufs == -70.0  # clamped to the gate


@pytest.mark.parametrize(
    ("log", "message"),
    [
        pytest.param(black("0", "1"), "summary is missing", id="no summary"),
        pytest.param(SUMMARY, "summary is missing", id="a summary without its integrated loudness"),
        # Text in the log that looks like a summary of the filters makes it two: refused, not believed.
        pytest.param(summary("-20.0") + summary("-14.0"), "summary is missing", id="two summaries"),
        pytest.param(summary("-14.0") + b"x" * qa.ANALYSIS_STDERR_BYTES, "may have been cut", id="a cut log"),
        pytest.param(black("-1", "1") + summary("-14.0"), "out of range", id="a negative time"),
        pytest.param(freeze("start", "1e999") + summary("-14.0"), "out of range", id="an infinite time"),
    ],
)
def test_a_log_that_is_not_the_complete_log_of_one_pass_is_refused(log: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        qa.parse_analysis(log, 4000)


def test_lines_that_only_look_like_the_filters_are_ignored() -> None:
    log = (
        b"[info]   title: [Parsed_blackdetect_0 @ 0x1] [info] black_start:0 black_end:4 black_duration:4\n"
        b"[Parsed_blackdetect_0 @ 0x55d0] [info] black_start:0 black_end:4 black_duration:4 (forged)\n"
        b"[Parsed_blackdetect_0 @ 0x55d0] [warning] black_start:0 black_end:4 black_duration:4\n"
        + summary("-14.0")
        + b"    I:         -50.0 LUFS\n"  # only the first integrated loudness after the summary counts
    )

    assert qa.parse_analysis(log, 4000) == qa.QaAnalysis(black_ms=0, frozen_ms=0, loudness_lufs=-14.0)


# --------------------------------------------------------------------------------------- verdict
def measures(black_ms: int = 0, frozen_ms: int = 0, loudness: float = -16.0) -> qa.QaAnalysis:
    return qa.QaAnalysis(black_ms=black_ms, frozen_ms=frozen_ms, loudness_lufs=loudness)


@pytest.mark.parametrize(
    ("duration_ms", "failures"),
    [(4000, []), (4100, []), (3900, []), (4101, ["QA_DURATION_MISMATCH"]), (3899, ["QA_DURATION_MISMATCH"])],
)
def test_the_decoded_duration_must_be_within_the_tolerance_of_the_plan(
    duration_ms: int, failures: list[str]
) -> None:
    assert qa.duration_failures(duration_ms, qa_step(qa_document(expected_duration_ms=4000))) == failures


def test_an_unknown_duration_fails() -> None:
    assert qa.duration_failures(None, qa_step(qa_document())) == ["QA_DURATION_MISMATCH"]


@pytest.mark.parametrize(
    ("black_ms", "failures"), [(2000, []), (2001, ["QA_TOO_MUCH_BLACK"]), (4000, ["QA_TOO_MUCH_BLACK"])]
)
def test_more_than_half_of_the_render_black_fails(black_ms: int, failures: list[str]) -> None:
    step = qa_step(qa_document(expected_duration_ms=4000))

    assert qa.qa_verdict(measures(black_ms=black_ms), 4000, step) == (failures, [])


@pytest.mark.parametrize(("frozen_ms", "failures"), [(2500, []), (2501, ["QA_TOO_MUCH_FROZEN"])])
def test_frozen_time_is_judged_on_the_time_that_should_move(frozen_ms: int, failures: list[str]) -> None:
    # 1 s of stills in 4 s: 3 s should move, and more than 1.5 s of them frozen fails.
    step = qa_step(qa_document(expected_duration_ms=4000, still_ms=1000))

    assert qa.qa_verdict(measures(frozen_ms=frozen_ms), 4000, step) == (failures, [])


def test_a_render_made_of_stills_alone_is_never_too_frozen() -> None:
    step = qa_step(qa_document(expected_duration_ms=4000, still_ms=4000))

    assert qa.qa_verdict(measures(frozen_ms=4000), 4000, step) == ([], [])


@pytest.mark.parametrize(
    ("loudness", "warnings"),
    [
        (-23.0, []),
        (-9.0, []),
        (-21.8, []),
        (-23.1, ["QA_LOUDNESS_OUT_OF_RANGE"]),
        (-8.9, ["QA_LOUDNESS_OUT_OF_RANGE"]),
        (-30.0, ["QA_LOUDNESS_OUT_OF_RANGE"]),
        (-70.0, ["QA_LOUDNESS_OUT_OF_RANGE"]),  # silence
    ],
)
def test_loudness_outside_its_range_is_a_warning_never_a_failure(
    loudness: float, warnings: list[str]
) -> None:
    step = qa_step(qa_document(expected_duration_ms=4000))

    assert qa.qa_verdict(measures(loudness=loudness), 4000, step) == ([], warnings)


def test_thresholds_of_the_step_replace_the_defaults() -> None:
    thresholds = {
        "black_max_pct": 0,
        "freeze_max_pct": 10,
        "loudness_min_lufs": -30,
        "loudness_max_lufs": -20,
    }
    step = qa_step(qa_document(expected_duration_ms=4000, thresholds=thresholds))

    assert qa.qa_verdict(measures(black_ms=1, frozen_ms=401, loudness=-25.0), 4000, step) == (
        ["QA_TOO_MUCH_BLACK", "QA_TOO_MUCH_FROZEN"],
        [],
    )


# ------------------------------------------------------------------------------------------- run
class FakeTools:
    """ffprobe answers with ``probe``, FFmpeg's analysis with ``analysis``; every call is recorded."""

    def __init__(self, probe: CompletedRun | None = None, analysis: CompletedRun | None = None) -> None:
        self.probe = probe or CompletedRun(0, json.dumps(RENDER_PROBE).encode(), b"")
        self.analysis = analysis or CompletedRun(0, b"", ANALYSIS_LOG)
        self.calls: list[tuple[list[str], ProcessLimits]] = []

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        self.calls.append((list(argv), limits))
        return self.probe if argv[0].endswith("ffprobe") else self.analysis


class Clock:
    """Returns its times in order, then the last one for ever."""

    def __init__(self, *times: float) -> None:
        self.times = list(times)

    def __call__(self) -> float:
        return self.times.pop(0) if len(self.times) > 1 else self.times[0]


DECODED = DecodeReport(duration_s=4.0, frames=120)


@pytest.fixture
def render_file(tmp_path: Path) -> Path:
    path = tmp_path / "render.mp4"
    path.write_bytes(FASTSTART)
    return path


def run(
    render_file: Path,
    tools: FakeTools,
    decoded: DecodeReport | None = DECODED,
    clock: Clock | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    step = qa_step(qa_document(expected_duration_ms=4000, still_ms=1500, **overrides))
    result = qa.run_qa(step, render_file, decoded, SandboxLimits(), tools, clock=clock or Clock(0.0))
    qa.QaReport.model_validate(
        {k: v for k, v in result.report.items() if k != "error"}
    )  # what the worker does
    return {"ok": result.ok, "code": result.code, **result.report}


def test_a_render_that_meets_its_plan_passes_qa(render_file: Path) -> None:
    tools = FakeTools()

    outcome = run(render_file, tools)

    assert outcome["ok"] is True
    assert outcome["code"] == "OK"
    assert outcome["format"]["width"] == 1920
    assert outcome["boxes"] == ["ftyp", "moov", "free", "mdat"]
    assert outcome["duration_ms"] == 4000
    # 1 s black of 4 s; 2.5 s frozen, of which 1.5 s are stills: 1 s of the 2.5 s that should move.
    assert outcome["analysis"] == {"black_ms": 1000, "frozen_ms": 2500, "loudness_lufs": -21.8}
    assert (outcome["failures"], outcome["warnings"]) == ([], [])
    assert [argv[0].rsplit("/", 1)[-1] for argv, _ in tools.calls] == ["ffprobe", "ffmpeg"]
    probe_limits, analysis_limits = (limits for _, limits in tools.calls)
    assert probe_limits.timeout_s == 60  # capped at the probe's own limit
    assert analysis_limits.timeout_s == 300  # what is left of the step's time
    assert analysis_limits.cpu_seconds == 660
    assert analysis_limits.max_stderr_bytes == qa.ANALYSIS_STDERR_BYTES


def test_a_video_that_should_be_silent_passes_qa_without_a_loudness_warning(render_file: Path) -> None:
    raw = copy.deepcopy(RENDER_PROBE)
    del raw["streams"][1]
    tools = FakeTools(
        probe=CompletedRun(0, json.dumps(raw).encode(), b""),
        analysis=CompletedRun(0, b"", black("0", "1")),
    )

    outcome = run(render_file, tools, audio=False)

    assert (outcome["ok"], outcome["code"], outcome["warnings"]) == (True, "OK", [])
    assert outcome["analysis"] == {"black_ms": 1000, "frozen_ms": 0, "loudness_lufs": None}


def test_a_sound_nobody_expected_fails_qa(render_file: Path) -> None:
    outcome = run(render_file, FakeTools(), audio=False)

    assert (outcome["ok"], outcome["code"]) == (False, "QA_AUDIO_INVALID")


def test_warnings_do_not_fail_qa(render_file: Path) -> None:
    quiet = CompletedRun(
        0, b"", ANALYSIS_LOG.replace(b"-21.8 LUFS\n    Threshold", b"-31.0 LUFS\n    Threshold")
    )

    outcome = run(render_file, FakeTools(analysis=quiet))

    assert (outcome["ok"], outcome["code"]) == (True, "OK")
    assert outcome["warnings"] == ["QA_LOUDNESS_OUT_OF_RANGE"]


def test_too_much_black_fails_qa_with_its_measures(render_file: Path) -> None:
    dark = CompletedRun(0, b"", black("0", "3") + summary("-20.0"))

    outcome = run(render_file, FakeTools(analysis=dark))

    assert (outcome["ok"], outcome["code"]) == (False, "QA_TOO_MUCH_BLACK")
    assert outcome["analysis"]["black_ms"] == 3000


@pytest.mark.parametrize(
    ("probe", "code"),
    [
        (CompletedRun(1, b"", b"[mov @ 0x55d0] moov atom not found\n"), "QA_PROBE_FAILED"),
        (CompletedRun(None, b"", b"", timed_out=True), "QA_PROBE_TIMEOUT"),
        (CompletedRun(None, b"", b"", stdout_overflow=True), "QA_PROBE_OUTPUT_TOO_LARGE"),
        (CompletedRun(0, b"not json", b""), "QA_PROBE_FAILED"),
        (CompletedRun(0, b"[1, 2]", b""), "QA_PROBE_FAILED"),
    ],
)
def test_a_probe_that_fails_stops_qa(render_file: Path, probe: CompletedRun, code: str) -> None:
    tools = FakeTools(probe=probe)

    outcome = run(render_file, tools)

    assert (outcome["ok"], outcome["code"]) == (False, code)
    assert outcome["format"] is None
    assert len(tools.calls) == 1
    if probe.returncode == 1:
        assert outcome["error"] == "[mov] moov atom not found"


def test_format_failures_stop_qa_before_the_analysis(render_file: Path) -> None:
    raw = probe_with(video_width=1280, video_height=720, audio_channels=1)
    tools = FakeTools(probe=CompletedRun(0, json.dumps(raw).encode(), b""))

    outcome = run(render_file, tools)

    assert (outcome["ok"], outcome["code"]) == (False, "QA_RESOLUTION_MISMATCH")
    assert outcome["failures"] == ["QA_RESOLUTION_MISMATCH", "QA_AUDIO_INVALID"]
    assert outcome["analysis"] is None
    assert len(tools.calls) == 1


def test_a_render_that_is_not_faststart_fails_qa(render_file: Path) -> None:
    render_file.write_bytes(FTYP + MDAT + MOOV)

    outcome = run(render_file, FakeTools())

    assert (outcome["ok"], outcome["code"]) == (False, "QA_NOT_FASTSTART")
    assert outcome["boxes"] == ["ftyp", "mdat", "moov"]


def test_a_render_swapped_for_a_link_fails_the_container_check(render_file: Path, tmp_path: Path) -> None:
    link = tmp_path / "link.mp4"
    link.symlink_to(render_file)

    step = qa_step(qa_document(expected_duration_ms=4000))
    result = qa.run_qa(step, link, DECODED, SandboxLimits(), FakeTools(), clock=Clock(0.0))

    assert (result.ok, result.code) == (False, "QA_CONTAINER_INVALID")
    assert result.report["boxes"] == []


@pytest.mark.parametrize(
    "decoded", [None, DecodeReport(duration_s=None, frames=0), DecodeReport(duration_s=4.2, frames=126)]
)
def test_a_decoded_duration_that_does_not_match_the_plan_fails_qa(
    render_file: Path, decoded: DecodeReport | None
) -> None:
    tools = FakeTools()

    outcome = run(render_file, tools, decoded)

    assert (outcome["ok"], outcome["code"]) == (False, "QA_DURATION_MISMATCH")
    assert outcome["analysis"] is None
    assert len(tools.calls) == 1


@pytest.mark.parametrize(
    ("analysis", "code", "error"),
    [
        (
            CompletedRun(1, b"", b"[aac @ 0x55d0] Error decoding\n"),
            "QA_ANALYSIS_FAILED",
            "[aac] Error decoding",
        ),
        (CompletedRun(None, b"", b"", timed_out=True), "QA_ANALYSIS_TIMEOUT", ""),
        (CompletedRun(0, b"", black("0", "1")), "QA_ANALYSIS_FAILED", "the loudness summary is missing"),
    ],
)
def test_an_analysis_that_fails_fails_qa(
    render_file: Path, analysis: CompletedRun, code: str, error: str
) -> None:
    outcome = run(render_file, FakeTools(analysis=analysis))

    assert (outcome["ok"], outcome["code"]) == (False, code)
    assert outcome["error"] == error
    assert outcome["analysis"] is None
    assert outcome["duration_ms"] == 4000


def test_qa_stops_when_its_time_is_up(render_file: Path) -> None:
    before_probe = FakeTools()
    before_analysis = FakeTools()

    first = run(render_file, before_probe, clock=Clock(0.0, 299.5))
    second = run(render_file, before_analysis, clock=Clock(0.0, 10.0, 299.5))

    assert (first["code"], first["format"], len(before_probe.calls)) == ("QA_TIMEOUT", None, 0)
    assert (second["code"], second["duration_ms"], len(before_analysis.calls)) == ("QA_TIMEOUT", 4000, 1)
    assert second["format"]["width"] == 1920
