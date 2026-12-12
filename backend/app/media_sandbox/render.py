"""Rendering a timeline (docs/phase-2/DESIGN.md sections 6.3 and 7): one FFmpeg process per segment, then one
that puts the segments together.

FFmpeg runs a thread for each demuxer, decoder, filtergraph, encoder and muxer. Measured in the sandbox, a
process reading ten inputs could no longer start its threads within the 64 processes the sandbox allows, and
its memory grew with every input. So no process here reads more than two scene inputs:

1. ``plan_segments`` cuts the timeline into segments: a scene alone, or the crossfade of two scenes. Each one
   is rendered by its own process (inputs seeked to the segment, ``app.media_sandbox.filtergraph``) into raw
   H.264 and raw PCM in ``work/``, and the frames and samples it made are checked against the plan.
2. The H.264 segments are appended into one stream: every segment has the same encoding parameters (profile,
   level, bt709 colour, no B-frames), so the result is one valid stream whose timestamps follow from its frame
   count. The PCM segments are appended likewise. The sandbox appends its own files: no ``concat`` demuxer and
   no list of files is involved.
3. One last process copies that video into ``out/render.mp4``, encodes the sound in AAC (with the music mixed
   under it, if any) and puts the index first (``+faststart``).

Filtergraphs and overlay texts are written to a directory private to the sandbox (its tmpfs), never to the
spool, which the dispatcher can write. Intermediate files go to ``work/`` and are removed when the render
ends, whatever the outcome. Every process gets what is left of the step's time limit.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from app.media_sandbox import filtergraph as fg
from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options, max_pixels
from app.media_sandbox.decode import parse_progress
from app.media_sandbox.files import OutputInvalid, fresh_output, is_directory, is_regular, written_output
from app.media_sandbox.limits import GIB, MIB, Execute, ProcessLimits, failure_code, stderr_excerpt
from app.media_sandbox.protocol import (
    PROFILE_SIZES,
    RENDER_OUTPUT,
    WORK_DIR,
    JobLayout,
    RenderInput,
    RenderScene,
    RenderStep,
    SandboxLimits,
    StepResult,
    music_played_ms,
    timeline_ms,
)

FONT = Path(__file__).resolve().parent / "fonts" / "NotoSans-Bold.ttf"
# Every output of a render stops at this size (``-fs``). The video bit rate is capped (VBV): 180 s at
# 20 Mbit/s and its buffer is about 460 MB, so a render never gets near it.
OUTPUT_LIMIT_BYTES = 1 * GIB
VIDEO_MAX_RATE = "20M"
VIDEO_BUFFER = "40M"
AUDIO_BIT_RATE = "192k"
PCM_BYTES_PER_FRAME = fg.SAMPLES_PER_FRAME * 2 * 2  # stereo, 16 bits
PROGRESS_PERIOD_SECONDS = 60
COPY_CHUNK_BYTES = 1 * MIB
# The encoding of every segment: what has to match for their streams to append into one.
X264 = (
    "-c:v",
    "libx264",
    "-preset",
    "fast",
    "-crf",
    "20",
    "-profile:v",
    "high",
    "-level:v",
    "4.1",
    "-pix_fmt",
    "yuv420p",
    "-bf",
    "0",
    "-g",
    "60",
    "-maxrate",
    VIDEO_MAX_RATE,
    "-bufsize",
    VIDEO_BUFFER,
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
    "-colorspace",
    "bt709",
    "-color_range",
    "tv",
    "-threads",
    THREADS,
)

Check = Callable[[], None]
Clock = Callable[[], float]


@dataclass(frozen=True, slots=True)
class Span:
    """``count`` frames of scene ``scene`` from its frame ``first`` (counted from the scene's start)."""

    scene: int
    first: int
    count: int


@dataclass(frozen=True, slots=True)
class Segment:
    """Consecutive frames of the output: one scene (one span) or the crossfade of two (outgoing, incoming)."""

    frames: int
    spans: tuple[Span, ...]


def scene_frames(scenes: tuple[RenderScene, ...]) -> list[tuple[int, int]]:
    """Each scene's first frame and end frame (exclusive) on the output's grid."""
    bounds = []
    position = 0
    for index, scene in enumerate(scenes):
        start = position - (scene.transition_ms if index else 0)
        position = start + scene.length_ms
        bounds.append((fg.frames(start), fg.frames(position)))
    return bounds


def plan_segments(scenes: tuple[RenderScene, ...]) -> tuple[Segment, ...]:
    """The segments of the timeline in order; together they hold every frame of it exactly once. A crossfade
    is the frames two scenes share; a scene alone is what is left of it between its crossfades."""
    bounds = scene_frames(scenes)
    segments: list[Segment] = []
    for index, (first, end) in enumerate(bounds):
        alone_from = first
        if index:
            previous_first, previous_end = bounds[index - 1]
            if previous_end > first:  # a crossfade (a cut ends the previous scene where this one starts)
                shared = previous_end - first
                segments.append(
                    Segment(shared, (Span(index - 1, first - previous_first, shared), Span(index, 0, shared)))
                )
                alone_from = previous_end
        alone_to = bounds[index + 1][0] if index + 1 < len(bounds) else end
        if alone_to > alone_from:
            segments.append(
                Segment(alone_to - alone_from, (Span(index, alone_from - first, alone_to - alone_from),))
            )
    return tuple(segments)


@dataclass(frozen=True, slots=True)
class RenderPaths:
    inputs: Path  # in/
    work: Path  # work/, on the spool: intermediate media
    scratch: Path  # private to the sandbox: filtergraphs and overlay texts
    output: Path  # out/render.mp4
    font: Path = FONT


@dataclass(frozen=True, slots=True)
class SegmentCommand:
    argv: tuple[str, ...]
    frames: int
    video: Path
    audio: Path


@dataclass(frozen=True, slots=True)
class RenderPlan:
    files: Mapping[str, str]  # name in the scratch directory: content (filtergraphs, overlay texts)
    segments: tuple[SegmentCommand, ...]
    video: Path  # the appended segments
    audio: Path
    mux: tuple[str, ...]
    frames: int


def text_file_name(scene: int) -> str:
    return f"text_{scene}.txt"


def _picture(
    scene_index: int, scene: RenderScene, source: RenderInput, step: RenderStep, paths: RenderPaths
) -> list[str]:
    width, height = PROFILE_SIZES[step.profile]
    if source.display_width is None or source.display_height is None:  # RenderInput requires both
        raise ValueError(f"{source.name} has no display size")
    chain = fg.Placement(scene.fit, source.display_width, source.display_height, width, height).filters()
    if scene.text is not None:
        text_file = paths.scratch / text_file_name(scene_index)
        chain.append(fg.drawtext(paths.font, text_file, scene.text, width, height))
    return chain


def _segment(
    number: int, segment: Segment, step: RenderStep, paths: RenderPaths, limits: SandboxLimits
) -> tuple[SegmentCommand, str, str]:
    """The command of one segment, its filtergraph file name and the filtergraph."""
    inputs = {item.name: item for item in step.inputs}
    argv = [
        *ffmpeg_prefix(),
        "-filter_complex_threads",
        THREADS,
        "-progress",
        "pipe:1",
        "-stats_period",
        str(PROGRESS_PERIOD_SECONDS),
    ]
    chains: list[str] = []
    for index, span in enumerate(segment.spans):
        scene = step.scenes[span.scene]
        source = inputs[scene.input]
        argv += [
            "-threads",
            THREADS,
            *input_options(source.demuxer, max_pixels=max_pixels(source.kind, limits)),
        ]
        argv.append("-autorotate")  # turn pictures as players do (display matrix, EXIF orientation)
        picture = _picture(span.scene, scene, source, step, paths)
        if source.kind == "IMAGE":
            chains.append(fg.image_source(index, span.count, picture))
        else:
            anchor = max(0, span.first - fg.SEEK_MARGIN_FRAMES)
            start_us = scene.start_ms * 1000 + anchor * 1_000_000 // fg.FPS
            # Read a second past the segment: the grid needs nothing more, and a source is not read further.
            needed = span.first - anchor + span.count
            argv += ["-ss", fg.seconds(start_us), "-t", fg.frame_seconds(needed + fg.FPS)]
            chains.append(fg.video_source(index, span.first - anchor, span.count, picture))
            if scene.keep_audio and source.has_audio:
                chains.append(fg.audio_source(index, span.first - anchor, span.count, scene.audio_volume_pct))
                argv += ["-i", file_url(paths.inputs / source.name)]
                continue
        chains.append(fg.silence(index, span.count))
        argv += ["-i", file_url(paths.inputs / source.name)]
    chains += fg.crossfade(segment.frames) if len(segment.spans) == 2 else fg.single(0)
    graph_name = f"segment_{number:03d}.txt"
    video = paths.work / f"segment_{number:03d}.h264"
    audio = paths.work / f"segment_{number:03d}.pcm"
    argv += [
        "-/filter_complex",
        fg.graph_path(paths.scratch / graph_name),
        "-map",
        "[v]",
        *X264,
        "-fs",
        str(OUTPUT_LIMIT_BYTES),
        "-f",
        "h264",
        "-n",
        file_url(video),
        "-map",
        "[a]",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-n",
        file_url(audio),
    ]
    return SegmentCommand(tuple(argv), segment.frames, video, audio), graph_name, fg.script(chains)


def build_render(step: RenderStep, paths: RenderPaths, limits: SandboxLimits) -> RenderPlan:
    """Every command and file of a render, from the step alone (no file is read or written here)."""
    files: dict[str, str] = {}
    for index, scene in enumerate(step.scenes):
        if scene.text is not None:
            files[text_file_name(index)] = scene.text.content
    commands = []
    for number, segment in enumerate(plan_segments(step.scenes)):
        command, graph_name, graph = _segment(number, segment, step, paths, limits)
        files[graph_name] = graph
        commands.append(command)
    total_frames = sum(command.frames for command in commands)
    video, audio = paths.work / "video.h264", paths.work / "audio.pcm"
    mux = [
        *ffmpeg_prefix(),
        "-filter_complex_threads",
        THREADS,
        # The appended segments: raw streams this render wrote, read with their formats pinned. A raw H.264
        # stream has no timestamps: -r makes FFmpeg number its frames at exactly 30 a second (it otherwise
        # estimates them in microseconds, and the rounding drifts by a tick of the MP4 track after 3 s).
        "-protocol_whitelist",
        "file",
        "-f",
        "h264",
        "-framerate",
        str(fg.FPS),
        "-r",
        str(fg.FPS),
        "-i",
        file_url(video),
        "-protocol_whitelist",
        "file",
        "-f",
        "s16le",
        "-ar",
        str(fg.SAMPLE_RATE),
        "-ch_layout",
        "stereo",
        "-i",
        file_url(audio),
    ]
    if step.music is None:
        mux += ["-map", "0:v:0", "-map", "1:a:0"]
    else:
        music = next(item for item in step.inputs if item.name == step.music.input)
        if music.duration_ms is None:  # RenderInput requires it for audio
            raise ValueError("the music has no duration")
        played = music_played_ms(music.duration_ms, timeline_ms(step.scenes))
        files["music.txt"] = fg.script(
            fg.music_mix(
                total_frames, played, step.music.fade_in_ms, step.music.fade_out_ms, step.music.volume_pct
            )
        )
        mux += [
            "-threads",
            THREADS,
            *input_options(music.demuxer, max_pixels=max_pixels(music.kind, limits)),
            "-t",
            fg.frame_seconds(total_frames + fg.FPS),
            "-i",
            file_url(paths.inputs / music.name),
            "-/filter_complex",
            fg.graph_path(paths.scratch / "music.txt"),
            "-map",
            "0:v:0",
            "-map",
            "[a]",
        ]
    mux += [
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BIT_RATE,
        "-ar",
        str(fg.SAMPLE_RATE),
        "-ac",
        "2",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-video_track_timescale",
        "15360",
        "-movflags",
        "+faststart",
        "-fs",
        str(OUTPUT_LIMIT_BYTES),
        "-f",
        "mp4",
        "-n",
        file_url(paths.output),
    ]
    return RenderPlan(files, tuple(commands), video, audio, tuple(mux), total_frames)


# ---------------------------------------------------------------------- running a plan
class _RenderFailed(Exception):
    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


def _result(code: str, report: Mapping[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": "render", "ok": code == "OK", "code": code, "report": dict(report or {}), **extra}
    )


def _private_file(path: Path, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def _new_file(path: Path) -> BinaryIO:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    return os.fdopen(os.open(path, flags, 0o660), "wb")


def _append(piece: Path, joined: BinaryIO, expected_size: int | None) -> None:
    """Append a segment's file to the joined stream, then remove it. Only a regular file of its own, which
    this render wrote, is read; a PCM segment must have exactly its samples. ``work/`` is on the spool:
    O_NONBLOCK keeps a FIFO put in a segment's place from hanging the sandbox (it is refused below)."""
    try:
        descriptor = os.open(piece, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise _RenderFailed("RENDER_FAILED", error=f"{piece.name} cannot be opened") from exc
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            raise _RenderFailed("RENDER_FAILED", error=f"{piece.name} is not a file of its own")
        if expected_size is not None and info.st_size != expected_size:
            raise _RenderFailed(
                "RENDER_FAILED", error=f"{piece.name} has {info.st_size} bytes, not {expected_size}"
            )
        if joined.tell() + info.st_size > OUTPUT_LIMIT_BYTES:
            raise _RenderFailed("RENDER_OUTPUT_TOO_LARGE")
        shutil.copyfileobj(source, joined, COPY_CHUNK_BYTES)
    piece.unlink()


def _process_limits(deadline: float, clock: Clock) -> ProcessLimits:
    remaining = deadline - clock()
    if remaining < 1:
        raise _RenderFailed("RENDER_TIMEOUT")
    return ProcessLimits(
        timeout_s=remaining,
        cpu_seconds=int(2 * remaining) + 60,
        file_size_bytes=OUTPUT_LIMIT_BYTES + 64 * MIB,  # -fs stops every output first
    )


def _run(
    argv: tuple[str, ...], deadline: float, clock: Clock, execute: Execute, **details: Any
) -> int | None:
    """Run one command of the plan; the frames it reports (``-progress``), if it reports any."""
    run = execute(argv, _process_limits(deadline, clock))
    failure = failure_code(run, "RENDER")
    if failure is not None:
        raise _RenderFailed(failure, error=stderr_excerpt(run.stderr), **details)
    progress = parse_progress(run.stdout)
    return None if progress is None else progress.frames


def run_render(
    step: RenderStep,
    layout: JobLayout,
    limits: SandboxLimits,
    execute: Execute,
    check: Check,
    *,
    scratch_root: Path,
    font: Path = FONT,
    clock: Clock = time.monotonic,
) -> StepResult:
    """Render ``step`` into ``out/render.mp4``. ``check`` runs between processes and raises once nobody waits
    for the job (``JobAbandoned`` propagates; the work files are removed all the same)."""
    deadline = clock() + step.timeout_s
    missing = [item.name for item in step.inputs if not is_regular(layout.input(item.name))]
    if missing or not is_directory(layout.input_dir):
        return _result("INPUT_MISSING", {"inputs": missing[:4]})
    try:
        output = fresh_output(layout, RENDER_OUTPUT)
    except OutputInvalid as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    work = layout.directory / WORK_DIR
    try:
        work.mkdir(mode=0o770)  # the dispatcher (same group) must be able to remove it
    except OSError:
        return _result("OUTPUT_INVALID", {"error": "work/ cannot be created"})
    scratch: Path | None = None
    try:
        scratch = Path(tempfile.mkdtemp(prefix="render-", dir=scratch_root))
        plan = build_render(step, RenderPaths(layout.input_dir, work, scratch, output, font), limits)
        for name, content in plan.files.items():
            _private_file(scratch / name, content)
        with _new_file(plan.video) as video, _new_file(plan.audio) as audio:
            for number, segment in enumerate(plan.segments):
                check()
                made = _run(segment.argv, deadline, clock, execute, segment=number)
                if made != segment.frames:
                    made_text = "no final progress report" if made is None else f"{made} frames"
                    raise _RenderFailed(
                        "RENDER_FAILED", segment=number, error=f"{made_text}, not {segment.frames}"
                    )
                _append(segment.video, video, None)
                _append(segment.audio, audio, segment.frames * PCM_BYTES_PER_FRAME)
        check()
        _run(plan.mux, deadline, clock, execute, segment="mux")
        written = written_output(output)
        if written.size >= OUTPUT_LIMIT_BYTES:
            raise _RenderFailed("RENDER_OUTPUT_TOO_LARGE")
        report = {"frames": plan.frames, "segments": len(plan.segments)}
        return _result("OK", report, outputs=(written.model_dump(),))
    except _RenderFailed as exc:
        return _result(exc.code, exc.details)
    except OutputInvalid as exc:
        return _result("OUTPUT_INVALID", {"error": str(exc)[:200]})
    except OSError as exc:  # a file of the render could not be written or read (a full spool, for one)
        return _result("RENDER_FAILED", {"error": errno.errorcode.get(exc.errno or 0, type(exc).__name__)})
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
