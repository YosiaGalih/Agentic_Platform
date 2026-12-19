"""The filtergraphs of a render (docs/phase-2/DESIGN.md section 7), built from validated numbers, enums and
paths this package chose. No text of the storyboard, no name from the job file and no expression from anyone
else ever reaches a filtergraph.

The timeline runs on a grid of 30 frames a second and 1600 samples a frame (48 kHz). Its boundaries are
rounded to the grid (``frames``), never its lengths, so the frames of the scenes always add up to the frames
of the timeline. Each graph makes one segment of the timeline (``app.media_sandbox.render``):

- A picture source (``video_source``, ``image_source``) arrives in its display orientation: FFmpeg turns it by
  its display matrix or EXIF orientation, as players do, and the builder sizes it from the display size the
  dispatcher stored. It is converted to bt709, then fitted (``FIT``: scaled to fit, padded in black, centred)
  or filled (``FILL``: cropped to the frame's shape, centred, then scaled). Cropping first keeps the picture
  in between no larger than the source, whatever its shape.
- Overlay text is read from a file by ``drawtext`` with ``expansion=none``: its characters are drawn as they
  are, ``:``, ``'``, ``\\``, ``%{`` or anything else.
- The sound of a scene is its clip's first audio track, or silence (``anullsrc``) for an image, a clip without
  sound or a scene that does not keep it: every segment has exactly its share of stereo samples.
- A crossfade blends two sources: ``xfade`` for the pictures; for the sound, a linear fade out and a linear
  fade in, mixed (``afade`` + ``amix``), which reads both sources at the same pace. ``acrossfade`` reads the
  whole first source before it starts, and FFmpeg holds that source's pictures in memory meanwhile: about 2 GB
  for nine seconds of 4K, measured in the sandbox.
- Every segment ends with the same picture format and colour tags, so that their H.264 streams share their
  parameters and can be appended into one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

from app.media_sandbox.protocol import RenderText

FPS = 30
SAMPLE_RATE = 48_000
SAMPLES_PER_FRAME = SAMPLE_RATE // FPS
# A seek lands this many frames before the first frame a segment needs, and the frames in between are dropped
# on the grid: a source frame is then placed exactly where it would be had the scene been read from its
# start. A seek to the first needed frame would drop the source frame shown there when it starts a little
# earlier (a 25 fps clip, say).
SEEK_MARGIN_FRAMES = FPS
FLOAT_STEREO = "sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
PCM_STEREO = "sample_fmts=s16:sample_rates=48000:channel_layouts=stereo"
BT709_TAGS = "color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
# Font sizes in pixels for a frame whose short side is 1080 (every profile's).
FONT_SIZES = {"S": 44, "M": 60, "L": 80}
MIN_FONT_SIZE = 12
# The longest line is fitted within this share of the frame's width, counting each character as this many em:
# a little above the average width of Noto Sans Bold's mixed-case letters (wide capitals can reach further).
TEXT_WIDTH_SHARE = Fraction(9, 10)
CHARACTER_EM = Fraction(62, 100)
TEXT_MARGIN_SHARE = Fraction(8, 100)  # of the frame's height, above TOP text and below BOTTOM text
_SAFE_PATH = re.compile(r"/[A-Za-z0-9_./-]{1,255}")

Fit = Literal["FIT", "FILL"]


def frames(milliseconds: int) -> int:
    """The frame of the grid at ``milliseconds``, rounded half up."""
    if milliseconds < 0:
        raise ValueError("a time on the timeline is never negative")
    return (milliseconds * FPS + 500) // 1000


def seconds(microseconds: int) -> str:
    """Microseconds as seconds with six decimals: the form every time of an argv or a graph takes."""
    if microseconds < 0:
        raise ValueError("a time on the timeline is never negative")
    return f"{microseconds // 1_000_000}.{microseconds % 1_000_000:06d}"


def frame_seconds(count: int) -> str:
    """``count`` frames as seconds, rounded down to the microsecond."""
    return seconds(count * 1_000_000 // FPS)


def volume(percent: int) -> str:
    if not 0 <= percent <= 100:
        raise ValueError("a volume is a percentage")
    return f"{percent // 100}.{percent % 100:02d}"


def graph_path(path: Path) -> str:
    """A path written into a filtergraph: absolute, made only of characters the graph syntax gives no
    meaning to. Every such path is one this package built; anything else is refused, never escaped."""
    text = str(path)
    if not _SAFE_PATH.fullmatch(text) or ".." in path.parts:
        raise ValueError("a filtergraph path holds only letters, digits and _ . / -")
    return text


def _even_down(value: Fraction) -> int:
    return max(2, int(value) // 2 * 2)


def _even_up(value: Fraction) -> int:
    whole = -(-value.numerator // value.denominator)
    return max(2, whole + whole % 2)


def _centred(outer: int, inner: int) -> int:
    return (outer - inner) // 4 * 2  # even, so that 4:2:0 chroma stays aligned


@dataclass(frozen=True, slots=True)
class Placement:
    """How a picture of ``source_width`` x ``source_height`` (display size) fills the frame."""

    fit: Fit
    source_width: int
    source_height: int
    frame_width: int
    frame_height: int

    def filters(self) -> list[str]:
        width, height = self.frame_width, self.frame_height
        to_bt709 = "flags=bicubic:out_color_matrix=bt709:out_range=tv"
        if self.fit == "FIT":
            scale = min(Fraction(width, self.source_width), Fraction(height, self.source_height))
            fitted_width = min(width, _even_down(self.source_width * scale))
            fitted_height = min(height, _even_down(self.source_height * scale))
            chain = [f"scale={fitted_width}:{fitted_height}:{to_bt709}", "format=yuv420p", "setsar=1"]
            if (fitted_width, fitted_height) != (width, height):
                x, y = _centred(width, fitted_width), _centred(height, fitted_height)
                chain.append(f"pad={width}:{height}:{x}:{y}:color=black")
            return chain
        # FILL: first the display size (square pixels; nothing to do for most sources), then the largest
        # centred region of the frame's shape, then the frame's size.
        if self.source_width * height > self.source_height * width:  # wider than the frame
            crop_height = self.source_height // 2 * 2
            crop_width = min(self.source_width, _even_up(Fraction(crop_height * width, height)))
        else:
            crop_width = self.source_width // 2 * 2
            crop_height = min(self.source_height, _even_up(Fraction(crop_width * height, width)))
        chain = [f"scale={self.source_width}:{self.source_height}:flags=bicubic", "setsar=1"]
        if (crop_width, crop_height) != (self.source_width, self.source_height):
            x, y = _centred(self.source_width, crop_width), _centred(self.source_height, crop_height)
            chain.append(f"crop={crop_width}:{crop_height}:{x}:{y}")
        return [*chain, f"scale={width}:{height}:{to_bt709}", "format=yuv420p", "setsar=1"]


def font_size(text: RenderText, frame_width: int, frame_height: int) -> int:
    """The size's pixels, made smaller when the longest line would not fit the frame's width."""
    base = FONT_SIZES[text.size] * min(frame_width, frame_height) // 1080
    longest = max(len(line) for line in text.content.split("\n"))
    fitting = int(frame_width * TEXT_WIDTH_SHARE / (CHARACTER_EM * longest))
    return max(MIN_FONT_SIZE, min(base, fitting))


def drawtext(font: Path, text_file: Path, text: RenderText, frame_width: int, frame_height: int) -> str:
    """The overlay of one scene. Its characters are in ``text_file``: the graph only names the file."""
    size = font_size(text, frame_width, frame_height)
    margin = int(frame_height * TEXT_MARGIN_SHARE)
    top = {"TOP": str(margin), "CENTER": "(h-text_h)/2", "BOTTOM": f"h-text_h-{margin}"}[text.position]
    return ":".join(
        (
            f"drawtext=fontfile={graph_path(font)}",
            f"textfile={graph_path(text_file)}",
            "expansion=none",
            f"fontsize={size}",
            "fontcolor=white",
            f"borderw={max(2, size // 16)}",
            "bordercolor=black",
            f"line_spacing={size // 4}",
            "text_align=C",
            "x=(w-text_w)/2",
            f"y={top}",
        )
    )


def video_source(index: int, first: int, count: int, picture: list[str]) -> str:
    """Frames ``first`` to ``first + count`` of input ``index`` (counted on the grid from its seek point),
    placed and labelled ``[v<index>]``. A source that ends early repeats its last frame: the count holds."""
    chain = [
        f"fps={FPS}:start_time=0",
        "tpad=stop_mode=clone:stop=-1",
        f"trim=start_frame={first}:end_frame={first + count}",
        "setpts=PTS-STARTPTS",
        *picture,
    ]
    return f"[{index}:V:0]{','.join(chain)}[v{index}]"


def image_source(index: int, count: int, picture: list[str]) -> str:
    """The first picture of input ``index``, placed once and shown for ``count`` frames."""
    chain = [
        "trim=end_frame=1",
        "setpts=PTS-STARTPTS",
        *picture,
        f"fps={FPS}:start_time=0",
        "tpad=stop_mode=clone:stop=-1",
        f"trim=end_frame={count}",
        "setpts=PTS-STARTPTS",
    ]
    return f"[{index}:V:0]{','.join(chain)}[v{index}]"


def audio_source(index: int, first: int, count: int, volume_percent: int) -> str:
    """The first audio track of input ``index`` for the same frames as its pictures, labelled ``[a<index>]``.
    A track that starts late is preceded by silence, one that ends early is followed by it."""
    chain = [
        f"aresample={SAMPLE_RATE}:async=1:first_pts=0",
        f"aformat={FLOAT_STEREO}",
        "apad",
        f"atrim=start_sample={first * SAMPLES_PER_FRAME}:end_sample={(first + count) * SAMPLES_PER_FRAME}",
        "asetpts=PTS-STARTPTS",
        f"volume={volume(volume_percent)}",
    ]
    return f"[{index}:a:0]{','.join(chain)}[a{index}]"


def silence(index: int, count: int) -> str:
    chain = [
        f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
        f"aformat={FLOAT_STEREO}",
        f"atrim=end_sample={count * SAMPLES_PER_FRAME}",
    ]
    return f"{','.join(chain)}[a{index}]"


def single(index: int) -> list[str]:
    """A segment of one source: its pictures and sound as they are, in the output formats."""
    return [
        f"[v{index}]format=yuv420p,setparams={BT709_TAGS}[v]",
        f"[a{index}]aformat={PCM_STEREO}[a]",
    ]


def crossfade(count: int) -> list[str]:
    """Sources 0 and 1 blended over their ``count`` frames: 0 fades out while 1 fades in."""
    samples = count * SAMPLES_PER_FRAME
    return [
        f"[v0][v1]xfade=transition=fade:duration={frame_seconds(count)}:offset=0,"
        f"format=yuv420p,setparams={BT709_TAGS}[v]",
        f"[a0]afade=t=out:ss=0:ns={samples}:curve=tri[f0]",
        f"[a1]afade=t=in:ss=0:ns={samples}:curve=tri[f1]",
        f"[f0][f1]amix=inputs=2:duration=longest:normalize=0,aformat={PCM_STEREO}[a]",
    ]


def music_mix(
    total_frames: int, played_ms: int, fade_in_ms: int, fade_out_ms: int, volume_percent: int
) -> list[str]:
    """The timeline's sound (input 1) with the music (input 2) under it: the music plays from its start for
    ``played_ms``, fades in and out within that, and is silent after it."""
    total = total_frames * SAMPLES_PER_FRAME
    played = min(played_ms * SAMPLE_RATE // 1000, total)
    fade_in = min(fade_in_ms * SAMPLE_RATE // 1000, played)
    fade_out = min(fade_out_ms * SAMPLE_RATE // 1000, played)
    chain = [
        f"aresample={SAMPLE_RATE}:async=1:first_pts=0",
        f"aformat={FLOAT_STEREO}",
        f"atrim=end_sample={played}",
    ]
    if fade_in:
        chain.append(f"afade=t=in:ss=0:ns={fade_in}:curve=tri")
    if fade_out:
        chain.append(f"afade=t=out:ss={played - fade_out}:ns={fade_out}:curve=tri")
    chain += [f"volume={volume(volume_percent)}", "apad", f"atrim=end_sample={total}"]
    return [
        f"[1:a:0]aformat={FLOAT_STEREO}[s]",
        f"[2:a:0]{','.join(chain)}[m]",
        f"[s][m]amix=inputs=2:duration=first:normalize=0,aformat={FLOAT_STEREO}[a]",
    ]


def script(chains: list[str]) -> str:
    """A filtergraph file: one chain a line."""
    return ";\n".join(chains) + "\n"
