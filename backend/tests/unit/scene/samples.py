"""Small scene data for the tests of ``app.media_sandbox.scene``: plain dictionaries, as a model writes
them."""

from __future__ import annotations

import json
from typing import Any

from app.media_sandbox.scene.model import SceneData, SceneDocument, SymbolSet

PALETTE = {"ink": "#20150F", "cream": "#FFF3E0", "leaf": "#2E7D4F", "sun": "#FFB300"}


def rect(**extra: Any) -> dict[str, Any]:
    return {"type": "rect", "x": 100, "y": 100, "w": 200, "h": 100, "fill": "leaf", **extra}


def text(**extra: Any) -> dict[str, Any]:
    return {
        "type": "text",
        "text": "Halo",
        "x": 540,
        "y": 600,
        "size": 80,
        "font": "sans",
        "fill": "ink",
        **extra,
    }


def layer(*shapes: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"shapes": list(shapes), **extra}


def scene(*layers: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"background": "cream", "layers": list(layers) or [layer(rect())], **extra}


def load_scene(data: dict[str, Any]) -> SceneData:
    return SceneData.model_validate_json(json.dumps(data))


def load_symbols(symbols: dict[str, Any]) -> SymbolSet:
    return SymbolSet.model_validate_json(json.dumps({"symbols": symbols}))


def document(*scenes: dict[str, Any], seconds: float = 3, **extra: Any) -> SceneDocument:
    items = [{"seconds": seconds, "data": item} for item in (scenes or (scene(), scene()))]
    return SceneDocument.model_validate_json(
        json.dumps(
            {
                "version": 1,
                "format": "vertical",
                "purpose": "social",
                "simulated": False,
                "palette": PALETTE,
                "symbols": {},
                "scenes": items,
                **extra,
            }
        )
    )
