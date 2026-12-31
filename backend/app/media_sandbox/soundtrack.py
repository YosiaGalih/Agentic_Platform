"""Music under a finished video (docs/phase-7/DESIGN.md section 5.7), in one FFmpeg process.

The video was drawn and checked before, so its pictures are copied as they are. The music plays from its start;
when it is shorter than the video it starts again (``-stream_loop``, a count computed from the two lengths the
dispatcher stored, never "for ever"). ``loudnorm`` brings it to an even loudness that fits what the platforms
play, it fades out at the end, and the sound is made exactly as long as the video, to the sample.

Everything in the argv is a fixed token, a number of the step or a path of this package. The media worker does
not take the file on trust: it is scanned, probed, decoded and measured in a job of its own."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.media_sandbox.commands import THREADS, ffmpeg_prefix, file_url, input_options, max_pixels
from app.media_sandbox.files import OutputInvalid, fresh_output, written_output
from app.media_sandbox.filtergraph import FLOAT_STEREO, SAMPLE_RATE
from app.media_sandbox.limits import Execute, ProcessLimits, failure_code, stderr_excerpt
from app.media_sandbox.protocol import RENDER_OUTPUT, JobLayout, SandboxLimits, SoundtrackStep, StepResult
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES

# What Facebook and TikTok bring sound to, with room under full scale for the encoder's overshoot.
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"
AUDIO_BIT_RATE = "192k"

Check = Callable[[], None]


@dataclass(frozen=True, slots=True)
class SoundtrackPaths:
    video: Path
    music: Path
    output: Path


def _samples(milliseconds: int) -> int:
    return milliseconds * SAMPLE_RATE // 1000


def sound_graph(step: SoundtrackStep) -> str:
    """The music, as long as the video. ``loudnorm`` works at 192 kHz, so its output is brought back."""
    total, fade = _samples(step.duration_ms), _samples(step.fade_out_ms)
    chain = [
        f"aresample={SAMPLE_RATE}:async=1:first_pts=0",
        f"aformat={FLOAT_STEREO}",
        f"atrim=end_sample={total}",
        LOUDNESS,
        f"aresample={SAMPLE_RATE}",
        "apad",
        f"atrim=end_sample={total}",
    ]
    if fade:
        chain.append(f"afade=t=out:ss={total - fade}:ns={fade}:curve=tri")
    return f"[1:a:0]{','.join(chain)}[a]"


def soundtrack_argv(step: SoundtrackStep, paths: SoundtrackPaths, limits: SandboxLimits) -> tuple[str, ...]:
    repeats = math.ceil(step.duration_ms / step.music_ms) - 1
    return (
        *ffmpeg_prefix(),
        "-filter_complex_threads",
        THREADS,
        *input_options("mov", max_pixels=max_pixels("VIDEO", limits)),
        "-i",
        file_url(paths.video),
        "-stream_loop",
        str(repeats),
        *input_options(step.music_demuxer, max_pixels=max_pixels("AUDIO", limits)),
        "-i",
        file_url(paths.music),
        "-filter_complex",
        sound_graph(step),
        "-map",
        "0:v:0",
        "-map",
        "[a]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BIT_RATE,
        "-ac",
        "2",
        "-ar",
        str(SAMPLE_RATE),
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-fs",
        str(OUTPUT_LIMIT_BYTES),
        "-f",
        "mp4",
        "-n",
        file_url(paths.output),
    )


def _failed(code: str, error: str) -> StepResult:
    return StepResult(op="soundtrack", ok=False, code=code, report={"error": error})


def run_soundtrack(
    step: SoundtrackStep, layout: JobLayout, limits: SandboxLimits, execute: Execute
) -> StepResult:
    """Make ``out/render.mp4``. The caller knows that both inputs are regular files."""
    try:
        output = fresh_output(layout, RENDER_OUTPUT)
        paths = SoundtrackPaths(layout.input(step.input), layout.input(step.music), output)
        run = execute(
            soundtrack_argv(step, paths, limits),
            ProcessLimits(
                timeout_s=step.timeout_s,
                cpu_seconds=2 * step.timeout_s + 60,
                file_size_bytes=OUTPUT_LIMIT_BYTES,
            ),
        )
        failure = failure_code(run, "SOUNDTRACK")
        if failure is not None:
            return _failed(failure, stderr_excerpt(run.stderr))
        written = written_output(output)
    except OutputInvalid as exc:
        return _failed("OUTPUT_INVALID", str(exc)[:200])
    return StepResult(op="soundtrack", ok=True, code="OK", outputs=(written,))
