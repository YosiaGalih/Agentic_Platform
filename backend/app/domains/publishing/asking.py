"""Writing a request down: what the two ways of asking (one video from its page, a post of the calendar) and
the decisions have in common. Audit events and notifications carry ids and codes, and the title for the people
who may open it; never the text, the account or the address."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Actor, Principal
from app.domains.identity.sessions import active_business_unit_ids, load_grants_of_active_users
from app.domains.publishing import prices
from app.domains.publishing.files import OutFile, any_ai
from app.domains.publishing.gate import PublishBlock
from app.domains.publishing.platforms import PLATFORMS, SocialPlatform
from app.domains.publishing.status import Payload, PostPayload, PublicationStatus, Visibility
from app.domains.publishing.views import PublicationDetail, publication_detail
from app.domains.stock.text import TextRejected
from app.infrastructure.models import Publication, PublicationFile, PublicationTransition

RESOURCE: Final = "publication"


@dataclass(frozen=True)
class Asked:
    """Everything one request says, checked by whoever took it."""

    business_unit_id: uuid.UUID
    title: str
    files: Sequence[OutFile]
    platform: SocialPlatform
    account_name: str
    caption: str
    hashtags: Sequence[str]
    visibility: Visibility
    social_post_id: uuid.UUID | None = None
    prices: Mapping[str, Decimal] = field(default_factory=dict)
    people_confirmed: bool = False


def publication_link(publication_id: uuid.UUID) -> str:
    return f"/publications/{publication_id}"


def cleaned[T](field_name: str, clean: Callable[[], T]) -> T:
    try:
        return clean()
    except TextRejected as refused:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code=refused.code)]) from None


def blocked(blocks: Sequence[PublishBlock]) -> Conflict:
    return Conflict(
        "This may not be published now.",
        code="PUBLISHING_BLOCKED",
        field_errors=[FieldError(field="publication", code=block.value) for block in blocks],
    )


def file_changed() -> Conflict:
    return Conflict("The file changed since: look at it and ask again.", code="FILE_CHANGED")


def require_key(idempotency_key: str) -> None:
    if not IDEMPOTENCY_KEY.match(idempotency_key):
        raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])


def payload_of(publication: Publication, files: Sequence[OutFile]) -> Payload:
    """What an approval covers, read from what is stored now."""
    post = None
    if publication.social_post_id is not None:
        post = PostPayload(
            publication.social_post_id,
            files=tuple(file.hashes for file in files),
            prices=tuple(prices.read(publication.prices).items()),
        )
    return Payload(
        publication_id=publication.id,
        platform=SocialPlatform(publication.platform_key),
        account_name=publication.account_name,
        caption=publication.caption,
        hashtags=tuple(publication.hashtags),
        visibility=Visibility(publication.visibility),
        ai_label=publication.ai_label,
        asset_version_id=publication.asset_version_id,
        file_sha256=files[0].version.sha256,
        post=post,
    )


def publication_event(
    principal: Principal, publication: Publication, action: str, **metadata: Any
) -> AuditEvent:
    post = publication.social_post_id
    return AuditEvent(
        action=action,
        resource_type=RESOURCE,
        resource_id=str(publication.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=publication.business_unit_id,
        metadata={
            "asset_id": str(publication.asset_id),
            "platform": publication.platform_key,
            **({} if post is None else {"social_post_id": str(post)}),
            **metadata,
        },
    )


async def approvers(session: AsyncSession, publication: Publication) -> set[uuid.UUID]:
    """Who could approve it (the second factor is asked for then)."""
    units = await active_business_unit_ids(session)
    found = set()
    for user_id, grants in (await load_grants_of_active_users(session)).items():
        person = Actor(user_id, grants, units)
        if user_id == publication.requested_by and not person.holds_global_role(RoleCode.OWNER):
            continue
        if person.can_in_business_unit(Permission.SOCIAL_PUBLICATIONS_APPROVE, publication.business_unit_id):
            found.add(user_id)
    return found


def add_transition(
    session: AsyncSession,
    principal: Principal,
    publication: Publication,
    before: PublicationStatus | None,
    now: datetime,
    note: str | None = None,
) -> None:
    session.add(
        PublicationTransition(
            id=uuid.uuid4(),
            business_unit_id=publication.business_unit_id,
            publication_id=publication.id,
            from_status=None if before is None else before.value,
            to_status=publication.status,
            actor_id=principal.user_id,
            note=note,
            post_url=publication.post_url if publication.status == PublicationStatus.PUBLISHED else None,
            created_at=now,
        )
    )


async def answered_before(
    session: AsyncSession, principal: Principal, key: str, fingerprint: str
) -> PublicationDetail | None:
    """What the same key was answered the first time."""
    existing = (
        await session.execute(
            select(Publication)
            .where(Publication.requested_by == principal.user_id, Publication.idempotency_key == key)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if existing is None:
        return None
    if existing.request_fingerprint != fingerprint:
        raise Conflict("This Idempotency-Key was used for another request.", code="IDEMPOTENCY_KEY_REUSED")
    return await publication_detail(session, existing, replayed=True)


async def write_request(
    uow: UnitOfWork,
    principal: Principal,
    asked: Asked,
    *,
    idempotency_key: str,
    fingerprint: str,
    now: datetime,
) -> PublicationDetail:
    """The request with its files, its first step, its audit event and the news for who may approve it."""
    session = uow.session
    first = asked.files[0]
    publication = Publication(
        id=uuid.uuid4(),
        business_unit_id=asked.business_unit_id,
        social_post_id=asked.social_post_id,
        asset_id=first.asset.id,
        asset_version_id=first.version.id,
        file_sha256=first.version.sha256,
        platform_key=asked.platform.value,
        account_name=asked.account_name,
        caption=asked.caption,
        hashtags=list(asked.hashtags),
        visibility=asked.visibility.value,
        ai_label=await any_ai(session, asked.files),
        prices=prices.stored(asked.prices),
        people_confirmed=asked.people_confirmed,
        payload_hash="0" * 64,
        status=PublicationStatus.WAITING.value,
        requested_by=principal.user_id,
        approved_by=None,
        approved_at=None,
        step_up_at=None,
        published_at=None,
        post_url=None,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        created_at=now,
        updated_at=now,
        version=1,
    )
    publication.payload_hash = payload_of(publication, asked.files).digest()
    try:
        async with session.begin_nested():
            session.add(publication)
    except IntegrityError:
        # The same key was used for something else at the same moment.
        replay = await answered_before(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        raise
    session.add_all(
        PublicationFile(
            publication_id=publication.id,
            position=position,
            business_unit_id=asked.business_unit_id,
            asset_id=file.asset.id,
            asset_version_id=file.version.id,
            file_sha256=file.version.sha256,
            photo_copy_id=None if file.copy is None else file.copy.id,
            copy_sha256=None if file.copy is None else file.copy.sha256,
        )
        for position, file in enumerate(asked.files, start=1)
    )
    add_transition(session, principal, publication, None, now)
    await session.flush()
    uow.record(
        publication_event(
            principal,
            publication,
            "publication.requested",
            version_id=str(first.version.id),
            files=len(asked.files),
            ai_label=publication.ai_label,
            payload_hash=publication.payload_hash,
        )
    )
    await notify(
        session,
        business_unit_id=publication.business_unit_id,
        recipients=await approvers(session, publication),
        kind=NotificationKind.PUBLICATION_UPDATE,
        title=f"Publikasi menunggu persetujuan: {asked.title}",
        body=f"Untuk {PLATFORMS[asked.platform].name}. "
        + ("Lihat fotonya" if first.is_photo else "Tonton videonya")
        + " dan baca teksnya dulu.",
        link_path=publication_link(publication.id),
        now=now,
    )
    return await publication_detail(session, publication)
