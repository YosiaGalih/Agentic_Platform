"""Music under a final video: a sound of the library that was scanned and whose right to use a person
confirmed (docs/phase-7/DESIGN.md section 5.7). Checked when a person picks it and again, under a lock, when
the file is recorded."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from app.infrastructure.models import Asset, AssetVersion
from app.media_sandbox.protocol import MIN_MUSIC_MS

NOT_AUDIO: Final = "NOT_AUDIO"
TOO_SHORT: Final = "MUSIC_TOO_SHORT"
UNAVAILABLE: Final = "MUSIC_UNAVAILABLE"
RIGHTS_MISSING: Final = "MUSIC_RIGHTS_MISSING"
BOUND: Final = "BOUND_TO_PROJECT"

_SHORTEST: Final = Decimal(MIN_MUSIC_MS) / 1000


def music_problem(asset: Asset, version: AssetVersion | None) -> str | None:
    """Why this sound cannot be used now; None when it can."""
    if asset.kind != "AUDIO":
        return NOT_AUDIO
    if asset.bound_project_id is not None:  # a client's material belongs to their project
        return BOUND
    if (
        asset.status != "READY"
        or asset.archived_at is not None
        or version is None
        or version.scan_status != "CLEAN"
        or version.storage_key is None
        or version.duration_seconds is None
    ):
        return UNAVAILABLE
    if version.duration_seconds < _SHORTEST:
        return TOO_SHORT
    if asset.rights_status != "CONFIRMED":
        return RIGHTS_MISSING
    return None
