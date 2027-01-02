"""One question to every module (docs/phase-9/DESIGN.md section 7).

There is no permission of its own: each module answers with what the caller may read there, and a module they
may not open is left out. The question is a name or a number; it is compared with titles, names and numbers,
the tags of assets and the text of documents, never with telephone numbers, notes or amounts, and it is not
recorded."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.domains.search.sources import FoundKind

router = APIRouter(tags=["search"])


class SearchRowOut(BaseModel):
    id: uuid.UUID
    opens: uuid.UUID = Field(description="The record whose page shows it: an invoice is read on its project.")
    business_unit_id: uuid.UUID | None = Field(description="Null for a document of every unit.")
    title: str = Field(description="As it was written. Empty for an order without a customer.")
    number: str | None
    also: str | None = Field(
        description="The client, the tags or the asset, when they have the words and title and number do not."
    )
    day: date | None
    archived: bool = Field(description="Put away, or an order, a project or an invoice that was called off.")


class SearchGroupOut(BaseModel):
    kind: FoundKind
    items: list[SearchRowOut]
    more: bool = Field(description="There are more than the five shown.")


class SearchOut(BaseModel):
    searched: list[FoundKind] = Field(description="Where the caller may look, whether or not it was found.")
    groups: list[SearchGroupOut]


@router.get("/search", response_model=SearchOut)
async def search(
    q: Annotated[str, Query(max_length=400, description="2 to 100 letters; every word has to be there.")],
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> SearchOut:
    """At most five of each kind: what begins with the question, then the newest."""
    answer = await services.search.find(uow, principal, q)
    return SearchOut.model_validate(answer, from_attributes=True)
