"""Who is told that a document waits, and what was decided. A notice names the title and never the text or the
reason; it belongs to a unit, so a document for every unit has none: the Owner finds it on the first page of
the Knowledge Base."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.notifications import NotificationKind, notify
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Actor, Principal
from app.domains.identity.sessions import active_business_unit_ids, load_grants_of_active_users
from app.domains.knowledge.versions import hands_in
from app.infrastructure.models import KnowledgeVersion


async def _deciders(session: AsyncSession, version: KnowledgeVersion, unit: uuid.UUID) -> set[uuid.UUID]:
    """Who could approve it: nobody who wrote it or sent it in, the Owner excepted."""
    units, found = await active_business_unit_ids(session), set()
    for user_id, grants in (await load_grants_of_active_users(session)).items():
        person = Actor(user_id, grants, units)
        if user_id in hands_in(version) and not person.holds_global_role(RoleCode.OWNER):
            continue
        if person.can_in_business_unit(Permission.KNOWLEDGE_APPROVE, unit):
            found.add(user_id)
    return found


async def _tell(
    session: AsyncSession,
    version: KnowledgeVersion,
    people: set[uuid.UUID],
    title: str,
    now: datetime,
) -> None:
    if version.business_unit_id is None:
        return
    await notify(
        session,
        business_unit_id=version.business_unit_id,
        recipients=people,
        kind=NotificationKind.KNOWLEDGE_UPDATE,
        title=f"{title}: {version.title}",
        body=None,
        link_path=f"/knowledge/{version.document_id}",
        now=now,
    )


async def tell_waiting(
    session: AsyncSession, principal: Principal, version: KnowledgeVersion, now: datetime
) -> None:
    if version.business_unit_id is None:
        return
    people = await _deciders(session, version, version.business_unit_id) - {principal.user_id}
    await _tell(session, version, people, "Dokumen menunggu persetujuan", now)


async def tell_decided(
    session: AsyncSession,
    principal: Principal,
    version: KnowledgeVersion,
    people: set[uuid.UUID],
    now: datetime,
) -> None:
    approved = version.decided_by is not None
    title = "Dokumen disetujui" if approved else "Draf dokumen dikembalikan"
    await _tell(session, version, people - {principal.user_id}, title, now)
