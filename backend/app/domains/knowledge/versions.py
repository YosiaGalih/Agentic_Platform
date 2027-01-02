"""Versions of a document: their states, and which one is in force on a day.

In force is not stored. It is the approved version with the highest number whose day has come. A later version
that starts sooner takes the place of the one before it, also when that one was still to come."""

from __future__ import annotations

import enum
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import distinct_on

from app.domains.publishing.views import Person
from app.infrastructure.models import KnowledgeDocument, KnowledgeVersion


class DocumentKind(enum.StrEnum):
    SOP = "SOP"
    MEREK = "MEREK"
    PRODUK = "PRODUK"
    EKSPOR_VIDEO = "EKSPOR_VIDEO"
    MARKETPLACE = "MARKETPLACE"
    LAYANAN = "LAYANAN"


class VersionStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    WAITING = "WAITING"
    APPROVED = "APPROVED"
    DISCARDED = "DISCARDED"


class Standing(enum.StrEnum):
    """What a version is worth today."""

    DRAFT = "DRAFT"
    WAITING = "WAITING"
    UPCOMING = "UPCOMING"
    IN_FORCE = "IN_FORCE"
    REPLACED = "REPLACED"
    RETIRED = "RETIRED"
    DISCARDED = "DISCARDED"


OPEN = frozenset({VersionStatus.DRAFT.value, VersionStatus.WAITING.value})


def standings(
    versions: Iterable[KnowledgeVersion], *, today: date, retired: bool
) -> dict[uuid.UUID, Standing]:
    found: dict[uuid.UUID, Standing] = {}
    soonest: date | None = None  # of the versions with a higher number
    for version in sorted(versions, key=lambda one: one.version_number, reverse=True):
        if version.status != VersionStatus.APPROVED:
            found[version.id] = Standing(version.status)
            continue
        if retired:
            found[version.id] = Standing.RETIRED
        elif soonest is not None and soonest <= max(version.effective_from, today):
            found[version.id] = Standing.REPLACED
        else:
            found[version.id] = Standing.IN_FORCE if version.effective_from <= today else Standing.UPCOMING
        soonest = version.effective_from if soonest is None else min(soonest, version.effective_from)
    return found


def shown_of(
    versions: Sequence[KnowledgeVersion], standing: Mapping[uuid.UUID, Standing]
) -> KnowledgeVersion | None:
    """What the document says: the version in force, else the one that comes next, else the last of a document
    out of use."""
    for wanted in (Standing.IN_FORCE, Standing.UPCOMING, Standing.RETIRED):
        fitting = [version for version in versions if standing[version.id] is wanted]
        if fitting:
            if wanted is Standing.UPCOMING:
                return min(fitting, key=lambda one: one.effective_from)
            return max(fitting, key=lambda one: one.version_number)
    return None


def in_force(today: date) -> Select[uuid.UUID]:
    """The version in force of every document in use, one each."""
    return (
        select(KnowledgeVersion.id)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeVersion.document_id)
        .where(
            KnowledgeVersion.status == VersionStatus.APPROVED.value,
            KnowledgeVersion.effective_from <= today,
            KnowledgeDocument.retired_at.is_(None),
        )
        .ext(distinct_on(KnowledgeVersion.document_id))
        .order_by(KnowledgeVersion.document_id, KnowledgeVersion.version_number.desc())
    )


@dataclass(frozen=True)
class Signed:
    by: Person
    at: datetime


@dataclass(frozen=True)
class Returned(Signed):
    reason: str


@dataclass(frozen=True)
class Decided(Signed):
    own_request: bool


@dataclass(frozen=True)
class VersionView:
    id: uuid.UUID
    number: int
    standing: Standing
    title: str
    source: str | None
    effective_from: date
    revision: int
    written: Signed  # the last time
    writers: Sequence[Person]  # everybody who wrote in it, the first one first
    submitted: Signed | None
    returned: Returned | None
    decided: Decided | None


def hands_in(version: KnowledgeVersion) -> set[uuid.UUID]:
    """Whose text it is: everybody who wrote in it, and who sent it in."""
    return {*version.writers, *(() if version.submitted_by is None else (version.submitted_by,))}


def people_in(version: KnowledgeVersion) -> set[uuid.UUID]:
    named = (*version.writers, version.submitted_by, version.returned_by, version.decided_by)
    return {one for one in named if one is not None}


def view_of(version: KnowledgeVersion, standing: Standing, names: Mapping[uuid.UUID, str]) -> VersionView:
    def person(who: uuid.UUID) -> Person:
        return Person(who, names.get(who, "?"))

    submitted = returned = decided = None
    if version.submitted_by is not None and version.submitted_at is not None:
        submitted = Signed(person(version.submitted_by), version.submitted_at)
    if version.returned_by is not None and version.returned_at is not None:
        returned = Returned(person(version.returned_by), version.returned_at, version.returned_reason or "")
    if version.decided_by is not None and version.decided_at is not None:
        decided = Decided(person(version.decided_by), version.decided_at, bool(version.own_request))
    return VersionView(
        id=version.id,
        number=version.version_number,
        standing=standing,
        title=version.title,
        source=version.source,
        effective_from=version.effective_from,
        revision=version.revision,
        written=Signed(person(version.written_by), version.written_at),
        writers=[person(who) for who in version.writers],
        submitted=submitted,
        returned=returned,
        decided=decided,
    )
