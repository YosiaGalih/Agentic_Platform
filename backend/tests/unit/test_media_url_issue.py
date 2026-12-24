"""``MediaUrlService.issue``: what it checks before it touches the quota, storage or the audit log. The rest
(quota, signing, audit) is in ``tests/integration/test_media_urls.py``."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from app.core.errors import PermissionDenied
from app.domains.assets.media_urls import MediaUrlService, UrlPurpose
from app.domains.identity.policy import Permission
from app.infrastructure.models import Asset, AssetVersion


class _Principal:
    """Holds no permission and remembers what it was asked."""

    def __init__(self) -> None:
        self.asked: list[Permission] = []

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool:
        self.asked.append(permission)
        return False


class _Authorizer:
    async def deny(self, principal: Any, *, error: Exception, **details: Any) -> Exception:
        return error


def _service() -> MediaUrlService:
    # Nothing past the permission check is reached: storage, clock, settings and the limiter stay unused.
    unused: Any = None
    return MediaUrlService(
        authorizer=_Authorizer(),  # type: ignore[arg-type]
        storage=unused,
        clock=unused,
        settings=unused,
        limiter=unused,
    )


def _asset(kind: str) -> Asset:
    return Asset(id=uuid.uuid4(), business_unit_id=uuid.uuid4(), kind=kind)


def _version_of(asset: Asset) -> AssetVersion:
    return AssetVersion(id=uuid.uuid4(), asset_id=asset.id, business_unit_id=asset.business_unit_id)


@pytest.mark.parametrize(
    ("kind", "permission"),
    [
        ("VIDEO", Permission.ASSETS_DOWNLOAD_ORIGINAL),
        ("IMAGE", Permission.ASSETS_DOWNLOAD_ORIGINAL),
        ("AUDIO", Permission.ASSETS_DOWNLOAD_ORIGINAL),
        ("RENDER_OUTPUT", Permission.CREATIVE_READ),
    ],
)
async def test_the_permission_follows_what_the_asset_is(kind: str, permission: Permission) -> None:
    asset = _asset(kind)
    principal = _Principal()

    with pytest.raises(PermissionDenied):
        await _service().issue(
            None,  # type: ignore[arg-type]
            principal,  # type: ignore[arg-type]
            asset=asset,
            version=_version_of(asset),
            purpose=UrlPurpose.DOWNLOAD,
        )
    assert principal.asked == [permission]


async def test_a_version_of_another_asset_gets_no_url() -> None:
    asset = _asset("VIDEO")
    principal = _Principal()

    with pytest.raises(RuntimeError):  # a caller's bug: an internal error, never a URL
        await _service().issue(
            None,  # type: ignore[arg-type]
            principal,  # type: ignore[arg-type]
            asset=asset,
            version=_version_of(_asset("VIDEO")),
            purpose=UrlPurpose.PLAY,
        )
    assert principal.asked == []
