"""The search box of the office: every module is asked in turn with what this person may read there.

A module the person has no permission for is left out, not refused: nobody tried its door. The answer names
the modules that were asked, so "nothing found" says where nothing was found. Nothing is stored or
recorded."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, case, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected, clean_single_line, strip_invisible
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.business_units.service import units_by_id
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.knowledge.search import KnowledgeSearch
from app.domains.search.sources import SOURCES, FoundKind, Source

QUESTION_MIN: Final = 2
QUESTION_MAX: Final = 100
EACH: Final = 5  # shown of every module


@dataclass(frozen=True)
class FoundRow:
    id: uuid.UUID
    opens: uuid.UUID
    business_unit_id: uuid.UUID | None  # none: a document for every unit
    title: str
    number: str | None = None
    also: str | None = None  # what else has the words, when title and number do not show them
    day: date | None = None
    archived: bool = False


@dataclass(frozen=True)
class FoundGroup:
    kind: FoundKind
    items: tuple[FoundRow, ...]
    more: bool


@dataclass(frozen=True)
class Answer:
    searched: tuple[FoundKind, ...]
    groups: tuple[FoundGroup, ...]


def _asked(question: str) -> str:
    """Copied names bring characters along that nobody sees; they are dropped, not refused."""
    seen = strip_invisible(question, max_length=len(question) + 1, single_line=True)
    try:
        return clean_single_line(seen, min_length=QUESTION_MIN, max_length=QUESTION_MAX)
    except TextRejected as rejected:
        raise ValidationFailed(field_errors=[FieldError(field="q", code=rejected.code)]) from rejected


def _also(row: Any, question: str) -> str | None:
    shown = f"{row.title} {row.number or ''}".casefold()
    return None if all(word.casefold() in shown for word in question.split()) else (row.also or None)


async def _rows(
    session: AsyncSession, source: Source, units: frozenset[uuid.UUID], question: str
) -> list[FoundRow]:
    """What has every word in one of the source's columns: first what begins with the question, then the
    newest."""

    def has(word: str) -> ColumnElement[bool]:
        return or_(*(text.icontains(word, autoescape=True) for text in source.texts))

    begins = or_(*(text.istartswith(question, autoescape=True) for text in source.texts))
    query = (
        source.query()
        .where(source.unit.in_(units), and_(*(has(word) for word in question.split())))
        .order_by(case((begins, 0), else_=1), source.newest.desc(), source.id)
        .limit(EACH + 1)
    )
    return [
        FoundRow(
            id=row.id,
            opens=row.opens,
            business_unit_id=row.business_unit_id,
            title=row.title,
            number=row.number,
            also=_also(row, question),
            day=row.day,
            archived=bool(row.archived),
        )
        for row in await session.execute(query)
    ]


class SearchService:
    def __init__(self, *, documents: KnowledgeSearch) -> None:
        self._documents = documents

    async def find(self, uow: UnitOfWork, principal: Principal, question: str) -> Answer:
        asked = _asked(question)
        codes = {
            unit.id: unit.code
            for unit in (await units_by_id(uow, principal.active_business_unit_ids)).values()
        }
        searched: list[FoundKind] = []
        groups: list[FoundGroup] = []

        def add(kind: FoundKind, rows: Sequence[FoundRow]) -> None:
            searched.append(kind)
            if rows:
                groups.append(FoundGroup(kind, tuple(rows[:EACH]), more=len(rows) > EACH))

        for source in SOURCES:
            units = frozenset(
                unit
                for unit in principal.business_units_with(source.permission)
                if source.home is None or codes.get(unit) == source.home
            )
            if units:
                add(source.kind, await _rows(uow.session, source, units, asked))
        if principal.business_units_with(Permission.KNOWLEDGE_READ):
            add(FoundKind.DOCUMENT, await self._of_documents(uow, principal, asked))
        return Answer(tuple(searched), tuple(groups))

    async def _of_documents(self, uow: UnitOfWork, principal: Principal, asked: str) -> list[FoundRow]:
        """Their own search ranks a document with some of the words; here every word has to be in it, as in
        the other modules."""
        return [
            FoundRow(
                id=part.document_id,
                opens=part.document_id,
                business_unit_id=part.business_unit_id,
                title=part.title,
            )
            for part in await self._documents.find(uow, principal, asked)
            if part.words == part.asked
        ]
