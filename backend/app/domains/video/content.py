"""What a version holds: its plan, its shared drawings and its scenes. Drawings and scenes are kept as the
canonical JSON that was checked, so a scene that a revision leaves alone is the same text with the same
fingerprint."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import Format, Purpose, SceneData, SceneDocument, Symbol, SymbolSet


@dataclass(frozen=True, slots=True)
class VersionContent:
    plan: VideoPlan
    symbols: str
    scenes: tuple[str, ...]


def fingerprint_of(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def read_symbols(symbols: str) -> Mapping[str, Symbol]:
    return SymbolSet.model_validate_json(symbols).symbols


def read_scene(data: str) -> SceneData:
    return SceneData.model_validate_json(data)


def document(content: VersionContent, *, format: Format, purpose: Purpose, simulated: bool) -> SceneDocument:
    """The whole video as the sandbox draws it."""
    return SceneDocument.model_validate_json(
        json.dumps(
            {
                "version": 1,
                "format": format,
                "purpose": purpose,
                "simulated": simulated,
                "palette": content.plan.palette,
                "symbols": json.loads(content.symbols)["symbols"],
                "scenes": [
                    {"seconds": scene.seconds, "data": json.loads(data)}
                    for scene, data in zip(content.plan.scenes, content.scenes, strict=True)
                ],
            },
            ensure_ascii=False,
        )
    )
