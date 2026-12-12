"""The render builder (docs/phase-2/DESIGN.md sections 6.3 and 7): the segments of a timeline, how pictures
are placed, and the commands and filtergraphs of a render, all built from validated numbers and enums. The
real tools run these in ``tests/integration/test_render_sandbox.py``."""

from __future__ import annotations

import itertools
import random
from pathlib import Path

import pytest
from app.media_sandbox import commands, render
from app.media_sandbox import filtergraph as fg
from app.media_sandbox.filtergraph import Placement
from app.media_sandbox.protocol import RenderScene, RenderText, SandboxLimits
from app.media_sandbox.render import RenderPaths, Segment, Span, build_render, plan_segments

from tests.support.render_steps import (
    clip,
    crossfade,
    music,
    photo,
    render_step,
    scene,
    song,
    text,
)
from tests.support.render_steps import render as render_document

JOB = Path("/spool/jobs/0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c003")
PATHS = RenderPaths(
    inputs=JOB / "in",
    work=JOB / "work",
    scratch=Path("/scratch/render-abc123"),  # the sandbox's tmpfs
    output=JOB / "out" / "render.mp4",
    font=Path("/app/app/media_sandbox/fonts/NotoSans-Bold.ttf"),
)
LIMITS = SandboxLimits()
TO_BT709 = "flags=bicubic:out_color_matrix=bt709:out_range=tv"


def scenes_of(*documents: dict[str, object]) -> tuple[RenderScene, ...]:
    return tuple(RenderScene.model_validate(document) for document in documents)


# The grid ---------------------------------------------------------------------------------------------------


def test_times_are_rounded_to_the_frame_grid_half_up() -> None:
    assert [fg.frames(ms) for ms in (0, 16, 17, 33, 1300, 3500, 180_000)] == [0, 0, 1, 1, 39, 105, 5400]
    with pytest.raises(ValueError, match="never negative"):
        fg.frames(-1)


def test_numbers_are_written_in_one_exact_form() -> None:
    assert fg.seconds(1_500_000) == "1.500000"
    assert fg.seconds(0) == "0.000000"
    assert fg.frame_seconds(15) == "0.500000"
    assert fg.frame_seconds(1) == "0.033333"  # rounded down to the microsecond
    assert [fg.volume(p) for p in (0, 5, 80, 100)] == ["0.00", "0.05", "0.80", "1.00"]
    with pytest.raises(ValueError, match="percentage"):
        fg.volume(101)


def test_the_segments_of_a_timeline() -> None:
    """1.3 s, then 1.5 s crossfading in over 0.5 s, then a cut to 2 s: 129 frames in four segments."""
    scenes = scenes_of(
        scene(length_ms=1300),
        crossfade("clip.mp4", 500, start_ms=2000, length_ms=1500),
        scene("photo.png", length_ms=2000),
    )
    assert render.scene_frames(scenes) == [(0, 39), (24, 69), (69, 129)]
    assert plan_segments(scenes) == (
        Segment(24, (Span(0, 0, 24),)),
        Segment(15, (Span(0, 24, 15), Span(1, 0, 15))),
        Segment(30, (Span(1, 15, 30),)),
        Segment(60, (Span(2, 0, 60),)),
    )


def test_two_crossfades_around_a_short_scene_leave_it_no_segment_of_its_own() -> None:
    """The middle scene (600 ms) is all crossfades: 300 ms in and 300 ms out."""
    scenes = scenes_of(
        scene(length_ms=1000), crossfade("clip.mp4", 300, length_ms=600), crossfade("clip.mp4", 300)
    )
    segments = plan_segments(scenes)
    assert [len(segment.spans) for segment in segments] == [1, 2, 2, 1]
    assert sum(segment.frames for segment in segments) == fg.frames(1000 + 300 + 1700)


def random_scenes(rng: random.Random) -> tuple[RenderScene, ...]:
    documents = []
    previous_length = previous_incoming = 0
    for index in range(rng.randint(1, 30)):
        length = rng.randint(500, 6000)
        transition_ms = 0
        longest = min(2000, previous_length - previous_incoming - 1, length - 1)
        if index and longest >= 250 and rng.random() < 0.6:
            transition_ms = rng.randint(250, longest)
        documents.append(
            scene(
                length_ms=length,
                transition="CROSSFADE" if transition_ms else "CUT",
                transition_ms=transition_ms,
            )
        )
        previous_length, previous_incoming = length, transition_ms
    return scenes_of(*documents)


def test_every_frame_of_any_timeline_is_made_exactly_once() -> None:
    rng = random.Random(20261212)
    for _ in range(500):
        scenes = random_scenes(rng)
        segments = plan_segments(scenes)
        total = sum(scene.length_ms - scene.transition_ms for scene in scenes)
        assert sum(segment.frames for segment in segments) == fg.frames(total)
        assert all(segment.frames > 0 for segment in segments)
        covered: dict[int, list[tuple[int, int]]] = {}
        for segment in segments:
            assert len(segment.spans) in (1, 2)
            assert all(span.count == segment.frames for span in segment.spans)
            for span in segment.spans:
                covered.setdefault(span.scene, []).append((span.first, span.first + span.count))
        # Each scene is read once, from its first frame to its last, in order and without a gap.
        for index, (first, end) in enumerate(render.scene_frames(scenes)):
            ranges = covered[index]
            assert ranges[0][0] == 0
            assert ranges[-1][1] == end - first
            assert all(a[1] == b[0] for a, b in itertools.pairwise(ranges))


# Placement --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("placement", "filters"),
    [
        (
            Placement("FIT", 320, 240, 1920, 1080),  # pillarboxed
            [f"scale=1440:1080:{TO_BT709}", "format=yuv420p", "setsar=1", "pad=1920:1080:240:0:color=black"],
        ),
        (
            Placement("FIT", 1920, 1080, 1080, 1920),  # letterboxed
            [f"scale=1080:606:{TO_BT709}", "format=yuv420p", "setsar=1", "pad=1080:1920:0:656:color=black"],
        ),
        (
            Placement("FIT", 3840, 2160, 1920, 1080),  # same shape: no bars
            [f"scale=1920:1080:{TO_BT709}", "format=yuv420p", "setsar=1"],
        ),
        (
            Placement("FIT", 321, 241, 1920, 1080),  # odd sizes give even pictures and offsets
            [f"scale=1438:1080:{TO_BT709}", "format=yuv420p", "setsar=1", "pad=1920:1080:240:0:color=black"],
        ),
        (
            Placement("FILL", 1920, 1080, 1080, 1920),  # landscape into vertical: the centre is kept
            [
                "scale=1920:1080:flags=bicubic",
                "setsar=1",
                "crop=608:1080:656:0",
                f"scale=1080:1920:{TO_BT709}",
                "format=yuv420p",
                "setsar=1",
            ],
        ),
        (
            Placement("FILL", 1080, 1920, 1920, 1080),  # vertical into landscape
            [
                "scale=1080:1920:flags=bicubic",
                "setsar=1",
                "crop=1080:608:0:656",
                f"scale=1920:1080:{TO_BT709}",
                "format=yuv420p",
                "setsar=1",
            ],
        ),
        (
            Placement("FILL", 3840, 2160, 1920, 1080),  # same shape: nothing to crop
            [
                "scale=3840:2160:flags=bicubic",
                "setsar=1",
                f"scale=1920:1080:{TO_BT709}",
                "format=yuv420p",
                "setsar=1",
            ],
        ),
        (
            Placement("FILL", 321, 241, 1080, 1080),  # odd sizes: an even, centred square
            [
                "scale=321:241:flags=bicubic",
                "setsar=1",
                "crop=240:240:40:0",
                f"scale=1080:1080:{TO_BT709}",
                "format=yuv420p",
                "setsar=1",
            ],
        ),
    ],
)
def test_pictures_are_fitted_or_filled_from_their_display_size(
    placement: Placement, filters: list[str]
) -> None:
    assert placement.filters() == filters


def test_a_rotated_clip_is_placed_by_its_display_size_and_turned_by_ffmpeg() -> None:
    """A phone clip stored as 320x240 with a quarter turn is displayed (and described) as 240x320."""
    step = render_step(
        render_document(
            profile="vertical_1080p",
            inputs=[clip("phone.mp4", display_width=240, display_height=320, duration_ms=2000)],
            scenes=[scene("phone.mp4", length_ms=1500)],
        )
    )
    plan = build_render(step, PATHS, LIMITS)
    (segment,) = plan.segments
    assert plan.files["segment_000.txt"].startswith(
        "[0:V:0]fps=30:start_time=0,tpad=stop_mode=clone:stop=-1,trim=start_frame=0:end_frame=45,"
        "setpts=PTS-STARTPTS,scale=240:320:flags=bicubic,setsar=1,crop=180:320:30:0,"
        f"scale=1080:1920:{TO_BT709},format=yuv420p,setsar=1[v0];\n"
    )
    argv = list(segment.argv)
    assert argv.index("-autorotate") < argv.index("-i")  # turned as players turn it


# Commands and graphs ----------------------------------------------------------------------------------------


def three_scenes() -> dict[str, object]:
    return render_document(
        inputs=[clip("a.mp4"), clip("b.mp4"), photo("p.png")],
        scenes=[
            scene("a.mp4", length_ms=1300, audio_volume_pct=80),
            crossfade("b.mp4", 500, start_ms=2000, length_ms=1500),
            scene("p.png", length_ms=2000, keep_audio=False, text=text("Kopi Buka Tutup", "BOTTOM", "L")),
        ],
    )


def option(argv: list[str], name: str, occurrence: int = 0) -> str:
    positions = [index for index, value in enumerate(argv) if value == name]
    return argv[positions[occurrence] + 1]


def test_each_segment_reads_only_what_it_needs_of_its_clips() -> None:
    plan = build_render(render_step(three_scenes()), PATHS, LIMITS)
    assert [segment.frames for segment in plan.segments] == [24, 15, 30, 60]
    first, fade, second, still = (list(segment.argv) for segment in plan.segments)
    # A clip is read from its seek point for the frames of the segment, plus a second.
    assert (option(first, "-ss"), option(first, "-t")) == ("0.000000", "1.800000")
    assert (option(fade, "-ss", 0), option(fade, "-t", 0)) == ("0.000000", "2.300000")
    assert (option(fade, "-ss", 1), option(fade, "-t", 1)) == ("2.000000", "1.500000")
    assert (option(second, "-ss"), option(second, "-t")) == ("2.000000", "2.500000")
    assert "-ss" not in still  # a photo is one picture
    assert "-t" not in still
    assert [argv.count("-i") for argv in (first, fade, second, still)] == [1, 2, 1, 1]
    assert option(fade, "-i", 0) == f"file:{PATHS.inputs / 'a.mp4'}"
    assert option(fade, "-i", 1) == f"file:{PATHS.inputs / 'b.mp4'}"


def test_a_late_segment_seeks_a_second_before_its_first_frame() -> None:
    """Frames 105 to 120 of a clip played from 1 s: the seek lands on frame 75 (3.5 s into the file)."""
    document = render_document(
        inputs=[clip("a.mp4"), clip("b.mp4")],
        scenes=[scene("a.mp4", start_ms=1000, length_ms=4000), crossfade("b.mp4", 500)],
    )
    plan = build_render(render_step(document), PATHS, LIMITS)
    fade = list(plan.segments[1].argv)
    assert (option(fade, "-ss", 0), option(fade, "-t", 0)) == ("3.500000", "2.500000")
    graph = plan.files["segment_001.txt"]
    assert "trim=start_frame=30:end_frame=45," in graph
    assert "atrim=start_sample=48000:end_sample=72000," in graph


def test_scenes_without_sound_get_silence_of_their_length() -> None:
    document = render_document(
        inputs=[clip("a.mp4"), clip("mute.mp4", has_audio=False), photo("p.png")],
        scenes=[
            scene("a.mp4", keep_audio=False),
            scene("mute.mp4"),
            scene("p.png"),
            scene("a.mp4", start_ms=3000, audio_volume_pct=40),
        ],
    )
    plan = build_render(render_step(document), PATHS, LIMITS)
    graphs = [plan.files[f"segment_{number:03d}.txt"] for number in range(len(plan.segments))]
    silence = "anullsrc=r=48000:cl=stereo,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    for graph in graphs[:3]:
        assert f"{silence},atrim=end_sample=96000[a0]" in graph  # 60 frames of 1600 samples
        assert "[0:a:0]" not in graph
    assert graphs[3].count("[0:a:0]aresample=48000:async=1:first_pts=0,") == 1
    assert "volume=0.40[a0]" in graphs[3]


def test_every_segment_is_encoded_alike_into_raw_streams_in_work() -> None:
    plan = build_render(render_step(three_scenes()), PATHS, LIMITS)
    for number, segment in enumerate(plan.segments):
        argv = list(segment.argv)
        assert argv[0] == commands.FFMPEG
        start = argv.index("-c:v")
        assert tuple(argv[start : start + len(render.X264)]) == render.X264
        assert option(argv, "-/filter_complex") == str(PATHS.scratch / f"segment_{number:03d}.txt")
        assert argv[-8:] == [
            "-map",
            "[a]",
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            "-n",
            f"file:{PATHS.work / f'segment_{number:03d}.pcm'}",
        ]
        assert f"file:{PATHS.work / f'segment_{number:03d}.h264'}" in argv
        assert (segment.video, segment.audio) == (
            PATHS.work / f"segment_{number:03d}.h264",
            PATHS.work / f"segment_{number:03d}.pcm",
        )
        assert option(argv, "-fs") == str(render.OUTPUT_LIMIT_BYTES)
        assert option(argv, "-progress") == "pipe:1"
        kind = "IMAGE" if number == 3 else "VIDEO"  # every picture decoded fits the limits of its kind
        assert option(argv, "-max_pixels") == str(commands.max_pixels(kind, LIMITS))
    assert "xfade=transition=fade:duration=0.500000:offset=0," in plan.files["segment_001.txt"]


def test_the_mux_numbers_frames_at_30_a_second_and_puts_the_index_first() -> None:
    plan = build_render(render_step(three_scenes()), PATHS, LIMITS)
    mux = list(plan.mux)
    video_input = mux.index(f"file:{PATHS.work / 'video.h264'}")
    assert mux[video_input - 9 : video_input] == [
        "-protocol_whitelist",
        "file",
        "-f",
        "h264",
        "-framerate",
        "30",
        "-r",
        "30",
        "-i",
    ]
    assert option(mux, "-map", 0) == "0:v:0"
    assert option(mux, "-map", 1) == "1:a:0"
    assert option(mux, "-c:v") == "copy"
    assert (option(mux, "-c:a"), option(mux, "-b:a"), option(mux, "-ac")) == ("aac", "192k", "2")
    assert option(mux, "-movflags") == "+faststart"
    assert (option(mux, "-map_metadata"), option(mux, "-map_chapters")) == ("-1", "-1")
    assert mux[-4:] == ["-f", "mp4", "-n", f"file:{PATHS.output}"]
    assert plan.frames == 129
    assert (plan.video, plan.audio) == (PATHS.work / "video.h264", PATHS.work / "audio.pcm")


def test_music_is_mixed_under_the_sound_and_faded() -> None:
    document = render_document(
        inputs=[clip(), photo(), song(duration_ms=60_000)],
        music=music(volume_pct=30, fade_in_ms=1000, fade_out_ms=2000),
    )
    plan = build_render(render_step(document), PATHS, LIMITS)
    mux = list(plan.mux)
    assert option(mux, "-/filter_complex") == str(PATHS.scratch / "music.txt")
    assert option(mux, "-map", 1) == "[a]"
    assert option(mux, "-i", 2) == f"file:{PATHS.inputs / 'song.mp3'}"
    assert option(mux, "-t") == "4.500000"  # the 105 frames of the timeline, plus a second
    assert plan.files["music.txt"] == (
        "[1:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[s];\n"
        "[2:a:0]aresample=48000:async=1:first_pts=0,"
        "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,atrim=end_sample=168000,"
        "afade=t=in:ss=0:ns=48000:curve=tri,afade=t=out:ss=72000:ns=96000:curve=tri,volume=0.30,apad,"
        "atrim=end_sample=168000[m];\n"
        "[s][m]amix=inputs=2:duration=first:normalize=0,"
        "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]\n"
    )


def test_short_music_stops_and_is_silent_after_it_ends() -> None:
    document = render_document(
        inputs=[clip(), photo(), song(duration_ms=2047)],
        music=music(fade_in_ms=0, fade_out_ms=500),
    )
    plan = build_render(render_step(document), PATHS, LIMITS)
    # 2.04 s are played (hundredths, as the storyboard counts), faded out over its last 0.5 s, then silence.
    assert "atrim=end_sample=97920,afade=t=out:ss=73920:ns=24000:curve=tri," in plan.files["music.txt"]
    assert "afade=t=in" not in plan.files["music.txt"]
    assert "apad,atrim=end_sample=168000[m]" in plan.files["music.txt"]


def test_overlay_text_is_drawn_from_its_own_file() -> None:
    content = "Halo: it's [test] %{pts} ; \\ end\n2nd, line = 100%"
    document = render_document(scenes=[scene(text=text(content, "TOP", "M")), crossfade("photo.png")])
    plan = build_render(render_step(document), PATHS, LIMITS)
    assert plan.files["text_0.txt"] == content
    assert "text_1.txt" not in plan.files
    drawn = [
        graph for name, graph in plan.files.items() if name.startswith("segment_") and "drawtext" in graph
    ]
    assert len(drawn) == 2  # the scene alone and its crossfade
    for graph in drawn:
        assert (
            f"drawtext=fontfile={PATHS.font}:textfile={PATHS.scratch / 'text_0.txt'}:expansion=none:"
            "fontsize=60:fontcolor=white:borderw=3:bordercolor=black:line_spacing=15:text_align=C:"
            "x=(w-text_w)/2:y=86"
        ) in graph
    for name, graph in plan.files.items():
        if not name.startswith("text_"):
            assert "Halo" not in graph
            assert "%{pts}" not in graph
    for segment in plan.segments:
        assert not any("Halo" in value or "pts}" in value for value in segment.argv)


@pytest.mark.parametrize(
    ("content", "size", "profile", "expected"),
    [
        ("Kopi Buka Tutup", "M", (1920, 1080), 60),
        ("Kopi Buka Tutup", "L", (1080, 1920), 80),
        ("Kopi Buka Tutup", "S", (1080, 1080), 44),
        ("x" * 120, "L", (1080, 1920), 13),  # the longest line fits the width
        ("short\n" + "x" * 60, "L", (1920, 1080), 46),
        ("x" * 120, "S", (1080, 1080), 13),
    ],
)
def test_text_is_sized_to_fit_the_frame(
    content: str, size: str, profile: tuple[int, int], expected: int
) -> None:
    text_model = RenderText.model_validate({"content": content, "position": "CENTER", "size": size})
    assert fg.font_size(text_model, *profile) == expected


def test_text_positions() -> None:
    for position, y in (("TOP", "y=86"), ("CENTER", "y=(h-text_h)/2"), ("BOTTOM", "y=h-text_h-86")):
        text_model = RenderText.model_validate({"content": "x", "position": position, "size": "M"})
        assert fg.drawtext(PATHS.font, PATHS.scratch / "t.txt", text_model, 1920, 1080).endswith(y)
    vertical = RenderText.model_validate({"content": "x", "position": "BOTTOM", "size": "M"})
    assert fg.drawtext(PATHS.font, PATHS.scratch / "t.txt", vertical, 1080, 1920).endswith("y=h-text_h-153")


@pytest.mark.parametrize(
    "path",
    [
        "/scratch/a b/text.txt",
        "/scratch/a:b.txt",
        "/scratch/a'b.txt",
        "/scratch/a,b.txt",
        "/scratch/../etc/passwd",
        "relative.txt",
    ],
)
def test_paths_with_characters_the_graph_reads_are_refused(path: str) -> None:
    with pytest.raises(ValueError, match="filtergraph path"):
        fg.graph_path(Path(path))


def test_a_render_in_a_scratch_directory_the_graph_cannot_name_is_refused() -> None:
    paths = RenderPaths(PATHS.inputs, PATHS.work, Path("/scratch/odd dir"), PATHS.output, PATHS.font)
    with pytest.raises(ValueError, match="filtergraph path"):
        build_render(render_step(render_document()), paths, LIMITS)
