"""Writing posts of the content calendar (docs/phase-8/DESIGN.md section 4).

* A post is a plan: who may edit in its unit writes it, changes it, copies it to another platform, puts it
  away and brings it back. Nothing here goes online; asking for that is ``publishing/post_requests.py``.
* Once it was sent, its content stays as it is until the request is declined or withdrawn; only the planned
  time may still move, until it is online, and the campaign it is counted with, always. The database refuses
  the same.
* Its files are chosen from the library: one video or up to ten photos, always the current file of each asset.
  Choosing one queues the copy that goes out; choosing it again after a failure queues a new one.
* Every change locks the post and names the version it was made from. Audit events carry ids and the names of
  the fields, never the text or the account."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.marketing.calendar import MAX_DAYS, PostList, PostPage, Week, page_of, week
from app.domains.marketing.drafted import idea_was_picked, post_was_discarded
from app.domains.marketing.fields import (
    COLUMNS,
    FILES,
    PLANNED_AHEAD,
    PLANNED_FROM,
    ChosenFile,
    check_text,
    chosen_files,
    clean_fields,
    require_campaign,
    require_product,
    usable_files,
)
from app.domains.marketing.views import PostDetail, post_detail
from app.domains.media.copy_requests import queue_copy
from app.domains.publishing.platforms import SocialPlatform
from app.domains.publishing.post_requests import POST_RESOURCE
from app.domains.publishing.status import FREEZING, OPEN, PublicationStatus, Visibility
from app.domains.publishing.units import (
    changeable_row,
    readable_units,
    require_writable_unit,
    visible_row,
)
from app.infrastructure.models import Campaign, Publication, SocialPost, SocialPostAsset


@dataclass(frozen=True)
class NewCopy:
    platform: SocialPlatform
    account_name: str | None


def _frozen() -> Conflict:
    return Conflict(
        "It was sent: withdraw the request first, or make a copy.",
        code="POST_IS_FROZEN",
    )


def _event(principal: Principal, post: SocialPost, action: str, **metadata: Any) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=POST_RESOURCE,
        resource_id=str(post.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=post.business_unit_id,
        metadata=metadata,
    )


class PostService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    # ------------------------------------------------------------------ reading
    async def week(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        first: date,
        last: date,
    ) -> Week:
        units = await readable_units(
            uow.session,
            principal,
            business_unit_id,
            authorizer=self._authorizer,
            action="marketing.calendar.read",
        )
        now = self._clock.now()
        if not PLANNED_FROM.date() <= first <= (now + PLANNED_AHEAD).date():
            raise ValidationFailed(field_errors=[FieldError(field="from", code="OUT_OF_RANGE")])
        if not 0 <= (last - first).days < MAX_DAYS:
            raise ValidationFailed(field_errors=[FieldError(field="to", code="OUT_OF_RANGE")])
        return await week(uow.session, units, first, last, now)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        which: PostList,
        limit: int,
        cursor: str | None,
    ) -> PostPage:
        units = await readable_units(
            uow.session,
            principal,
            business_unit_id,
            authorizer=self._authorizer,
            action="marketing.post.list",
        )
        return await page_of(uow.session, units, which, limit=limit, cursor=cursor, now=self._clock.now())

    async def get(self, uow: UnitOfWork, principal: Principal, post_id: uuid.UUID) -> PostDetail:
        post = await visible_row(
            uow.session,
            principal,
            SocialPost,
            post_id,
            authorizer=self._authorizer,
            action="marketing.post.get",
        )
        return await post_detail(uow.session, post, self._clock.now())

    # ------------------------------------------------------------------ writing
    async def create(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, fields: Mapping[str, Any]
    ) -> PostDetail:
        await require_writable_unit(
            uow.session,
            principal,
            business_unit_id,
            authorizer=self._authorizer,
            action="marketing.post.create",
        )
        now = self._clock.now()
        cleaned = clean_fields({name: value for name, value in fields.items() if name != FILES}, now)
        check_text(cleaned.get("caption", ""), cleaned.get("hashtags", []))
        if cleaned.get("product_id") is not None:
            await require_product(uow.session, business_unit_id, cleaned["product_id"])
        if cleaned.get("campaign_id") is not None:
            await require_campaign(uow.session, business_unit_id, cleaned["campaign_id"])
        files = await self._choose(uow.session, principal, business_unit_id, fields.get(FILES, []))
        return await self._add(
            uow, principal, business_unit_id, {COLUMNS[name]: cleaned[name] for name in cleaned}, files, now
        )

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        post_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> PostDetail:
        """Changes the fields that were sent, and no others."""
        session, now = uow.session, self._clock.now()
        if not changes:
            raise ValidationFailed(field_errors=[FieldError(field="body", code="no_changes")])
        if FILES in changes and changes[FILES] is None:
            raise ValidationFailed(field_errors=[FieldError(field=FILES, code="null_not_allowed")])
        post = await self._changeable(session, principal, post_id, expected_version, "marketing.post.update")
        if post.discarded_at is not None:
            raise Conflict("This post was discarded. Bring it back first.", code="POST_DISCARDED")
        live = await self._live(session, post)
        if live is not None:
            free = {"campaign_id"}  # a label of the plan
            if PublicationStatus(live.status) in OPEN and changes.get("planned_at") is not None:
                free.add("planned_at")
            if not set(changes) <= free:
                raise _frozen()
        cleaned = clean_fields({name: value for name, value in changes.items() if name != FILES}, now)
        if cleaned.get("status", post.status) == "IDEA" and post.status == "DRAFT":
            raise Conflict("A draft does not become an idea again.", code="POST_IS_A_DRAFT")
        check_text(cleaned.get("caption", post.caption), cleaned.get("hashtags", post.hashtags))
        if cleaned.get("product_id") not in (None, post.product_id):
            await require_product(session, post.business_unit_id, cleaned["product_id"])
        if cleaned.get("campaign_id") not in (None, post.campaign_id):
            await require_campaign(session, post.business_unit_id, cleaned["campaign_id"])
        changed = [name for name, value in cleaned.items() if getattr(post, COLUMNS[name]) != value]
        picked = "status" in changed  # an idea becomes a draft, never the other way
        for name in changed:
            setattr(post, COLUMNS[name], cleaned[name])
        if FILES in changes:
            files = await self._choose(session, principal, post.business_unit_id, changes[FILES])
            if await self._put_files(session, post, files, now):
                changed.append(FILES)
        if changed:
            await self._changed(uow, principal, post, now, "marketing.post.updated", changed=sorted(changed))
        if picked:
            await idea_was_picked(uow, principal, post, now)
        return await post_detail(session, post, now)

    async def copy(
        self, uow: UnitOfWork, principal: Principal, post_id: uuid.UUID, new: NewCopy
    ) -> PostDetail:
        """The same for another platform or account, as a draft of its own. A file that cannot be used any
        more stays behind, and so does a time that went by."""
        session, now = uow.session, self._clock.now()
        post = await changeable_row(
            session,
            principal,
            SocialPost,
            post_id,
            resource_type=POST_RESOURCE,
            authorizer=self._authorizer,
            action="marketing.post.copy",
        )
        account = clean_fields({"account_name": new.account_name}, now)["account_name"]
        chosen = await session.scalars(
            select(SocialPostAsset.asset_id)
            .where(SocialPostAsset.post_id == post.id)
            .order_by(SocialPostAsset.position)
        )
        asset_ids = chosen.all()
        usable = await usable_files(session, post.business_unit_id, asset_ids)
        kept = ("title", "note", "product_id", "caption", "hashtags", "visibility")
        campaign = None if post.campaign_id is None else await session.get(Campaign, post.campaign_id)
        joins = campaign is not None and campaign.archived_at is None
        planned = post.planned_at if post.planned_at is not None and post.planned_at > now else None
        return await self._add(
            uow,
            principal,
            post.business_unit_id,
            {name: getattr(post, name) for name in kept}
            | {
                "platform_key": new.platform.value,
                "account_name": account,
                "planned_at": planned,
                "copied_from_id": post.id,
                "campaign_id": post.campaign_id if joins else None,
            },
            [file for id_ in asset_ids if (file := usable.get(id_)) is not None],
            now,
        )

    async def discard(
        self, uow: UnitOfWork, principal: Principal, post_id: uuid.UUID, *, expected_version: int
    ) -> PostDetail:
        session, now = uow.session, self._clock.now()
        post = await self._changeable(session, principal, post_id, expected_version, "marketing.post.discard")
        if post.discarded_at is not None:
            raise Conflict("This post was discarded already.", code="POST_DISCARDED")
        if await self._live(session, post) is not None:
            raise _frozen()
        post.discarded_at = now
        await self._changed(uow, principal, post, now, "marketing.post.discarded")
        await post_was_discarded(uow, principal, post, now)
        return await post_detail(session, post, now)

    async def restore(
        self, uow: UnitOfWork, principal: Principal, post_id: uuid.UUID, *, expected_version: int
    ) -> PostDetail:
        session, now = uow.session, self._clock.now()
        post = await self._changeable(session, principal, post_id, expected_version, "marketing.post.restore")
        if post.discarded_at is None:
            raise Conflict("This post was not discarded.", code="POST_NOT_DISCARDED")
        post.discarded_at = None
        await self._changed(uow, principal, post, now, "marketing.post.restored")
        return await post_detail(session, post, now)

    # ------------------------------------------------------------------ helpers
    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        post_id: uuid.UUID,
        expected_version: int,
        action: str,
    ) -> SocialPost:
        post = await changeable_row(
            session,
            principal,
            SocialPost,
            post_id,
            resource_type=POST_RESOURCE,
            authorizer=self._authorizer,
            action=action,
        )
        if post.version != expected_version:
            raise Conflict(
                "The post was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
            )
        return post

    async def _live(self, session: AsyncSession, post: SocialPost) -> Publication | None:
        """The request that freezes it, held as it is until this change is done."""
        live: Publication | None = await session.scalar(
            select(Publication)
            .where(
                Publication.social_post_id == post.id,
                Publication.status.in_([status.value for status in FREEZING]),
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        return live

    async def _choose(
        self,
        session: AsyncSession,
        principal: Principal,
        unit: uuid.UUID,
        asset_ids: Sequence[uuid.UUID],
    ) -> Sequence[ChosenFile]:
        if asset_ids and not principal.can_in_business_unit(Permission.ASSETS_READ, unit):
            raise ValidationFailed(field_errors=[FieldError(field=FILES, code="NOT_FOUND")])
        return await chosen_files(session, unit, asset_ids)

    async def _put_files(
        self, session: AsyncSession, post: SocialPost, files: Sequence[ChosenFile], now: datetime
    ) -> bool:
        """Whether these are others than before. The copies that go out are asked for in any case: the last
        one may have failed."""
        before = await session.scalars(
            select(SocialPostAsset.asset_version_id)
            .where(SocialPostAsset.post_id == post.id)
            .order_by(SocialPostAsset.position)
        )
        others = before.all() != [file.version_id for file in files]
        if others:
            await session.execute(delete(SocialPostAsset).where(SocialPostAsset.post_id == post.id))
            for position, file in enumerate(files, start=1):
                await session.execute(
                    insert(SocialPostAsset).values(
                        post_id=post.id,
                        position=position,
                        business_unit_id=post.business_unit_id,
                        asset_id=file.asset_id,
                        asset_version_id=file.version_id,
                    )
                )
        for file in files:
            await queue_copy(
                session,
                business_unit_id=post.business_unit_id,
                asset_version_id=file.version_id,
                is_photo=file.is_photo,
                now=now,
            )
        return others

    async def _add(
        self,
        uow: UnitOfWork,
        principal: Principal,
        unit: uuid.UUID,
        columns: Mapping[str, Any],
        files: Sequence[ChosenFile],
        now: datetime,
    ) -> PostDetail:
        """A new post. ``columns`` by column."""
        written = {"status": "DRAFT", "caption": "", "hashtags": [], "visibility": Visibility.PUBLIC.value}
        post = SocialPost(
            id=uuid.uuid4(),
            business_unit_id=unit,
            created_by=principal.user_id,
            updated_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
            **written | dict(columns),
        )
        uow.session.add(post)
        await uow.session.flush()
        await self._put_files(uow.session, post, files, now)
        origin = post.copied_from_id
        uow.record(
            _event(
                principal,
                post,
                "marketing.post.created",
                status=post.status,
                platform=post.platform_key,
                files=len(files),
                **({} if origin is None else {"copied_from_id": str(origin)}),
            )
        )
        return await post_detail(uow.session, post, now)

    async def _changed(
        self, uow: UnitOfWork, principal: Principal, post: SocialPost, now: datetime, action: str, **data: Any
    ) -> None:
        post.version += 1
        post.updated_by = principal.user_id
        post.updated_at = now
        await uow.session.flush()
        uow.record(_event(principal, post, action, version=post.version, **data))
