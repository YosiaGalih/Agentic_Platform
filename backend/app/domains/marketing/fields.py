"""What a person may write into a post, field by field. All refusals come back at once, each with its
field."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import FieldError, ValidationFailed
from app.domains.kopi.catalog import RecordStatus
from app.domains.publishing import text
from app.domains.publishing.gate import PHOTO, POST_KINDS
from app.domains.stock.text import TextRejected, clean_line, clean_note
from app.infrastructure.models import Asset, AssetVersion, Campaign, KopiProduct

TITLE_MAX: Final = 120
NOTE_MAX: Final = 500
FILES_MAX: Final = 10
PLANNED_FROM: Final = datetime(2020, 1, 1, tzinfo=UTC)
PLANNED_AHEAD: Final = timedelta(days=2 * 366)
FILES: Final = "asset_ids"
# The name at the API and the column it is kept in.
COLUMNS: Final[Mapping[str, str]] = {
    "status": "status",
    "title": "title",
    "note": "note",
    "platform": "platform_key",
    "account_name": "account_name",
    "planned_at": "planned_at",
    "product_id": "product_id",
    "campaign_id": "campaign_id",
    "caption": "caption",
    "hashtags": "hashtags",
    "visibility": "visibility",
}
_NULLABLE: Final = frozenset({"note", "platform", "account_name", "planned_at", "product_id", "campaign_id"})


@dataclass(frozen=True)
class ChosenFile:
    asset_id: uuid.UUID
    version_id: uuid.UUID
    is_photo: bool


def _clean(name: str, value: Any, now: datetime) -> Any:
    if name == "title":
        return clean_line(value, max_length=TITLE_MAX)
    if name == "note":
        return clean_note(value, max_length=NOTE_MAX)
    if name == "account_name":
        return text.clean_account(value) if value.strip() else None
    if name == "caption":
        return text.clean_caption(value) if value.strip() else ""
    if name == "hashtags":
        return text.clean_hashtags(value)
    if name == "planned_at":
        if not PLANNED_FROM <= value <= now + PLANNED_AHEAD:
            raise TextRejected("OUT_OF_RANGE")
        return value.astimezone(UTC)
    return value


def clean_fields(values: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """By API name. ``caption`` and ``hashtags`` are judged together by ``check_text``."""
    cleaned: dict[str, Any] = {}
    refused = []
    for name, value in values.items():
        if value is None:
            if name not in _NULLABLE:
                refused.append(FieldError(field=name, code="null_not_allowed"))
            cleaned[name] = None
            continue
        try:
            cleaned[name] = _clean(name, value, now)
        except TextRejected as error:
            refused.append(FieldError(field=name, code=error.code))
    if refused:
        raise ValidationFailed(field_errors=refused)
    return cleaned


def check_text(caption: str, hashtags: Sequence[str]) -> None:
    """As it is written. Its prices are filled in, and judged again, when it is sent."""
    try:
        text.check_length(caption, hashtags)
    except TextRejected as error:
        raise ValidationFailed(field_errors=[FieldError(field="caption", code=error.code)]) from None


async def require_product(session: AsyncSession, unit: uuid.UUID, product_id: uuid.UUID) -> None:
    found = await session.scalar(
        select(KopiProduct.id).where(
            KopiProduct.id == product_id,
            KopiProduct.business_unit_id == unit,
            KopiProduct.status == RecordStatus.ACTIVE.value,
        )
    )
    if found is None:
        raise ValidationFailed(field_errors=[FieldError(field="product_id", code="NOT_FOUND")])


async def require_campaign(session: AsyncSession, unit: uuid.UUID, campaign_id: uuid.UUID) -> None:
    found = await session.scalar(
        select(Campaign.id).where(
            Campaign.id == campaign_id, Campaign.business_unit_id == unit, Campaign.archived_at.is_(None)
        )
    )
    if found is None:
        raise ValidationFailed(field_errors=[FieldError(field="campaign_id", code="NOT_FOUND")])


async def usable_files(
    session: AsyncSession, unit: uuid.UUID, asset_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, ChosenFile | None]:
    """The current file of each asset of this unit; None for one that a post cannot show."""
    rows = await session.execute(
        select(Asset, AssetVersion)
        .outerjoin(
            AssetVersion,
            and_(AssetVersion.id == Asset.current_version_id, AssetVersion.scan_status == "CLEAN"),
        )
        .where(Asset.id.in_(asset_ids), Asset.business_unit_id == unit)
    )
    return {
        asset.id: None
        if version is None or asset.archived_at is not None or asset.kind not in POST_KINDS
        else ChosenFile(asset.id, version.id, asset.kind == PHOTO)
        for asset, version in rows
    }


async def chosen_files(
    session: AsyncSession, unit: uuid.UUID, asset_ids: Sequence[uuid.UUID]
) -> list[ChosenFile]:
    """One video, or up to ten photos, in this order."""
    found = await usable_files(session, unit, asset_ids)
    files = [found.get(id_) for id_ in asset_ids]
    code = None
    if len(asset_ids) > FILES_MAX:
        code = "TOO_MANY"
    elif len(set(asset_ids)) < len(asset_ids):
        code = "DUPLICATE"
    elif any(id_ not in found for id_ in asset_ids):
        code = "NOT_FOUND"
    elif any(file is None for file in files):
        code = "NOT_USABLE"
    elif len(files) > 1 and not all(file is not None and file.is_photo for file in files):
        code = "MIXED"
    if code is not None:
        raise ValidationFailed(field_errors=[FieldError(field="asset_ids", code=code)])
    return [file for file in files if file is not None]
