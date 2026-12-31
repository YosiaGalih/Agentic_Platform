"""What of the Knowledge Base an AI run is shown (docs/phase-9/DESIGN.md section 6, ADR-008 addendum).

The model has one call and no way to search. Code looks for the parts that fit the task before that call: at
most three, of documents in force, of the task's unit or for every unit. They are frozen in the run's input,
so the page of the run can say which versions were read. An approved text is still data: it gives nobody a
permission."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text import strip_invisible
from app.domains.knowledge.access import of_units
from app.domains.knowledge.search import Found, best_parts, words_of
from app.infrastructure.models import KnowledgeSection

PASSAGES_MAX: Final = 3
_LOOKED_AT: Final = 10


def _fits(found: Found) -> bool:
    """One word in the title or heading, or two in the text: a single word in a text says little."""
    return found.in_title > 0 or found.words > 1


def _seen(value: str, *, single_line: bool = True) -> str:
    """As a person who opens the document sees it."""
    return strip_invisible(value, max_length=len(value), single_line=single_line)


async def passages_for(
    session: AsyncSession, business_unit_id: uuid.UUID, asked: str, *, today: date
) -> list[dict[str, Any]]:
    found = await best_parts(
        session,
        words_of(asked),
        of_units(KnowledgeSection.business_unit_id, frozenset({business_unit_id})),
        today=today,
        limit=_LOOKED_AT,
    )
    return [
        {
            "document_id": str(part.document_id),
            "version_id": str(part.version_id),
            "version": part.number,
            "title": _seen(part.title),
            "heading": _seen(part.heading),
            "text": _seen(part.text, single_line=False),
        }
        for part in found
        if _fits(part)
    ][:PASSAGES_MAX]
