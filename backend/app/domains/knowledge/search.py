"""Searching what is in force: PostgreSQL's full-text search with its Indonesian stemmer over the sections
(docs/phase-9/DESIGN.md section 6).

What is asked is cut into words here, so nothing of it is read as search syntax. There are two questions. A
person typed the words, so the part with the most of them comes first, and the answer names one part of each
document (``best_parts``). A task says much besides its subject, so there a title counts before a heading and
a heading before a text, and a word that few documents have counts more (``fitting_parts``)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from sqlalchemy import (
    CTE,
    Boolean,
    ColumnElement,
    Double,
    Text,
    cast,
    column,
    distinct,
    func,
    literal_column,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.knowledge.access import of_units
from app.domains.knowledge.versions import in_force
from app.infrastructure.models import KnowledgeDocument, KnowledgeSection, KnowledgeVersion

WORDS_MAX: Final = 40
FOUND_MAX: Final = 20
PREFIX_FROM: Final = 3  # letters somebody types before the beginning of a word counts
EXCERPT_MAX: Final = 240
_BEFORE: Final = 60  # letters shown before the first asked word

_WORD = re.compile(r"[^\W_]+")
_LANGUAGE: Final[ColumnElement[Any]] = literal_column("'pg_catalog.indonesian'::regconfig")
_TITLE: Final[ColumnElement[Any]] = literal_column("""'{a}'::"char"[]""")
_HEADING: Final[ColumnElement[Any]] = literal_column("""'{b}'::"char"[]""")
_TITLE_AND_HEADING: Final[ColumnElement[Any]] = literal_column("""'{a,b}'::"char"[]""")
_OWN: Final[ColumnElement[Any]] = literal_column("""'{b,d}'::"char"[]""")  # the section without the title

# PostgreSQL has a stemmer for Indonesian and no list of the small words.
_SMALL: Final = (
    "ada adalah agar akan anda antara apa apakah atau bagaimana bagi bahwa banyak beberapa belum berapa bila "
    "bisa boleh buat buatkan dalam dan dapat dari dengan di dia hanya harus hingga ia ini itu jadi jangan "
    "jika juga kalau kami kamu kapan karena kata ke kenapa kepada kita lagi lah lain lalu lebih maka mana "
    "masih mengapa mereka mohon namun nya oleh pada para per perlu pun sampai sangat satu saya sebagai "
    "sebuah secara sedang semua seperti serta setelah setiap si siapa sudah supaya tak tapi telah tentang "
    "tersebut tetapi tiap tidak tolong untuk yaitu yang"
)
SMALL_WORDS: Final = frozenset(_SMALL.split())


@dataclass(frozen=True)
class Found:
    """The best part of a document in force."""

    document_id: uuid.UUID
    version_id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: str
    title: str
    number: int
    effective_from: date
    heading: str
    text: str
    words: int  # how many of the asked words it has; words with the same stem are one
    asked: int  # out of how many
    in_title: int  # how many of them stand in its title or heading


@dataclass(frozen=True)
class Part:
    """A section that has a word of a task. ``*_worth``: the words that stand there, each worth one divided by
    the number of documents that have it."""

    id: uuid.UUID
    document_id: uuid.UUID
    position: int
    title: str
    heading: str
    length: int
    title_worth: float
    heading_worth: float
    own_worth: float  # in its heading or its text
    own_words: int


def words_of(asked: str) -> list[str]:
    found = dict.fromkeys(word.casefold() for word in _WORD.findall(asked))
    asked_for = [word for word in found if word not in SMALL_WORDS and (len(word) > 1 or word.isdigit())]
    return asked_for[:WORDS_MAX]


def typed_words(asked: str) -> list[str]:
    """What a person typed into a search box: also small words, when there is nothing else in it ("tentang
    kami")."""
    return (
        words_of(asked) or list(dict.fromkeys(word.casefold() for word in _WORD.findall(asked)))[:WORDS_MAX]
    )


def excerpt_of(text: str, words: Sequence[str]) -> str:
    """A piece of the part around the first asked word that stands in it, as written. PostgreSQL's
    ``ts_headline`` drops what looks like a tag, so it is not used."""
    line = " ".join(text.split())
    if len(line) <= EXCERPT_MAX:
        return line
    lower = line.lower()
    places = [lower.find(word[: max(4, len(word) - 3)]) for word in words]
    first = min((place for place in places if place >= 0), default=0)
    start = 0 if first <= _BEFORE else line.rfind(" ", 0, first - _BEFORE + 1) + 1
    end = len(line) if len(line) - start <= EXCERPT_MAX else line.rfind(" ", start, start + EXCERPT_MAX)
    end = end if end > start else start + EXCERPT_MAX
    return ("\u2026 " if start else "") + line[start:end] + (" \u2026" if end < len(line) else "")


def _asked(terms: Sequence[str]) -> CTE:
    """One search for each word; words with the same stem are one."""
    given = func.unnest(cast(terms, ARRAY(Text))).table_valued("term").render_derived()
    return select(func.to_tsquery(_LANGUAGE, given.c.term).label("query")).distinct().cte("asked")


async def fitting_parts(
    session: AsyncSession, words: Sequence[str], where: ColumnElement[bool], *, today: date
) -> list[Part]:
    """Every section in force that has one of ``words``, also only in the title of its document."""
    if not words:
        return []
    asked, searched = _asked(words), KnowledgeSection.search

    def stands_in(weights: ColumnElement[Any]) -> ColumnElement[bool]:
        return func.ts_filter(searched, weights).op("@@", return_type=Boolean)(asked.c.query)

    hit = (
        select(
            KnowledgeSection.id,
            KnowledgeSection.document_id,
            asked.c.query,
            stands_in(_TITLE).label("in_title"),
            stands_in(_HEADING).label("in_heading"),
            stands_in(_OWN).label("in_own"),
        )
        .join(asked, searched.op("@@")(asked.c.query))
        .where(where, KnowledgeSection.version_id.in_(in_force(today)))
        .cte("hit")
    )
    rarity = (
        select(hit.c.query, (1.0 / func.count(distinct(hit.c.document_id))).label("worth"))
        .group_by(hit.c.query)
        .cte("rarity")
    )

    def worth(place: ColumnElement[bool]) -> ColumnElement[float]:
        return cast(func.coalesce(func.sum(rarity.c.worth).filter(place), 0), Double)

    rows = await session.execute(
        select(
            KnowledgeSection.id,
            KnowledgeSection.document_id,
            KnowledgeSection.position,
            KnowledgeSection.title,
            KnowledgeSection.heading,
            func.length(KnowledgeSection.text),
            worth(hit.c.in_title),
            worth(hit.c.in_heading),
            worth(hit.c.in_own),
            func.count().filter(hit.c.in_own),
        )
        .join(hit, hit.c.id == KnowledgeSection.id)
        .join(rarity, rarity.c.query == hit.c.query)
        .group_by(KnowledgeSection.id)
    )
    return [Part(*row) for row in rows.all()]


async def best_parts(
    session: AsyncSession,
    words: Sequence[str],
    where: ColumnElement[bool],
    *,
    today: date,
    beginnings: bool = False,
    limit: int = FOUND_MAX,
) -> list[Found]:
    """The parts that have the most of ``words``, one of each document. ``beginnings``: a word may be the
    beginning of one in the text. ``where`` narrows the documents to those the reader may see."""
    if not words:
        return []
    terms = [f"{word}:*" if beginnings and len(word) >= PREFIX_FROM else word for word in words]
    asked = _asked(terms)
    query = func.to_tsquery(_LANGUAGE, " | ".join(terms))
    searched = KnowledgeSection.search
    has_word = searched.op("@@")(asked.c.query)
    in_title = func.ts_filter(searched, _TITLE_AND_HEADING).op("@@")(asked.c.query)
    hits = select(func.count()).select_from(asked).where(has_word).scalar_subquery()
    title_hits = select(func.count()).select_from(asked).where(in_title).scalar_subquery()
    rank = func.ts_rank(searched, query)
    parts = (
        select(
            KnowledgeSection.id,
            hits.label("hits"),
            title_hits.label("title_hits"),
            rank.label("rank"),
            func.row_number()
            .over(
                partition_by=KnowledgeSection.document_id,
                order_by=(hits.desc(), rank.desc(), KnowledgeSection.position),
            )
            .label("place"),
        )
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeSection.document_id)
        .where(
            where,
            searched.op("@@")(query),
            KnowledgeSection.version_id.in_(in_force(today)),
        )
        .subquery("parts")
    )
    rows = await session.execute(
        select(
            KnowledgeSection.document_id,
            KnowledgeSection.version_id,
            KnowledgeSection.business_unit_id,
            KnowledgeDocument.kind,
            KnowledgeSection.title,
            KnowledgeVersion.version_number,
            KnowledgeVersion.effective_from,
            KnowledgeSection.heading,
            KnowledgeSection.text,
            parts.c.hits,
            select(func.count()).select_from(asked).scalar_subquery(),
            parts.c.title_hits,
        )
        .join(parts, parts.c.id == KnowledgeSection.id)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeSection.document_id)
        .join(KnowledgeVersion, KnowledgeVersion.id == KnowledgeSection.version_id)
        .where(column("place") == 1)
        .order_by(
            parts.c.hits.desc(), parts.c.rank.desc(), KnowledgeSection.title, KnowledgeSection.document_id
        )
        .limit(limit)
    )
    return [Found(*row) for row in rows.all()]


class KnowledgeSearch:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def find(
        self,
        uow: UnitOfWork,
        principal: Principal,
        asked: str,
        *,
        business_unit_id: uuid.UUID | None = None,
        company: bool = False,
        limit: int = FOUND_MAX,
    ) -> list[Found]:
        units = await self._authorizer.units_for(
            principal, Permission.KNOWLEDGE_READ, business_unit_id, action="knowledge.search"
        )
        unit = KnowledgeSection.business_unit_id
        where: ColumnElement[bool]
        if company:
            where = unit.is_(None)
        elif business_unit_id is not None:
            where = unit == business_unit_id
        else:
            where = of_units(unit, units)
        return await best_parts(
            uow.session,
            typed_words(asked),
            where,
            today=jakarta_today(self._clock),
            beginnings=True,
            limit=limit,
        )
