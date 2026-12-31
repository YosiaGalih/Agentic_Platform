"""What a version holds: its plan, its shared drawings and its scenes. Drawings and scenes are kept as the
canonical JSON that was checked, so a scene that a revision leaves alone is the same text with the same
fingerprint."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.video.plan import VideoPlan
from app.infrastructure.models import VideoScene, VideoVersion
from app.media_sandbox.scene.model import (
    Format,
    Purpose,
    SceneData,
    SceneDocument,
    Symbol,
    SymbolSet,
    canonical_json,
)

NO_SYMBOLS: Final = canonical_json(SymbolSet(symbols={})).decode()


@dataclass(frozen=True, slots=True)
class VersionContent:
    plan: VideoPlan
    symbols: str
    scenes: tuple[str, ...]


class Incomplete(Exception):
    """A row lacks what its state promises. Only a bug or a hand in the database gets here."""


def there[T](value: T | None) -> T:
    if value is None:
        raise Incomplete
    return value


async def scenes_of(session: AsyncSession, version_id: uuid.UUID) -> list[VideoScene]:
    return list(
        (
            await session.execute(
                select(VideoScene).where(VideoScene.version_id == version_id).order_by(VideoScene.position)
            )
        ).scalars()
    )


async def content_of(session: AsyncSession, version: VideoVersion) -> VersionContent:
    """A version whose scenes are all written."""
    return VersionContent(
        plan=VideoPlan.model_validate(there(version.plan)),
        symbols=there(version.symbols),
        scenes=tuple(there(scene.data) for scene in await scenes_of(session, version.id)),
    )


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
