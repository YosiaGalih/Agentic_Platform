"""The moves of a publication and what an approval covers. The database holds the same table of moves
(migration 0011)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from app.core.errors import Conflict
from app.domains.agents.canonical import payload_hash
from app.domains.publishing.platforms import SocialPlatform


class PublicationStatus(StrEnum):
    WAITING = "WAITING"
    APPROVED = "APPROVED"
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"
    PUBLISHED = "PUBLISHED"
    REMOVED = "REMOVED"


class Visibility(StrEnum):
    PUBLIC = "PUBLIC"
    PRIVATE = "PRIVATE"


_S = PublicationStatus
PUBLICATION_MOVES: Final[Mapping[PublicationStatus, frozenset[PublicationStatus]]] = MappingProxyType(
    {
        _S.WAITING: frozenset({_S.APPROVED, _S.DECLINED, _S.WITHDRAWN}),
        _S.APPROVED: frozenset({_S.WITHDRAWN, _S.PUBLISHED}),
        _S.PUBLISHED: frozenset({_S.PUBLISHED, _S.REMOVED}),  # to itself: its address is corrected
        _S.DECLINED: frozenset(),
        _S.WITHDRAWN: frozenset(),
        _S.REMOVED: frozenset(),
    }
)
OPEN: Final = frozenset({_S.WAITING, _S.APPROVED})
FREEZING: Final = OPEN | {_S.PUBLISHED, _S.REMOVED}  # its post may not change any more, nor be sent again


def require_move(current: PublicationStatus, target: PublicationStatus, *, corrected: bool = False) -> None:
    """A state that leads to itself is a correction, and only a correction leads there."""
    if target not in PUBLICATION_MOVES[current] or corrected != (current is target):
        raise Conflict(
            f"A publication cannot move from {current.value} to {target.value}.",
            code="INVALID_PUBLICATION_TRANSITION",
        )


@dataclass(frozen=True)
class FileHash:
    asset_version_id: uuid.UUID
    file_sha256: str
    copy_sha256: str | None  # of a post's file: what goes out instead of the file itself


@dataclass(frozen=True)
class PostPayload:
    """What a request made from a post of the calendar covers besides."""

    social_post_id: uuid.UUID
    files: tuple[FileHash, ...]  # in the order they are shown
    prices: tuple[tuple[str, Decimal], ...]  # the text already holds them; which product said which


@dataclass(frozen=True)
class Payload:
    """Everything an approval covers. None of it can change: another text or file is another request. Without
    a post its shape is the one of version 0011, so a request that waited since then stays valid."""

    publication_id: uuid.UUID
    platform: SocialPlatform
    account_name: str
    caption: str
    hashtags: tuple[str, ...]
    visibility: Visibility
    ai_label: bool
    asset_version_id: uuid.UUID
    file_sha256: str
    post: PostPayload | None = None

    def digest(self) -> str:
        return payload_hash(
            {
                "publication_id": str(self.publication_id),
                "platform": self.platform.value,
                "account_name": self.account_name,
                "caption": self.caption,
                "hashtags": list(self.hashtags),
                "visibility": self.visibility.value,
                "ai_label": self.ai_label,
                "asset_version_id": str(self.asset_version_id),
                "file_sha256": self.file_sha256,
            }
            | ({} if self.post is None else _of_post(self.post))
        )


def _of_post(post: PostPayload) -> dict[str, object]:
    return {
        "social_post_id": str(post.social_post_id),
        "files": [
            {
                "asset_version_id": str(file.asset_version_id),
                "file_sha256": file.file_sha256,
                "copy_sha256": file.copy_sha256,
            }
            for file in post.files
        ],
        "prices": [{"code": code, "amount": f"{amount:.2f}"} for code, amount in post.prices],
    }
