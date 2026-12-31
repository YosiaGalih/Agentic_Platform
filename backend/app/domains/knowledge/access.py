"""Who reads, writes and approves a document (docs/phase-9/DESIGN.md sections 6 and 8).

* ``knowledge.read`` in any unit opens what was approved for that unit and for all of them.
* ``knowledge.edit`` in the unit writes there and sees drafts; documents for every unit are written by roles
  that hold for the whole company.
* ``knowledge.approve`` decides in the unit. For every unit only the Owner does.

Row-level security says the same about units, and that the drafts of a document for every unit are for
sessions that see every unit."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound, PermissionDenied
from app.domains.finance.scope import holds_for_company, require_on
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.infrastructure.models import KnowledgeDocument

RESOURCE_TYPE = "knowledge_document"


def _holds(principal: Principal, permission: Permission, unit: uuid.UUID | None) -> bool:
    if unit is None:
        return holds_for_company(principal, permission)
    return principal.can_in_business_unit(permission, unit)


def may_approve(principal: Principal, unit: uuid.UUID | None) -> bool:
    if unit is None:
        return principal.holds_global_role(RoleCode.OWNER)
    return principal.can_in_business_unit(Permission.KNOWLEDGE_APPROVE, unit)


def sees_drafts(principal: Principal, unit: uuid.UUID | None) -> bool:
    return _holds(principal, Permission.KNOWLEDGE_EDIT, unit) or may_approve(principal, unit)


def of_units(unit_column: Any, units: frozenset[uuid.UUID]) -> ColumnElement[bool]:
    """What belongs to these units or to all of them."""
    return or_(unit_column.in_(units), unit_column.is_(None))


async def visible_document(
    session: AsyncSession,
    principal: Principal,
    document_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> KnowledgeDocument:
    """The document, or the same 404 for one that does not exist and one of another unit. That a document has
    drafts only is for the caller to hide (``documents.py``)."""
    units = await authorizer.units_for(principal, Permission.KNOWLEDGE_READ, None, action=action)
    query = select(KnowledgeDocument).where(
        KnowledgeDocument.id == document_id, of_units(KnowledgeDocument.business_unit_id, units)
    )
    if for_update:
        query = query.with_for_update(key_share=True)
    document: KnowledgeDocument | None = await session.scalar(query)
    if document is None:
        raise NotFound()
    return document


async def require_edit(
    principal: Principal, document: KnowledgeDocument, *, authorizer: Authorizer, action: str
) -> None:
    await require_on(
        principal,
        document.business_unit_id,
        Permission.KNOWLEDGE_EDIT,
        resource_type=RESOURCE_TYPE,
        resource_id=document.id,
        authorizer=authorizer,
        action=action,
    )


async def require_approve(
    principal: Principal, document: KnowledgeDocument, *, authorizer: Authorizer, action: str
) -> None:
    if not may_approve(principal, document.business_unit_id):
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=Permission.KNOWLEDGE_APPROVE,
            business_unit_id=document.business_unit_id,
            resource_type=RESOURCE_TYPE,
            resource_id=str(document.id),
        )
