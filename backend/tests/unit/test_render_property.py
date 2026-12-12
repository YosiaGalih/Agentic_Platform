"""Property test of the render builder (docs/phase-2/DESIGN.md section 7).

For random timelines, numbers and overlay texts (with ``:``, ``'``, ``\\``, ``;``, ``[``, ``]``, ``%{``,
a newline, shell and graph syntax, other scripts, emoji), no text of the storyboard ever reaches an argv or
a filtergraph. The text is only in its own file, which ``drawtext`` reads with ``expansion=none``. Texts with
hidden or direction-changing characters are refused before anything is built."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import filtergraph as fg
from app.media_sandbox.protocol import RenderStep, SandboxLimits, timeline_ms
from app.media_sandbox.render import RenderPaths, build_render
from pydantic import ValidationError

from tests.support.render_steps import clip, crossfade, music, photo, scene, song, text

SEED = 20261212
CASES = 1000
PATHS = RenderPaths(
    inputs=Path("/spool/jobs/0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c004/in"),
    work=Path("/spool/jobs/0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c004/work"),
    scratch=Path("/scratch/render-k2j4x9"),
    output=Path("/spool/jobs/0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c004/out/render.mp4"),
    font=Path("/app/app/media_sandbox/fonts/NotoSans-Bold.ttf"),
)
# Everything an argv or a graph of a render is made of. None of the characters that give text a meaning
# elsewhere (quotes, backslash, percent and braces, shell syntax) is among them, nor anything beyond ASCII.
SAFE_ARGV = re.compile(r"[A-Za-z0-9_.:/+\-\[\]]+")
SAFE_GRAPH = re.compile(r"[A-Za-z0-9_.:/=,;\-\[\]()\n]+")
DRAWTEXT_OPTIONS = {
    "fontfile",
    "textfile",
    "expansion",
    "fontsize",
    "fontcolor",
    "borderw",
    "bordercolor",
    "line_spacing",
    "text_align",
    "x",
    "y",
}
META = ":'\\;[],=%{}\"$`|&<>*?!#~()^@"
OTHER_SCRIPTS = (
    "éüñçßøåœ咖啡кофе"
    + "".join(chr(code) for code in (0x0642, 0x0647, 0x0648, 0x0629))  # right-to-left letters
    + "".join(chr(code) for code in (0x1F375, 0x1F469, 0x200D, 0x1F4BB))  # emoji, one joined
)
LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 "
HIDDEN = [
    chr(code) for code in (0x202E, 0x202D, 0x2066, 0x2067, 0x2068, 0x2069, 0x200B, 0x200E, 0x2028, 0x00AD)
]


def random_text(rng: random.Random) -> str:
    alphabet = LETTERS * 2 + META * 3 + OTHER_SCRIPTS
    pieces = [
        "%{",
        "%{pts}",
        "%{localtime}",
        "\\:",
        "\\'",
        "';",
        "[out]",
        ",",
        "textfile=/etc/passwd",
        "$(id)",
    ]
    content = ""
    while len(content) < rng.randint(1, 110):
        content += rng.choice(pieces) if rng.random() < 0.15 else rng.choice(alphabet)
    content = content[:119]
    if rng.random() < 0.3:
        cut = rng.randint(0, len(content))
        content = content[:cut] + "\n" + content[cut:]
    return content if content.strip() else content + "x"


def random_document(rng: random.Random) -> tuple[dict[str, Any], dict[int, str]]:
    inputs: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    texts: dict[int, str] = {}
    previous_length = previous_incoming = 0
    for index in range(rng.randint(1, 8)):
        length = rng.randint(500, 8000)
        longest = min(2000, previous_length - previous_incoming - 1, length - 1)
        transition_ms = rng.randint(250, longest) if index and longest >= 250 and rng.random() < 0.6 else 0
        name = f"in{index:02d}.{rng.choice(['mp4', 'png'])}"
        width, height = rng.randint(2, 8192), rng.randint(2, 8192)
        if name.endswith(".mp4"):
            duration = rng.randint(length, 900_000)
            inputs.append(
                clip(
                    name,
                    display_width=width,
                    display_height=height,
                    duration_ms=duration,
                    has_audio=rng.random() < 0.7,
                )
            )
            start = rng.randint(0, duration - length)
        else:
            inputs.append(photo(name, display_width=width, display_height=height))
            start = 0
        options: dict[str, Any] = {
            "start_ms": start,
            "length_ms": length,
            "fit": rng.choice(["FIT", "FILL"]),
            "keep_audio": rng.random() < 0.7,
            "audio_volume_pct": rng.randint(0, 100),
        }
        if rng.random() < 0.7:
            texts[index] = random_text(rng)
            options["text"] = text(texts[index], rng.choice(["TOP", "CENTER", "BOTTOM"]), rng.choice("SML"))
        scenes.append(crossfade(name, transition_ms, **options) if transition_ms else scene(name, **options))
        previous_length, previous_incoming = length, transition_ms
    document: dict[str, Any] = {
        "op": "render",
        "profile": rng.choice(["landscape_1080p", "vertical_1080p", "square_1080"]),
        "inputs": inputs,
        "scenes": scenes,
        "timeout_s": rng.randint(60, 7200),
    }
    if rng.random() < 0.5:
        total = sum(s["length_ms"] - s["transition_ms"] for s in scenes)
        duration = rng.randint(1, 900_000)
        played = min(duration // 10 * 10, total)
        fade_in = rng.randint(0, min(5000, played // 2))
        fade_out = rng.randint(0, min(5000, played - fade_in))
        inputs.append(song("music.mp3", duration_ms=duration))
        document["music"] = music(
            "music.mp3", volume_pct=rng.randint(0, 100), fade_in_ms=fade_in, fade_out_ms=fade_out
        )
    return document, texts


def drawtext_filters(graph: str) -> list[dict[str, str]]:
    found = []
    for chain in graph.split(";\n"):
        for item in chain.split(","):
            if item.startswith("drawtext="):
                pairs = item.removeprefix("drawtext=").split(":")
                found.append(dict(pair.split("=", 1) for pair in pairs))
    return found


def test_no_text_of_a_storyboard_reaches_an_argv_or_a_filtergraph() -> None:
    rng = random.Random(SEED)
    limits = SandboxLimits()
    for _ in range(CASES):
        document, texts = random_document(rng)
        step = RenderStep.model_validate_json(json.dumps(document))
        plan = build_render(step, PATHS, limits)

        assert sum(segment.frames for segment in plan.segments) == fg.frames(timeline_ms(step.scenes))
        for index, content in texts.items():
            assert plan.files[f"text_{index}.txt"] == content
        assert {name for name in plan.files if name.startswith("text_")} == {f"text_{i}.txt" for i in texts}

        for argv in [*(segment.argv for segment in plan.segments), plan.mux]:
            for value in argv:
                assert SAFE_ARGV.fullmatch(value), value
        for name, content in plan.files.items():
            if name.startswith("text_"):
                continue
            assert SAFE_GRAPH.fullmatch(content), name
            for options in drawtext_filters(content):
                assert set(options) == DRAWTEXT_OPTIONS
                assert options["expansion"] == "none"
                assert options["fontfile"] == str(PATHS.font)
                assert options["textfile"] in {str(PATHS.scratch / f"text_{i}.txt") for i in texts}


@pytest.mark.parametrize("hidden", HIDDEN)
def test_texts_with_hidden_or_direction_changing_characters_are_refused(hidden: str) -> None:
    rng = random.Random(SEED)
    for _ in range(20):
        document, texts = random_document(rng)
        if not texts:
            continue
        index = next(iter(texts))
        content = texts[index][:100]
        cut = rng.randint(0, len(content))
        document["scenes"][index]["text"]["content"] = content[:cut] + hidden + content[cut:]
        with pytest.raises(ValidationError, match="control or invisible"):
            RenderStep.model_validate_json(json.dumps(document))
