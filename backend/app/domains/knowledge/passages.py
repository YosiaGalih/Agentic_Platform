"""What of the Knowledge Base an AI run is shown (docs/phase-9/DESIGN.md section 6, ADR-008 addendum).

The model has one call and no way to search. Code looks for the parts that fit the task before that call: of
documents in force, of the task's unit or for every unit. They are frozen in the run's input, so the page of
the run can say which versions were read. An approved text is still data: it gives nobody a permission.

At most three documents, and as much text as three full sections. A house style is often five short rules
under five headings: a document about the subject of the task is shown whole when it is short, so that a rule
never comes without the prohibition below it."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from itertools import groupby
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text import strip_invisible
from app.domains.knowledge.access import of_units
from app.domains.knowledge.search import Part, fitting_parts, words_of
from app.domains.knowledge.text import SECTION_MAX, TITLE_MAX
from app.infrastructure.models import KnowledgeSection, KnowledgeVersion

DOCUMENTS_MAX: Final = 3
_AROUND: Final = 60  # letters the prompt puts around a part
SHOWN_MAX: Final = DOCUMENTS_MAX * (SECTION_MAX + 2 * TITLE_MAX + _AROUND)


def _fits(part: Part) -> bool:
    """A word in the title or the heading, or two in the text: a single word in a text says little."""
    return part.title_worth > 0 or part.heading_worth > 0 or part.own_words > 1


def chosen(parts: Sequence[Part]) -> list[tuple[Part, int]]:
    """What is shown, the best document first and each in its own order. Every document gives its best section
    before one of them gives more, the one about the subject first; that is the place each has here, counted
    from nought."""
    found: list[list[Part]] = []
    fitting = sorted((part for part in parts if _fits(part)), key=lambda part: str(part.document_id))
    for _, group in groupby(fitting, key=lambda part: part.document_id):
        found.append(sorted(group, key=lambda part: (-part.heading_worth, -part.own_worth, part.position)))

    def about(sections: list[Part]) -> tuple[float, float, float, str, str]:
        best = sections[0]
        most = max(part.own_worth for part in sections)
        return (-best.title_worth, -best.heading_worth, -most, best.title, str(best.document_id))

    documents = sorted(found, key=about)[:DOCUMENTS_MAX]
    turns = [sections[0] for sections in documents] + [part for each in documents for part in each[1:]]
    kept: dict[uuid.UUID, int] = {}
    room = SHOWN_MAX
    for part in turns:
        size = len(part.title) + len(part.heading) + part.length + _AROUND
        if size <= room:
            kept[part.id] = len(kept)
            room -= size
    return [
        (part, kept[part.id])
        for sections in documents
        for part in sorted(sections, key=lambda one: one.position)
        if part.id in kept
    ]


def _seen(value: str, *, single_line: bool = True) -> str:
    """As a person who opens the document sees it."""
    return strip_invisible(value, max_length=len(value), single_line=single_line)


async def passages_for(
    session: AsyncSession, business_unit_id: uuid.UUID, asked: str, *, today: date
) -> list[dict[str, Any]]:
    units = of_units(KnowledgeSection.business_unit_id, frozenset({business_unit_id}))
    picked = {
        part.id: rank
        for part, rank in chosen(await fitting_parts(session, words_of(asked), units, today=today))
    }
    rows = await session.execute(
        select(KnowledgeSection, KnowledgeVersion.version_number)
        .join(KnowledgeVersion, KnowledgeVersion.id == KnowledgeSection.version_id)
        .where(KnowledgeSection.id.in_(picked))
    )
    texts = {section.id: (section, number) for section, number in rows.all()}
    return [
        {
            "document_id": str(section.document_id),
            "version_id": str(section.version_id),
            "version": number,
            "title": _seen(section.title),
            "heading": _seen(section.heading),
            "text": _seen(section.text, single_line=False),
            "rank": rank,
        }
        for (section, number), rank in ((texts[one], rank) for one, rank in picked.items())
    ]
