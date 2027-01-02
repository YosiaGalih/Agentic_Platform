"""Asking to publish a post of the calendar (docs/phase-8/DESIGN.md sections 4 and 5).

The post is locked first, so of two people who send it at once one is told ``POST_ALREADY_REQUESTED``. What
is asked for is a copy of the post as it is then: its files in order, and its text with the prices of the
price list filled in. From there on the publication is like every other one: the hash, another person, the
hand-out."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.principal import Principal
from app.domains.marketing.drafted import draft_was_sent
from app.domains.publishing import prices
from app.domains.publishing.asking import (
    Asked,
    answered_before,
    blocked,
    file_changed,
    require_key,
    write_request,
)
from app.domains.publishing.files import OutFile, all_blocks, blocks_of, files_of_posts, lock_assets
from app.domains.publishing.platforms import SocialPlatform
from app.domains.publishing.status import FREEZING, Visibility
from app.domains.publishing.units import changeable_row
from app.domains.publishing.views import PublicationDetail
from app.infrastructure.models import Publication, SocialPost

POST_RESOURCE = "social_post"


@dataclass(frozen=True)
class PostRequest:
    post_id: uuid.UUID
    expected_version: int
    people_confirmed: bool  # no face or data of a customer without their consent

    def fingerprint(self) -> str:
        return payload_hash(
            {
                "social_post_id": str(self.post_id),
                "expected_version": self.expected_version,
                "people_confirmed": self.people_confirmed,
            }
        )


class PostRequestService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def request(
        self, uow: UnitOfWork, principal: Principal, new: PostRequest, *, idempotency_key: str
    ) -> PublicationDetail:
        require_key(idempotency_key)
        session = uow.session
        post = await changeable_row(
            session,
            principal,
            SocialPost,
            new.post_id,
            resource_type=POST_RESOURCE,
            authorizer=self._authorizer,
            action="marketing.post.request",
        )
        replay = await answered_before(session, principal, idempotency_key, new.fingerprint())
        if replay is not None:
            return replay
        if await _already_sent(session, post.id):
            raise Conflict("This post was already sent for approval.", code="POST_ALREADY_REQUESTED")
        if post.discarded_at is not None:
            raise Conflict("This post was discarded. Bring it back first.", code="POST_DISCARDED")
        if post.status != "DRAFT":
            raise Conflict("This is only an idea. Make it a draft first.", code="POST_IS_AN_IDEA")
        if post.version != new.expected_version:
            raise Conflict(
                "The post was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
            )
        files = (await files_of_posts(session, [post]))[post.id]
        _require_complete(post, files, new)
        await lock_assets(session, [file.asset.id for file in files])
        files = (await files_of_posts(session, [post]))[post.id]
        caption, amounts = await _filled(session, post)
        found = all_blocks([await blocks_of(session, file) for file in files])
        if found:
            raise blocked(found)
        if any(file.asset.current_version_id != file.version.id for file in files):
            raise file_changed()
        now = self._clock.now()
        asked = await write_request(
            uow,
            principal,
            Asked(
                business_unit_id=post.business_unit_id,
                title=post.title,
                files=files,
                platform=SocialPlatform(post.platform_key or ""),
                account_name=post.account_name or "",
                caption=caption,
                hashtags=post.hashtags,
                visibility=Visibility(post.visibility),
                social_post_id=post.id,
                prices=amounts,
                people_confirmed=True,
            ),
            idempotency_key=idempotency_key,
            fingerprint=new.fingerprint(),
            now=now,
        )
        await draft_was_sent(uow, principal, post, now)
        return asked


async def _already_sent(session: AsyncSession, post_id: uuid.UUID) -> bool:
    found = await session.scalar(
        select(Publication.id).where(
            Publication.social_post_id == post_id,
            Publication.status.in_([status.value for status in FREEZING]),
        )
    )
    return found is not None


def _require_complete(post: SocialPost, files: list[OutFile], new: PostRequest) -> None:
    """Everything that is still missing at once, in the order of the form."""
    given = {
        "platform": post.platform_key,
        "account_name": post.account_name,
        "planned_at": post.planned_at,
        "caption": post.caption,
        "files": files,
    }
    missing = [FieldError(field=name, code="EMPTY") for name, value in given.items() if not value]
    if not new.people_confirmed:
        missing.append(FieldError(field="people_confirmed", code="MUST_BE_CONFIRMED"))
    if missing:
        raise ValidationFailed(field_errors=missing)


async def _filled(session: AsyncSession, post: SocialPost) -> tuple[str, dict[str, Decimal]]:
    """The text with today's prices in it, and which product said which."""
    text = await prices.filled(session, post.business_unit_id, post.caption, post.hashtags)
    if text.caption is None:
        raise ValidationFailed(field_errors=[FieldError(field="caption", code=text.problem or "EMPTY")])
    return text.caption, {code: amount for code, amount in text.prices.items() if amount is not None}
