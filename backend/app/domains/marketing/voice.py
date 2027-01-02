"""The brand voice of KOPI BUKA TUTUP (docs/phase-8/DESIGN.md section 6): one short text about how the coffee
shop writes, in versions. The newest one counts and is shown to the AI as guidance on style; an old one
never changes. Who writes the posts writes it, who reads them reads it. The audit names the version, not
the text."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_visible_text
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.records import event, version_conflict
from app.domains.kopi.units import require_kopi_unit
from app.domains.publishing.views import Person
from app.infrastructure.models import BrandVoice

TEXT_MAX: Final = 1500
LINES_MAX: Final = 40
HISTORY_LIMIT: Final = 50


@dataclass(frozen=True)
class VoiceVersion:
    id: uuid.UUID
    version: int
    text: str
    written_by: Person
    written_at: datetime


@dataclass(frozen=True)
class VoiceHistory:
    versions: Sequence[VoiceVersion]  # the newest first; that one counts
    truncated: bool


def clean_voice(value: str) -> str:
    try:
        cleaned = clean_multi_line(value, max_length=TEXT_MAX)
        return clean_visible_text(cleaned, max_length=TEXT_MAX, max_lines=LINES_MAX)
    except TextRejected as rejected:
        raise ValidationFailed(field_errors=[FieldError(field="text", code=rejected.code)]) from None


async def current_voice(session: AsyncSession, business_unit_id: uuid.UUID) -> BrandVoice | None:
    """The newest version, or None while nobody wrote one."""
    voice: BrandVoice | None = await session.scalar(
        select(BrandVoice)
        .where(BrandVoice.business_unit_id == business_unit_id)
        .order_by(BrandVoice.version_number.desc())
        .limit(1)
    )
    return voice


class BrandVoiceService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def read(self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID) -> VoiceHistory:
        await self._authorizer.units_for(
            principal, Permission.MARKETING_READ, business_unit_id, action="marketing.brand_voice.read"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        return await self._history(uow.session, business_unit_id)

    async def save(
        self,
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID,
        *,
        value: str,
        expected_version: int,
    ) -> VoiceHistory:
        """A new version; the text that is in force already is none, also when it is sent again because its
        answer was lost. ``expected_version``: the one the person read, 0 when there was none."""
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.MARKETING_EDIT, business_unit_id, action="marketing.brand_voice.save"
        )
        await require_kopi_unit(session, business_unit_id)
        written = clean_voice(value)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"brand_voice:{business_unit_id}"},
        )
        current = await current_voice(session, business_unit_id)
        if current is None or current.text != written:
            if (0 if current is None else current.version_number) != expected_version:
                raise version_conflict()
            voice = BrandVoice(
                id=uuid.uuid4(),
                business_unit_id=business_unit_id,
                version_number=expected_version + 1,
                text=written,
                created_by=principal.user_id,
                created_at=self._clock.now(),
            )
            session.add(voice)
            await session.flush()
            uow.record(
                event(
                    principal,
                    action="marketing.brand_voice.saved",
                    resource_type="brand_voice",
                    resource_id=voice.id,
                    business_unit_id=business_unit_id,
                    metadata={"version": voice.version_number},
                )
            )
        return await self._history(session, business_unit_id)

    async def _history(self, session: AsyncSession, business_unit_id: uuid.UUID) -> VoiceHistory:
        rows = (
            await session.scalars(
                select(BrandVoice)
                .where(BrandVoice.business_unit_id == business_unit_id)
                .order_by(BrandVoice.version_number.desc())
                .limit(HISTORY_LIMIT + 1)
            )
        ).all()
        names = await user_names(session, {row.created_by for row in rows})
        return VoiceHistory(
            versions=[
                VoiceVersion(
                    id=row.id,
                    version=row.version_number,
                    text=row.text,
                    written_by=Person(row.created_by, names.get(row.created_by, "?")),
                    written_at=row.created_at,
                )
                for row in rows[:HISTORY_LIMIT]
            ],
            truncated=len(rows) > HISTORY_LIMIT,
        )
