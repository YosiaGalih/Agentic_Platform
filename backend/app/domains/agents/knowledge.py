"""The passages of the Knowledge Base in a run: which it is given, how many of them it can pay for, and which
documents its page names."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.pricing import estimate_input_tokens, worst_case_cost
from app.domains.agents.prompts import company_documents, render_task_brief, run_prompt
from app.domains.agents.registry import AgentSpec
from app.domains.agents.tools import PermissionHolder
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.knowledge.passages import passages_for
from app.infrastructure.models import Task


@dataclass(frozen=True)
class DocumentRead:
    """A part of a document the run was shown."""

    document_id: uuid.UUID
    version_id: uuid.UUID
    version: int
    title: str
    heading: str


async def knowledge_snapshot(
    session: AsyncSession, principal: Principal, task: Task, today: date
) -> dict[str, Any]:
    """The parts of documents in force that fit the task, for a requester who may read them."""
    unit = task.business_unit_id
    if not principal.can_in_business_unit(Permission.KNOWLEDGE_READ, unit):
        return {"company_documents": []}
    asked = f"{task.title}\n{task.description or ''}"
    return {"company_documents": await passages_for(session, unit, asked, today=today)}


def _without_the_furthest(passages: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The last document as a whole while there is another one: a rule without the prohibition below it says
    something else. Of the only one left, the section that is furthest from the task."""
    last = passages[-1]["document_id"]
    if any(passage["document_id"] != last for passage in passages):
        return [passage for passage in passages if passage["document_id"] != last]
    furthest = max(range(len(passages)), key=lambda place: int(passages[place].get("rank", place)))
    return [passage for place, passage in enumerate(passages) if place != furthest]


def fitting(
    snapshot: Mapping[str, Any],
    spec: AgentSpec,
    *,
    requester: PermissionHolder,
    business_unit_id: uuid.UUID,
    run_budget: Decimal,
    max_output_tokens: int,
    attempts: int,
) -> dict[str, Any]:
    """The snapshot with as many passages as the run can pay for. A document may help a plan; it may not be
    the reason that a task cannot be planned (ADR-011). How near each is to the task has done its work here
    and is not kept."""
    kept = dict(snapshot)
    while passages := kept.get("company_documents"):
        system, tools = run_prompt(spec, kept, requester=requester, business_unit_id=business_unit_id)
        tokens = estimate_input_tokens(system, render_task_brief(kept), list(tools))
        if worst_case_cost(tokens, max_output_tokens, attempts=attempts) <= run_budget:
            break
        kept["company_documents"] = _without_the_furthest(passages)
    kept["company_documents"] = [
        {name: value for name, value in passage.items() if name != "rank"}
        for passage in company_documents(kept)
    ]
    return kept


def documents_read(snapshot: Mapping[str, Any]) -> list[DocumentRead]:
    return [
        DocumentRead(
            document_id=uuid.UUID(row["document_id"]),
            version_id=uuid.UUID(row["version_id"]),
            version=int(row["version"]),
            title=str(row["title"]),
            heading=str(row["heading"]),
        )
        for row in company_documents(snapshot)
    ]
