"""Publishing by hand (docs/phase-7/DESIGN.md section 5.8, way A; docs/phase-8/DESIGN.md section 5).

* A person with ``stock.edit`` asks to publish one video of the library with one text on one account. The
  request names the file they watched (``FILE_CHANGED``); the gate lists what stands in the way
  (``PUBLISHING_BLOCKED``). One open request per file, platform and account. A post of the calendar is asked
  for by ``post_requests``; everything after that is here, for both.
* Another person with ``social.publications.approve`` and a fresh second factor approves the payload hash
  their screen showed. The gate and the AI label are read again. The global Owner may approve their own
  request; that is written down.
* Whoever uploads it gets a link to exactly the approved files, and records the address of the post. The
  server never opens that address, and holds no account and no token.
* Every move locks the row and writes a transition and an audit event in the same transaction. Audit
  events and notifications carry ids and codes, never the text, the account or the address."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    PermissionDenied,
    StepUpRequired,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash as canonical_hash
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.assets.media_urls import MediaUrlService, UrlPurpose, full_resolution_permission
from app.domains.assets.views import SignedUrl, current_version, visible_asset
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.publishing import text
from app.domains.publishing.asking import (
    RESOURCE,
    Asked,
    add_transition,
    answered_before,
    blocked,
    cleaned,
    file_changed,
    payload_of,
    publication_event,
    publication_link,
    require_key,
    write_request,
)
from app.domains.publishing.files import (
    COPY_TYPE,
    OutFile,
    all_blocks,
    any_ai,
    blocks_of,
    files_of,
    lock_assets,
    needs_copies,
    price_blocks,
)
from app.domains.publishing.gate import PublishBlock, publish_blocks, publish_facts
from app.domains.publishing.platforms import SocialPlatform, clean_post_url
from app.domains.publishing.status import OPEN, PublicationStatus, Visibility, require_move
from app.domains.publishing.units import (
    changeable_row,
    readable_units,
    require_in_unit,
    rules_of,
    visible_row,
)
from app.domains.publishing.views import (
    PublicationDetail,
    PublicationPage,
    PublishCheck,
    publication_detail,
    publication_views,
    published_of,
    same_account,
    version_behind,
    with_asset,
)
from app.domains.stock.rights import derived_ai
from app.domains.stock.text import clean_note
from app.domains.stock.units import require_stock_unit
from app.infrastructure.models import Asset, Publication

log = get_logger(__name__)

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
class HandedOut:
    signed: SignedUrl
    filename: str


def _note(value: str | None, field: str, *, required: bool = False) -> str | None:
    note = cleaned(field, lambda: clean_note(value, max_length=NOTE_MAX))
    if note is None and required:
        raise ValidationFailed(field_errors=[FieldError(field=field, code="EMPTY")])
    return note


def _open_exists() -> Conflict:
    return Conflict(
        "This video already waits for this account: finish or withdraw that request first.",
        code="PUBLICATION_OPEN_EXISTS",
    )


def _filename(publication: Publication, file: OutFile, many: bool) -> str:
    extension = "jpg" if file.is_photo else file.version.extension
    number = f"_{file.position}" if many else ""
    return f"publikasi_{publication.platform_key}_{publication.id.hex[:8]}{number}.{extension}"


async def _open_request(session: AsyncSession, version_id: uuid.UUID, new: NewPublication) -> bool:
    found = await session.scalar(
        select(Publication.id).where(
            Publication.asset_version_id == version_id,
            Publication.social_post_id.is_(None),
            Publication.platform_key == new.platform.value,
            same_account(new.account_name),
            Publication.status.in_([status.value for status in OPEN]),
        )
    )
    return found is not None


async def _blocks(session: AsyncSession, publication: Publication, files: Sequence[OutFile]) -> None:
    """Raises what stands in the way of the whole publication, whichever of its files it is."""
    per_file = [await blocks_of(session, file, needs_copy=needs_copies(publication)) for file in files]
    found = all_blocks(per_file, *await price_blocks(session, publication))
    if found:
        raise blocked(found)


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
        require_key(idempotency_key)
        session = uow.session
        # The lock lets the requests of one asset, and a decision on its rights, happen one at a time.
        asset = await self._asset(session, principal, asked.asset_id, "publication.request", lock=True)
        new = _clean(asked)
        fingerprint = new.fingerprint()
        replay = await answered_before(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        version = await current_version(session, asset)
        blocks = publish_blocks(await publish_facts(session, asset, version))
        if blocks or version is None:
            raise blocked(blocks or [PublishBlock.FILE_NOT_READY])
        if version.id != new.asset_version_id:
            raise file_changed()
        if await _open_request(session, version.id, new):
            raise _open_exists()
        return await write_request(
            uow,
            principal,
            Asked(
                business_unit_id=asset.business_unit_id,
                title=asset.title,
                files=[OutFile(1, asset, version, None)],
                platform=new.platform,
                account_name=new.account_name,
                caption=new.caption,
                hashtags=new.hashtags,
                visibility=new.visibility,
            ),
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
            now=self._clock.now(),
        )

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
        files = (await files_of(session, [publication]))[publication.id]
        await lock_assets(session, [file.asset.id for file in files])
        files = (await files_of(session, [publication]))[publication.id]
        digest = payload_of(publication, files).digest()
        if payload_hash != digest or digest != publication.payload_hash:
            raise Conflict("What you read is not what is stored. Reload it.", code="PAYLOAD_CHANGED")
        await _blocks(session, publication, files)
        if await any_ai(session, files) != publication.ai_label:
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
            publication_event(
                principal,
                publication,
                "publication.approved",
                payload_hash=digest,
                step_up=True,
                own_request=own,
            )
        )
        return await self._answer(session, principal, publication, "Publikasi disetujui", now)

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
        uow.record(publication_event(principal, publication, "publication.declined"))
        return await self._answer(session, principal, publication, "Publikasi ditolak", now)

    async def withdraw(
        self, uow: UnitOfWork, principal: Principal, publication_id: uuid.UUID, *, reason: str | None
    ) -> PublicationDetail:
        note = _note(reason, "reason")
        session = uow.session
        publication = await self._changeable(session, principal, publication_id, None, "publication.withdraw")
        before = publication.status
        now = self._clock.now()
        self._move(session, principal, publication, PublicationStatus.WITHDRAWN, now, note)
        await session.flush()
        uow.record(publication_event(principal, publication, "publication.withdrawn", status_from=before))
        return await self._answer(session, principal, publication, "Publikasi dibatalkan", now)

    # ------------------------------------------------------------------ uploading by hand
    async def file_url(
        self,
        uow: UnitOfWork,
        principal: Principal,
        publication_id: uuid.UUID,
        purpose: UrlPurpose,
        position: int = 1,
    ) -> HandedOut:
        """One of the very files of this publication. To watch: at any time, for who may change it, approve it
        or open the file in the library. To upload: for who may change it, once it is approved and while
        nothing stands in the way of any of its files. What a post carries is handed out as its copy only,
        also to watch: a browser that plays a file has it."""
        action = "publication.file_url"
        session = uow.session
        publication = await self._visible(session, principal, publication_id, action)
        files = (await files_of(session, [publication]))[publication.id]
        file = next((file for file in files if file.position == position), None)
        if file is None:
            raise NotFound()
        may = [(await rules_of(session, publication.business_unit_id)).edit]
        if purpose is UrlPurpose.PLAY:
            may += [Permission.SOCIAL_PUBLICATIONS_APPROVE, full_resolution_permission(file.asset)]
        await require_in_unit(
            principal,
            publication,
            *may,
            resource_type=RESOURCE,
            authorizer=self._authorizer,
            action=action,
        )
        if purpose is not UrlPurpose.PLAY:
            if publication.status not in _HANDED_OUT:
                raise Conflict("Only an approved publication has a file to upload.", code="NOT_APPROVED")
            await _blocks(session, publication, files)
        if publication.social_post_id is not None and file.copy is None:
            # Asked for before videos had copies.
            raise blocked([PublishBlock.COPY_NOT_READY])
        key = file.version.storage_key if file.copy is None else file.copy.storage_key
        if key is None or file.version.scan_status != "CLEAN" or (file.is_photo and file.copy is None):
            raise blocked([PublishBlock.FILE_NOT_READY])
        name = _filename(publication, file, len(files) > 1)
        signed = await self._media_urls.publication_url(
            principal,
            key=key,
            content_type=COPY_TYPE if file.is_photo else file.version.mime_type,
            purpose=purpose,
            filename=name,
        )
        uow.record(
            publication_event(
                principal,
                publication,
                "publication.file_url_issued",
                purpose=purpose.value,
                position=position,
                version_id=str(file.version.id),
            )
        )
        return HandedOut(signed=signed, filename=name)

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
        publication = await self._changeable(session, principal, publication_id, None, "publication.record")
        platform = SocialPlatform(publication.platform_key)
        address = cleaned("post_url", lambda: clean_post_url(platform, post_url))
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
            publication_event(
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
        publication = await self._changeable(session, principal, publication_id, None, "publication.record")
        if publication.status == PublicationStatus.REMOVED:
            return await publication_detail(session, publication, replayed=True)
        self._move(session, principal, publication, PublicationStatus.REMOVED, self._clock.now(), cleaned)
        await session.flush()
        uow.record(
            publication_event(principal, publication, "publication.recorded", status_to=publication.status)
        )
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
        units = await readable_units(
            uow.session, principal, business_unit_id, authorizer=self._authorizer, action="publication.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(Publication).where(Publication.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(Publication.status == status.value)
        if asset_id is not None:
            statement = statement.where(with_asset(asset_id))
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
        return await visible_row(
            session, principal, Publication, publication_id, authorizer=self._authorizer, action=action
        )

    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        publication_id: uuid.UUID,
        permission: Permission | None,
        action: str,
    ) -> Publication:
        """``permission`` None: the edit permission of its unit."""
        return await changeable_row(
            session,
            principal,
            Publication,
            publication_id,
            permission,
            resource_type=RESOURCE,
            authorizer=self._authorizer,
            action=action,
        )

    async def _answer(
        self,
        session: AsyncSession,
        principal: Principal,
        publication: Publication,
        title: str,
        now: datetime,
    ) -> PublicationDetail:
        """Tells who asked and who approved it, except the person who does this."""
        detail = await publication_detail(session, publication)
        concerned = {publication.requested_by, publication.approved_by} - {principal.user_id, None}
        await notify(
            session,
            business_unit_id=publication.business_unit_id,
            recipients=[person for person in concerned if person is not None],
            kind=NotificationKind.PUBLICATION_UPDATE,
            title=f"{title}: {detail.view.title}",
            body=None,
            link_path=publication_link(publication.id),
            now=now,
        )
        return detail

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
        add_transition(session, principal, publication, current, now, note)


def _clean(new: NewPublication) -> NewPublication:
    caption = cleaned("caption", lambda: text.clean_caption(new.caption))
    hashtags = tuple(cleaned("hashtags", lambda: text.clean_hashtags(new.hashtags)))
    cleaned("caption", lambda: text.check_length(caption, hashtags))
    return NewPublication(
        asset_id=new.asset_id,
        asset_version_id=new.asset_version_id,
        platform=new.platform,
        account_name=cleaned("account_name", lambda: text.clean_account(new.account_name)),
        caption=caption,
        hashtags=hashtags,
        visibility=new.visibility,
    )
