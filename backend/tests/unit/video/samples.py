"""A small finished version for the tests of revisions: three scenes, two symbols."""

from __future__ import annotations

import json
from typing import Any

from app.domains.video.content import VersionContent
from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import SceneData, SymbolSet, canonical_json

PALETTE = {"ink": "#20150F", "cream": "#FFF3E0", "leaf": "#2E7D4F", "sun": "#FFB300"}

BEAN = {"layers": [{"shapes": [{"type": "ellipse", "x": 0, "y": 0, "rx": 30, "ry": 40, "fill": "ink"}]}]}
CUP = {
    "layers": [
        {
            "name": "body",
            "shapes": [
                {"type": "rect", "x": -60, "y": -60, "w": 120, "h": 120, "fill": "leaf"},
                {"type": "symbol", "id": "bean", "x": 0, "y": 0},
            ],
        },
        {"name": "steam", "shapes": [{"type": "rect", "x": -5, "y": -90, "w": 10, "h": 30, "fill": "cream"}]},
    ],
    "variants": {"cold": {"hide": ["steam"]}},
}


def plan(**extra: Any) -> VideoPlan:
    return VideoPlan.model_validate(
        {
            "title": "Kopi pagi",
            "palette": PALETTE,
            "symbols": [{"id": "cup", "description": "Cangkir"}, {"id": "bean", "description": "Biji"}],
            "scenes": [
                {"description": "Matahari terbit", "seconds": 4, "uses": []},
                {"description": "Cangkir di meja", "seconds": 5, "uses": ["cup"]},
                {"description": "Biji kopi jatuh", "seconds": 3, "uses": ["bean"]},
            ],
            **extra,
        }
    )


def scene(*shapes: dict[str, Any], **extra: Any) -> str:
    data = {
        "background": "cream",
        "layers": [{"shapes": list(shapes)}],
        "transition": {"kind": "fade", "seconds": 0.5},
        **extra,
    }
    return canonical_json(SceneData.model_validate_json(json.dumps(data))).decode()


def symbols(**extra: Any) -> str:
    data = {"symbols": {"cup": CUP, "bean": BEAN, **extra}}
    return canonical_json(SymbolSet.model_validate_json(json.dumps(data))).decode()


def content() -> VersionContent:
    sun = {"type": "ellipse", "x": 500, "y": 500, "rx": 90, "ry": 90, "fill": "sun"}
    return VersionContent(
        plan=plan(),
        symbols=symbols(),
        scenes=(
            scene(sun),
            scene({"type": "symbol", "id": "cup", "x": 540, "y": 900}),
            scene({"type": "symbol", "id": "bean", "x": 540, "y": 400}),
        ),
    )
