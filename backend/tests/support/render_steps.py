"""Render and QA steps of the spool protocol as the dispatcher writes them (JSON documents), for the tests of
the render builder, the QA and the runner. The protocol models are strict and JSON has no tuples, so steps are
validated from JSON, as the sandbox reads them."""

from __future__ import annotations

import json
from typing import Any

from app.media_sandbox.protocol import QaStep, RenderStep


def clip(name: str = "clip.mp4", **overrides: Any) -> dict[str, Any]:
    return {
        "name": name,
        "kind": "VIDEO",
        "demuxer": "mov",
        "display_width": 1920,
        "display_height": 1080,
        "duration_ms": 10_000,
        "has_audio": True,
        **overrides,
    }


def photo(name: str = "photo.png", **overrides: Any) -> dict[str, Any]:
    return {
        "name": name,
        "kind": "IMAGE",
        "demuxer": "png_pipe",
        "display_width": 1200,
        "display_height": 800,
        "has_audio": False,
        **overrides,
    }


def song(name: str = "song.mp3", **overrides: Any) -> dict[str, Any]:
    return {
        "name": name,
        "kind": "AUDIO",
        "demuxer": "mp3",
        "duration_ms": 60_000,
        "has_audio": True,
        **overrides,
    }


def scene(source: str = "clip.mp4", **overrides: Any) -> dict[str, Any]:
    return {
        "input": source,
        "start_ms": 0,
        "length_ms": 2000,
        "fit": "FILL",
        "keep_audio": True,
        "audio_volume_pct": 100,
        "transition": "CUT",
        "transition_ms": 0,
        **overrides,
    }


def crossfade(source: str, milliseconds: int = 500, **overrides: Any) -> dict[str, Any]:
    return scene(source, transition="CROSSFADE", transition_ms=milliseconds, **overrides)


def text(content: str, position: str = "BOTTOM", size: str = "M") -> dict[str, Any]:
    return {"content": content, "position": position, "size": size}


def music(source: str = "song.mp3", **overrides: Any) -> dict[str, Any]:
    return {"input": source, "volume_pct": 30, "fade_in_ms": 1000, "fade_out_ms": 2000, **overrides}


def render(**overrides: Any) -> dict[str, Any]:
    """A clip and a photo crossfading over 500 ms: 3.5 s on the landscape profile."""
    return {
        "op": "render",
        "profile": "landscape_1080p",
        "inputs": [clip(), photo()],
        "scenes": [scene(), crossfade("photo.png", keep_audio=False)],
        "timeout_s": 600,
        **overrides,
    }


def qa(**overrides: Any) -> dict[str, Any]:
    step = {
        "op": "qa",
        "input": "render.mp4",
        "demuxer": "mov",
        "profile": "landscape_1080p",
        "expected_duration_ms": 3500,
        "timeout_s": 300,
    }
    return {**step, **overrides}


def render_step(document: dict[str, Any]) -> RenderStep:
    return RenderStep.model_validate_json(json.dumps(document))


def qa_step(document: dict[str, Any]) -> QaStep:
    return QaStep.model_validate_json(json.dumps(document))
