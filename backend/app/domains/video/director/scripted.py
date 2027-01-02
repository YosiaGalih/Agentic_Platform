"""The free simulator: answers without a model, always the same for the same request. It lets people and tests
try the whole way from a script to a video; what it draws is a plain cup with the words of the script, and
every video made with it carries the mark "SIMULASI"."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from app.domains.agents.pricing import SCRIPTED_DIRECTOR_MODEL_ID, TokenUsage
from app.domains.video.director.base import Call, DirectorReply, DirectorRequest, as_json
from app.domains.video.plan import shown_text
from app.media_sandbox.scene.glyphs import DRAWABLE
from app.media_sandbox.scene.model import (
    MAX_SCENE_SECONDS,
    MAX_SCENES,
    MAX_VIDEO_SECONDS,
    MIN_SCENE_SECONDS,
    MIN_VIDEO_SECONDS,
)

type Task = Mapping[str, Any]

PALETTE: Final = {
    "ink": "#2A1A12",
    "cream": "#FFF4E2",
    "clay": "#C8643C",
    "clay-light": "#F0B48C",
    "leaf": "#2E7D4F",
    "sun": "#FFB627",
}
_COLOURS: Final = {
    "hijau": "#2E7D4F",
    "merah": "#C62828",
    "biru": "#1E63B5",
    "kuning": "#E0A100",
    "ungu": "#6A3FA0",
    "cokelat": "#7A4A2A",
}
_CUP: Final = "cup"
_WORDS_IN_PICTURE: Final = 36
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+|\n+")
_NUMBER: Final = re.compile(r"\d+")


# ---------------------------------------------------------------- the plan
def _sentences(script: str) -> list[str]:
    found = [shown_text(part, 200) for part in _SENTENCE_END.split(script)]
    return [part for part in found if any(character.isalnum() for character in part)] or ["Pembuka"]


def _lengths(sentences: list[str], seconds: int | None) -> list[float]:
    if seconds is None:
        wished = [min(8.0, max(3.0, round(2.5 + 0.35 * len(part.split())))) for part in sentences]
        if MIN_VIDEO_SECONDS <= sum(wished) <= MAX_VIDEO_SECONDS:
            return wished
        seconds = round(MIN_VIDEO_SECONDS if sum(wished) < MIN_VIDEO_SECONDS else MAX_VIDEO_SECONDS)
    tenths, rest = divmod(seconds * 10, len(sentences))
    return [(tenths + (index < rest)) / 10 for index in range(len(sentences))]


def _plan(task: Task, _: Task) -> dict[str, Any]:
    seconds = task["seconds"]
    sentences = _sentences(task["script"])
    fewest = math.ceil(seconds / MAX_SCENE_SECONDS) if seconds else 1
    most = min(MAX_SCENES, math.floor(seconds / MIN_SCENE_SECONDS)) if seconds else MAX_SCENES
    shown = sentences[:most]
    shown += [f"Sudut lain {number}: {shown[-1]}" for number in range(1, fewest - len(shown) + 1)]
    left_out = len(sentences) - most
    return {
        "title": shown_text(f"Simulasi: {sentences[0]}", 80),
        "palette": [{"name": name, "color": color} for name, color in PALETTE.items()],
        "symbols": [{"id": _CUP, "description": "Gelas kopi, lebar 200 piksel, titik asalnya di tengah"}],
        "scenes": [
            {"description": sentence, "seconds": length, "uses": [_CUP]}
            for sentence, length in zip(shown, _lengths(shown, seconds), strict=True)
        ],
        "omitted": f"{left_out} kalimat terakhir naskah tidak dipakai." if left_out > 0 else None,
    }


# ---------------------------------------------------------------- the drawings
def _symbols(task: Task, _: Task) -> dict[str, Any]:
    return {"symbols": {item["id"]: _cup(item.get("change")) for item in task["draw"]}}


def _cup(change: str | None) -> dict[str, Any]:
    # Another request gives another shape, the same request the same one.
    round_ = 30 if change is None else 60 + hashlib.sha256(change.encode()).digest()[0] % 60
    body = f"M-100 -100 L100 -100 C100 {round_} 70 110 40 110 L-40 110 C-70 110 -100 {round_} -100 -100 Z"
    light = {
        "type": "linear",
        "from": [-100, 0],
        "to": [100, 0],
        "stops": [[0, "clay-light"], [0.5, "clay"], [1, "clay"]],
    }
    steam = {
        "type": "path",
        "d": "M0 -130 C-30 -160 30 -190 0 -230",
        "stroke": {"paint": "cream", "width": 12},
    }
    return {
        "layers": [
            {"name": "steam", "wiggle": {"x": [10, 0.4, 0]}, "shapes": [steam]},
            {
                "name": "body",
                "shapes": [
                    {
                        "type": "path",
                        "d": "M95 -70 C170 -75 165 40 80 40",
                        "stroke": {"paint": "clay", "width": 20},
                    },
                    {"type": "path", "d": body, "fill": light},
                    {"type": "ellipse", "y": -100, "rx": 100, "ry": 22, "fill": "clay-light"},
                    {"type": "ellipse", "y": -98, "rx": 86, "ry": 16, "fill": "ink"},
                ],
            },
        ]
    }


# ---------------------------------------------------------------- a scene
def _scene(task: Task, shared: Task) -> dict[str, Any]:
    width, height = shared["canvas"]["width"], shared["canvas"]["height"]
    number, seconds = task["scene"], task["seconds"]
    side = min(width, height)
    middle, table = width / 2, round(height * 0.72)
    left_to_right = number % 2 == 1
    sun = [round(width * share) for share in ((0.2, 0.8) if left_to_right else (0.8, 0.2))]
    layers: list[dict[str, Any]] = [
        {
            "anim": {"x": [[0, sun[0]], [seconds, sun[1], "linear"]]},
            "shapes": [
                {"type": "ellipse", "y": round(height * 0.5), "rx": side / 6, "ry": side / 6, "fill": "sun"}
            ],
        },
        {"shapes": [{"type": "rect", "y": table, "w": width, "h": height - table, "fill": "leaf"}]},
        {
            "x": middle,
            "y": table - side * 0.1,
            "wiggle": {"rotate": [2, 0.5, 0]},
            "shapes": [
                {"type": "symbol", "id": _CUP, "scale": [[0, side / 720], [seconds, side / 600, "linear"]]}
            ],
        },
    ]
    if shared["purpose"] == "social":
        layers.append(_words(task, width, height))
    sky = ("cream", "clay-light") if number % 3 else ("clay-light", "cream")
    return {
        "background": {
            "type": "linear",
            "from": [0, 0],
            "to": [0, height],
            "stops": [[0, sky[0]], [1, sky[1]]],
        },
        "transition": {"kind": "cut"} if number == 1 else {"kind": "fade", "seconds": 0.4},
        "layers": layers,
    }


def _words(task: Task, width: int, height: int) -> dict[str, Any]:
    source = str(task.get("change") or task["description"])
    drawable = "".join(character for character in source if character in DRAWABLE)
    text = shown_text(drawable, _WORDS_IN_PICTURE) or f"Adegan {task['scene']}"
    top = round(height * 0.12)
    return {
        "shapes": [
            {
                "type": "rect",
                "x": width * 0.1,
                "y": top,
                "w": width * 0.8,
                "h": 270,
                "r": 36,
                "fill": "ink",
            },
            {
                "type": "text",
                "text": text,
                "x": width / 2,
                "y": top + 90,
                "size": 60,
                "font": "sans-bold",
                "fill": "cream",
                "max_width": width * 0.72,
                "reveal": "words",
                "at": 0.4,
            },
        ]
    }


# ---------------------------------------------------------------- looking and revising
def _review(_: Task, __: Task) -> dict[str, Any]:
    return {"notes": []}


def _action(request: str, count: int, about: int | None) -> dict[str, Any]:
    """One action from a few plain Indonesian phrases; anything else changes one scene."""
    words = request.lower()
    numbers = [int(number) for number in _NUMBER.findall(words)]
    if "hapus" in words and numbers:
        return {"action": "HAPUS", "scene": numbers[0]}
    if "tambah" in words and "adegan" in words:
        return {"action": "TAMBAH", "after": count, "description": request, "seconds": 4, "uses": [_CUP]}
    if "pindah" in words and len(numbers) >= 2:
        return {"action": "PINDAH", "scene": numbers[0], "after": numbers[1]}
    if "detik" in words and len(numbers) >= 2:
        return {"action": "UBAH_DURASI", "scene": numbers[0], "seconds": numbers[1]}
    if "warna" in words:
        colour = next((value for name, value in _COLOURS.items() if name in words), _COLOURS["hijau"])
        return {"action": "UBAH_WARNA", "name": "clay", "color": colour}
    if "gambar ulang" in words:
        return {"action": "UBAH_SIMBOL", "symbol": _CUP, "recolor": [], "change": request}
    named = next((number for number in numbers if 1 <= number <= count), 1)
    return {
        "action": "UBAH",
        "scene": about or named,
        "description": request,
        "change": request,
        "uses": [_CUP],
    }


def _revise(task: Task, _: Task) -> dict[str, Any]:
    return {"actions": [_action(task["request"], len(task["scenes"]), task.get("about_scene"))]}


def _caption(task: Task, _: Task) -> dict[str, Any]:
    return {"caption": f"{task['title']}. Teks contoh dari simulasi.", "hashtags": ["simulasi"]}


_ANSWERS: Final[Mapping[Call, Callable[[Task, Task], dict[str, Any]]]] = {
    Call.PLAN: _plan,
    Call.SYMBOLS: _symbols,
    Call.SCENE: _scene,
    Call.REVIEW: _review,
    Call.REVISE: _revise,
    Call.CAPTION: _caption,
}


class ScriptedDirector:
    name = "scripted"

    async def ask(self, request: DirectorRequest) -> DirectorReply:
        return DirectorReply(
            text=as_json(_ANSWERS[request.call](request.task, request.shared or {})),
            usage=TokenUsage(),
            stop_reason="end_turn",
            model_id=SCRIPTED_DIRECTOR_MODEL_ID,
        )

    async def aclose(self) -> None:
        return None
