"""Publishing a video by hand (docs/phase-7/DESIGN.md section 5.8, way A).

* A person with ``stock.edit`` asks to publish one video of the library with one text on one account. The
  request names the file they watched (``FILE_CHANGED``); the gate lists what stands in the way
  (``PUBLISHING_BLOCKED``). One open request per file, platform and account.
* Another person with ``social.publications.approve`` and a fresh second factor approves the payload hash
  their screen showed. The gate and the AI label are read again. The global Owner may approve their own
  request; that is written down.
* Whoever uploads it gets a link to exactly the approved file, and records the address of the post. The
  server never opens that address, and holds no account and no token.
* Every move locks the row and writes a transition and an audit event in the same transaction. Audit
  events and notifications carry ids and codes, never the text, the account or the address."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, PermissionDenied, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash as canonical_hash
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.assets.media_urls import MediaUrlService, UrlPurpose
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import SignedUrl, current_version, visible_asset
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Actor, Principal
from app.domains.identity.sessions import active_business_unit_ids, load_grants_of_active_users
from app.domains.publishing import text
from app.domains.publishing.gate import PublishBlock, publish_blocks, publish_facts
from app.domains.publishing.platforms import PLATFORMS, SocialPlatform, clean_post_url
from app.domains.publishing.status import OPEN, Payload, PublicationStatus, Visibility, require_move
from app.domains.publishing.views import (
    PublicationDetail,
    PublicationPage,
    PublishCheck,
    file_of,
    publication_detail,
    publication_views,
    published_of,
    same_account,
    version_behind,
)
from app.domains.stock.rights import derived_ai
from app.domains.stock.text import TextRejected, clean_note
from app.domains.stock.units import changeable_stock_row, require_stock_unit, visible_stock_row
from app.infrastructure.models import Asset, AssetVersion, Publication, PublicationTransition

log = get_logger(__name__)

RESOURCE: Final = "publication"
NOTE_MAX: Final = 500
MAX_PAGE_SIZE: Final = 100
_HANDED_OUT: Final = frozenset({PublicationStatus.APPROVED.value, PublicationStatus.PUBLISHED.value})


@dataclass(frozen=True)
class NewPublication:
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID
    platform: SocialPlatform
    account_name: str
    caption: str
    hashtags: tuple[str, ...]
    visibility: Visibility

    def fingerprint(self) -> str:
        return canonical_hash(
            {
                "asset_id": str(self.asset_id),
                "asset_version_id": str(self.asset_version_id),
                "platform": self.platform.value,
                "account_name": self.account_name,
                "caption": self.caption,
                "hashtags": list(self.hashtags),
                "visibility": self.visibility.value,
            }
        )


@dataclass(frozen=True)
class PublicationFile:
    signed: SignedUrl
    filename: str


def publication_link(publication_id: uuid.UUID) -> str:
    return f"/publications/{publication_id}"


def _cleaned[T](field: str, clean: Callable[[], T]) -> T:
    try:
        return clean()
    except TextRejected as refused:
        raise ValidationFailed(field_errors=[FieldError(field=field, code=refused.code)]) from None


def _note(value: str | None, field: str, *, required: bool = False) -> str | None:
    note = _cleaned(field, lambda: clean_note(value, max_length=NOTE_MAX))
    if note is None and required:
        raise ValidationFailed(field_errors=[FieldError(field=field, code="EMPTY")])
    return note


def _blocked(blocks: Sequence[PublishBlock]) -> Conflict:
    return Conflict(
        "This video may not be published now.",
        code="PUBLISHING_BLOCKED",
        field_errors=[FieldError(field="publication", code=block.value) for block in blocks],
    )


def _open_exists() -> Conflict:
    return Conflict(
        "This video already waits for this account: finish or withdraw that request first.",
        code="PUBLICATION_OPEN_EXISTS",
    )


def _payload(publication: Publication, file_sha256: str) -> Payload:
    return Payload(
        publication_id=publication.id,
        platform=SocialPlatform(publication.platform_key),
        account_name=publication.account_name,
        caption=publication.caption,
        hashtags=tuple(publication.hashtags),
        visibility=Visibility(publication.visibility),
        ai_label=publication.ai_label,
        asset_version_id=publication.asset_version_id,
        file_sha256=file_sha256,
    )


def _filename(publication: Publication, version: AssetVersion) -> str:
    return f"publikasi_{publication.platform_key}_{publication.id.hex[:8]}.{version.extension}"


def _event(principal: Principal, publication: Publication, action: str, **metadata: Any) -> AuditEvent:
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
            **metadata,
        },
    )


async def _approvers(session: AsyncSession, publication: Publication) -> set[uuid.UUID]:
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


async def _open_request(session: AsyncSession, version_id: uuid.UUID, new: NewPublication) -> bool:
    found = await session.scalar(
        select(Publication.id).where(
            Publication.asset_version_id == version_id,
            Publication.platform_key == new.platform.value,
            same_account(new.account_name),
            Publication.status.in_([status.value for status in OPEN]),
        )
    )
    return found is not None


class PublicationService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        media_urls: MediaUrlService,
        has_fresh_mfa: Callable[[Principal], bool],
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ asking
    async def check(self, uow: UnitOfWork, principal: Principal, asset_id: uuid.UUID) -> PublishCheck:
        """What stands in the way, before anyone writes a text."""
        session = uow.session
        asset = await self._asset(session, principal, asset_id, "publication.check", lock=False)
        version = await current_version(session, asset)
        return PublishCheck(
            asset_version_id=None if version is None else version.id,
            ai_label=version is not None and await derived_ai(session, version.id),
            blocks=publish_blocks(await publish_facts(session, asset, version)),
            caption_version_id=None if version is None else await version_behind(session, version),
            published=await published_of(session, asset.id),
        )

    async def request(
        self, uow: UnitOfWork, principal: Principal, asked: NewPublication, *, idempotency_key: str
    ) -> PublicationDetail:
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        session = uow.session
        # The lock lets the requests of one asset, and a decision on its rights, happen one at a time.
        asset = await self._asset(session, principal, asked.asset_id, "publication.request", lock=True)
        new = _clean(asked)
        fingerprint = new.fingerprint()
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        version = await current_version(session, asset)
        blocks = publish_blocks(await publish_facts(session, asset, version))
        if blocks or version is None:
            raise _blocked(blocks or [PublishBlock.FILE_NOT_READY])
        if version.id != new.asset_version_id:
            raise Conflict("The file changed since: watch it and ask again.", code="FILE_CHANGED")
        if await _open_request(session, version.id, new):
            raise _open_exists()
        now = self._clock.now()
        publication = Publication(
            id=uuid.uuid4(),
            business_unit_id=asset.business_unit_id,
            asset_id=asset.id,
            asset_version_id=version.id,
            file_sha256=version.sha256,
            platform_key=new.platform.value,
            account_name=new.account_name,
            caption=new.caption,
            hashtags=list(new.hashtags),
            visibility=new.visibility.value,
            ai_label=await derived_ai(session, version.id),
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
        publication.payload_hash = _payload(publication, version.sha256).digest()
        try:
            async with session.begin_nested():
                session.add(publication)
        except IntegrityError:
            # The same key was used for another asset at the same moment.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        self._transition(session, principal, publication, None, now)
        await session.flush()
        uow.record(
            _event(
                principal,
                publication,
                "publication.requested",
                version_id=str(version.id),
                ai_label=publication.ai_label,
                payload_hash=publication.payload_hash,
            )
        )
        await notify(
            session,
            business_unit_id=publication.business_unit_id,
            recipients=await _approvers(session, publication),
            kind=NotificationKind.PUBLICATION_UPDATE,
            title=f"Publikasi menunggu persetujuan: {asset.title}",
            body=f"Untuk {PLATFORMS[new.platform].name}. Tonton videonya dan baca teksnya dulu.",
            link_path=publication_link(publication.id),
            now=now,
        )
        return await publication_detail(session, publication)

    # ------------------------------------------------------------------ deciding
    async def approve(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, *, payload_hash: str
    ) -> PublicationDetail:
        action = "publication.approve"
        session = uow.session
        publication = await self._changeable(
            session, principal, publication_id, Permission.SOCIAL_PUBLICATIONS_APPROVE, action
        )
        # What no second factor can change is refused first.
        current = PublicationStatus(publication.status)
        require_move(current, PublicationStatus.APPROVED)
        own = publication.requested_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Another person approves your request.", code="SELF_APPROVAL"),
                business_unit_id=publication.business_unit_id,
                resource_type=RESOURCE,
                resource_id=str(publication.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        # Waits for a decision on the rights that is being made, and holds the next one back.
        await session.execute(
            select(Asset.id).where(Asset.id == publication.asset_id).with_for_update(key_share=True)
        )
        asset, version = await file_of(session, publication)
        digest = _payload(publication, version.sha256).digest()
        if payload_hash != digest or digest != publication.payload_hash:
            raise Conflict("What you read is not what is stored. Reload it.", code="PAYLOAD_CHANGED")
        blocks = publish_blocks(await publish_facts(session, asset, version))
        if blocks:
            raise _blocked(blocks)
        if await derived_ai(session, version.id) != publication.ai_label:
            raise Conflict(
                "Whether it needs the AI label changed: decline it, so it is asked for again.",
                code="FACTS_CHANGED",
            )
        now = self._clock.now()
        publication.approved_by = principal.user_id
        publication.approved_at = now
        publication.step_up_at = principal.session.auth_time
        self._move(session, principal, publication, PublicationStatus.APPROVED, now)
        await session.flush()
        uow.record(
            _event(
                principal,
                publication,
                "publication.approved",
                payload_hash=digest,
                step_up=True,
                own_request=own,
            )
        )
        await self._answer(session, principal, publication, asset, "Publikasi disetujui", now)
        return await publication_detail(session, publication)

    async def decline(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, *, reason: str
    ) -> PublicationDetail:
        note = _note(reason, "reason", required=True)
        session = uow.session
        publication = await self._changeable(
            session,
            principal,
            publication_id,
            Permission.SOCIAL_PUBLICATIONS_APPROVE,
            "publication.decline",
        )
        now = self._clock.now()
        self._move(session, principal, publication, PublicationStatus.DECLINED, now, note)
        await session.flush()
        uow.record(_event(principal, publication, "publication.declined"))
        asset, _ = await file_of(session, publication)
        await self._answer(session, principal, publication, asset, "Publikasi ditolak", now)
        return await publication_detail(session, publication)

    async def withdraw(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, *, reason: str | None
    ) -> PublicationDetail:
        note = _note(reason, "reason")
        session = uow.session
        publication = await self._changeable(
            session, principal, publication_id, Permission.STOCK_EDIT, "publication.withdraw"
        )
        before = publication.status
        now = self._clock.now()
        self._move(session, principal, publication, PublicationStatus.WITHDRAWN, now, note)
        await session.flush()
        uow.record(_event(principal, publication, "publication.withdrawn", status_from=before))
        asset, _ = await file_of(session, publication)
        await self._answer(session, principal, publication, asset, "Publikasi dibatalkan", now)
        return await publication_detail(session, publication)

    # ------------------------------------------------------------------ uploading by hand
    async def file_url(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, purpose: UrlPurpose
    ) -> PublicationFile:
        """The very file of this publication: to watch at any time, to upload once it is approved and while
        nothing stands in the way."""
        action = "publication.file_url"
        session = uow.session
        if purpose is UrlPurpose.PLAY:
            publication = await self._visible(session, principal, publication_id, action)
        else:
            publication = await self._changeable(
                session, principal, publication_id, Permission.STOCK_EDIT, action
            )
        asset, version = await file_of(session, publication)
        if purpose is not UrlPurpose.PLAY:
            if publication.status not in _HANDED_OUT:
                raise Conflict("Only an approved publication has a file to upload.", code="NOT_APPROVED")
            blocks = publish_blocks(await publish_facts(session, asset, version))
            if blocks:
                raise _blocked(blocks)
        name = _filename(publication, version)
        signed = await self._media_urls.issue(
            uow, principal, asset=asset, version=version, purpose=purpose, filename=name
        )
        uow.record(_event(principal, publication, "publication.file_url_issued", purpose=purpose.value))
        return PublicationFile(signed=signed, filename=name)

    async def published(
        self,
        uow: UnitOfWork,
        principal: Principal,
        publication_id: uuid.UUID,
        *,
        post_url: str,
        corrected: bool = False,
    ) -> PublicationDetail:
        """It is online at this address. Recorded also when a right went in between: then the page says that
        it has to be taken down. A wrong address is corrected only on purpose (``corrected``), so of two
        people who both uploaded it the second is told; the history keeps every address."""
        session = uow.session
        publication = await self._changeable(
            session, principal, publication_id, Permission.STOCK_EDIT, "publication.record"
        )
        platform = SocialPlatform(publication.platform_key)
        address = _cleaned("post_url", lambda: clean_post_url(platform, post_url))
        if publication.status == PublicationStatus.PUBLISHED and publication.post_url == address:
            return await publication_detail(session, publication, replayed=True)
        now = self._clock.now()
        try:
            async with session.begin_nested():
                require_move(
                    PublicationStatus(publication.status), PublicationStatus.PUBLISHED, corrected=corrected
                )
                publication.post_url = address
                publication.published_at = publication.published_at or now
                self._move(session, principal, publication, PublicationStatus.PUBLISHED, now)
                await session.flush()
        except IntegrityError:
            raise Conflict("This address belongs to another publication.", code="POST_URL_TAKEN") from None
        uow.record(
            _event(
                principal,
                publication,
                "publication.recorded",
                status_to=publication.status,
                corrected=corrected,
            )
        )
        return await publication_detail(session, publication)

    async def removed(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, *, note: str | None
    ) -> PublicationDetail:
        """A person took it down."""
        cleaned = _note(note, "note")
        session = uow.session
        publication = await self._changeable(
            session, principal, publication_id, Permission.STOCK_EDIT, "publication.record"
        )
        if publication.status == PublicationStatus.REMOVED:
            return await publication_detail(session, publication, replayed=True)
        self._move(session, principal, publication, PublicationStatus.REMOVED, self._clock.now(), cleaned)
        await session.flush()
        uow.record(_event(principal, publication, "publication.recorded", status_to=publication.status))
        return await publication_detail(session, publication)

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: PublicationStatus | None,
        asset_id: uuid.UUID | None,
        limit: int,
        cursor: str | None,
    ) -> PublicationPage:
        """The last change first."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="publication.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(Publication).where(Publication.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(Publication.status == status.value)
        if asset_id is not None:
            statement = statement.where(Publication.asset_id == asset_id)
        if cursor:
            statement = statement.where(
                tuple_(Publication.updated_at, Publication.id) < tuple_(*decode_cursor(cursor))
            )
        statement = statement.order_by(Publication.updated_at.desc(), Publication.id.desc())
        rows = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = rows[:limit]
        return PublicationPage(
            items=await publication_views(uow.session, page),
            next_cursor=encode_cursor(page[-1].updated_at, page[-1].id) if len(rows) > limit else None,
        )

    async def get(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID
    ) -> PublicationDetail:
        publication = await self._visible(uow.session, principal, publication_id, "publication.get")
        return await publication_detail(uow.session, publication)

    # ------------------------------------------------------------------ helpers
    async def _asset(
        self, session: AsyncSession, principal: Principal, asset_id: uuid.UUID, action: str, *, lock: bool
    ) -> Asset:
        """The asset of a person who may ask to publish it."""
        asset = await visible_asset(
            session, principal, asset_id, authorizer=self._authorizer, action=action, for_update=lock
        )
        if not principal.can_in_business_unit(Permission.STOCK_EDIT, asset.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.STOCK_EDIT,
                business_unit_id=asset.business_unit_id,
                resource_type="asset",
                resource_id=str(asset.id),
            )
        await require_stock_unit(session, asset.business_unit_id)
        return asset

    async def _visible(
        self, session: AsyncSession, principal: Principal, publication_id: uuid.UUID, action: str
    ) -> Publication:
        return await visible_stock_row(
            session,
            principal,
            Publication,
            publication_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        publication_id: uuid.UUID,
        permission: Permission,
        action: str,
    ) -> Publication:
        return await changeable_stock_row(
            session,
            principal,
            Publication,
            publication_id,
            permission,
            read=Permission.STOCK_READ,
            resource_type=RESOURCE,
            authorizer=self._authorizer,
            action=action,
        )

    async def _replay(
        self, session: AsyncSession, principal: Principal, key: str, fingerprint: str
    ) -> PublicationDetail | None:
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
            raise Conflict(
                "This Idempotency-Key was used for another request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        return await publication_detail(session, existing, replayed=True)

    async def _answer(
        self,
        session: AsyncSession,
        principal: Principal,
        publication: Publication,
        asset: Asset,
        title: str,
        now: datetime,
    ) -> None:
        """Tells who asked and who approved it, except the person who does this."""
        concerned = {publication.requested_by, publication.approved_by} - {principal.user_id, None}
        await notify(
            session,
            business_unit_id=publication.business_unit_id,
            recipients=[person for person in concerned if person is not None],
            kind=NotificationKind.PUBLICATION_UPDATE,
            title=f"{title}: {asset.title}",
            body=None,
            link_path=publication_link(publication.id),
            now=now,
        )

    def _move(
        self,
        session: AsyncSession,
        principal: Principal,
        publication: Publication,
        target: PublicationStatus,
        now: datetime,
        note: str | None = None,
    ) -> None:
        current = PublicationStatus(publication.status)
        require_move(current, target, corrected=current is target)
        publication.status = target.value
        publication.updated_at = now
        publication.version += 1
        self._transition(session, principal, publication, current, now, note)

    @staticmethod
    def _transition(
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


def _clean(new: NewPublication) -> NewPublication:
    caption = _cleaned("caption", lambda: text.clean_caption(new.caption))
    hashtags = tuple(_cleaned("hashtags", lambda: text.clean_hashtags(new.hashtags)))
    _cleaned("caption", lambda: text.check_length(caption, hashtags))
    return NewPublication(
        asset_id=new.asset_id,
        asset_version_id=new.asset_version_id,
        platform=new.platform,
        account_name=_cleaned("account_name", lambda: text.clean_account(new.account_name)),
        caption=caption,
        hashtags=hashtags,
        visibility=new.visibility,
    )
