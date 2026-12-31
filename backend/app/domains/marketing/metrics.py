"""Recording how a post did: somebody reads the numbers on the platform and types them in. The application
asks no platform for anything (docs/phase-8/DESIGN.md section 4)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date

from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import JAKARTA, jakarta_today
from app.domains.identity.authz import Authorizer
from app.domains.identity.principal import Principal
from app.domains.kopi.records import event
from app.domains.marketing.readings import NUMBER_MAX, NUMBERS
from app.domains.marketing.views import PostDetail, post_detail
from app.domains.publishing.post_requests import POST_RESOURCE
from app.domains.publishing.units import changeable_row
from app.infrastructure.models import PostMetric, Publication, SocialPost


class MetricsService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self,
        uow: UnitOfWork,
        principal: Principal,
        post_id: uuid.UUID,
        *,
        read_on: date,
        numbers: Mapping[str, int | None],
    ) -> PostDetail:
        """Adds a reading; the ones before stay. A wrong one is followed by a right one."""
        session = uow.session
        post = await changeable_row(
            session,
            principal,
            SocialPost,
            post_id,
            resource_type=POST_RESOURCE,
            authorizer=self._authorizer,
            action="marketing.metrics.record",
        )
        online = await session.scalar(
            select(func.min(Publication.published_at)).where(Publication.social_post_id == post.id)
        )
        if online is None:
            raise Conflict("Only a post that went online has numbers.", code="POST_NOT_ONLINE")
        given = {name: numbers.get(name) for name in NUMBERS}
        known = sorted(name for name, value in given.items() if value is not None)
        refused = [
            FieldError(field=name, code="OUT_OF_RANGE")
            for name, value in given.items()
            if value is not None and not 0 <= value <= NUMBER_MAX
        ]
        if not known:
            refused.append(FieldError(field=NUMBERS[0], code="required"))
        if not online.astimezone(JAKARTA).date() <= read_on <= jakarta_today(self._clock):
            refused.append(FieldError(field="read_on", code="OUT_OF_RANGE"))
        if refused:
            raise ValidationFailed(field_errors=refused)
        now = self._clock.now()
        session.add(
            PostMetric(
                id=uuid.uuid4(),
                business_unit_id=post.business_unit_id,
                post_id=post.id,
                read_on=read_on,
                recorded_by=principal.user_id,
                recorded_at=now,
                **given,
            )
        )
        await session.flush()
        uow.record(
            event(
                principal,
                action="marketing.metrics.recorded",
                resource_type=POST_RESOURCE,
                resource_id=post.id,
                business_unit_id=post.business_unit_id,
                metadata={"fields": known, "read_on": read_on.isoformat()},
            )
        )
        return await post_detail(session, post, now)
