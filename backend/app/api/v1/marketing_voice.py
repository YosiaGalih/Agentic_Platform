"""The brand voice of KOPI BUKA TUTUP (docs/phase-8/DESIGN.md section 6)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.publications import user_ref
from app.api.v1.schemas import RequestModel, UserRef
from app.domains.marketing.voice import TEXT_MAX, VoiceHistory

router = APIRouter(prefix="/marketing", tags=["marketing"])


class VoiceSave(RequestModel):
    business_unit_id: uuid.UUID
    text: Annotated[
        str, Field(min_length=1, max_length=2 * TEXT_MAX, description="At most 1,500 characters.")
    ]
    expected_version: Annotated[
        int, Field(ge=0, description="The version the person read; 0: there was none.")
    ]


class VoiceVersionOut(BaseModel):
    id: uuid.UUID
    version: int
    text: str
    written_by: UserRef
    written_at: datetime


class VoiceOut(BaseModel):
    current: VoiceVersionOut | None = Field(description="Null while nobody wrote one.")
    history: list[VoiceVersionOut] = Field(description="Every version, the newest first.")
    truncated: bool


def _voice(history: VoiceHistory) -> VoiceOut:
    versions = [
        VoiceVersionOut(
            id=row.id,
            version=row.version,
            text=row.text,
            written_by=user_ref(row.written_by),
            written_at=row.written_at,
        )
        for row in history.versions
    ]
    return VoiceOut(current=versions[0] if versions else None, history=versions, truncated=history.truncated)


@router.get("/brand-voice", response_model=VoiceOut)
async def read_brand_voice(
    business_unit_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VoiceOut:
    return _voice(await services.brand_voice.read(uow, principal, business_unit_id))


@router.post("/brand-voice", response_model=VoiceOut, status_code=201)
async def save_brand_voice(
    body: VoiceSave, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VoiceOut:
    """A new version; an old one never changes. 409 ``VERSION_CONFLICT``."""
    history = await services.brand_voice.save(
        uow, principal, body.business_unit_id, value=body.text, expected_version=body.expected_version
    )
    await uow.commit()
    return _voice(history)
