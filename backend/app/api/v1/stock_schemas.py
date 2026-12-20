"""Request/response models of the Stock Video Business API (``/api/v1/stock``, docs/phase-3/DESIGN.md
section 11).

Request models forbid unknown fields and bound the raw size of every value; the text rules (NFC, no invisible
or bidi characters, no CSV formula prefix, the section 5.3 limits) are applied by the stock services, which
answer 400 ``VALIDATION_FAILED`` with one field error per refused field.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel, UserRef

PlatformKeyName = Literal["adobe_stock", "shutterstock"]
PriorityName = Literal["LOW", "MEDIUM", "HIGH"]
IdeaStatusName = Literal["PROPOSED", "ACCEPTED", "IN_PRODUCTION", "DONE", "DISCARDED"]

_Line = Annotated[str, Field(max_length=1000)]
_Text = Annotated[str, Field(max_length=16_000)]
_Seeds = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=100)]
_Platforms = Annotated[list[PlatformKeyName], Field(max_length=10)]


# ---------------------------------------------------------------------- ideas
class StockIdeaCreate(RequestModel):
    business_unit_id: uuid.UUID
    title: _Line = Field(description="1-120 characters, one line.")
    concept: _Text = Field(description="1-2000 characters.")
    shot_notes: _Text | None = Field(default=None, description="At most 2000 characters.")
    keywords_seed: _Seeds = Field(
        default_factory=list, description="At most 20 keywords: lowercase, unique, no commas."
    )
    target_platforms: _Platforms = Field(default_factory=list)
    priority: PriorityName = "MEDIUM"
    task_id: uuid.UUID | None = Field(default=None, description="A task of the same unit.")


class StockIdeaUpdate(RequestModel):
    """Only the fields present in the body change; ``shot_notes`` and ``task_id`` may be set to null, the
    others may be left out but not set to null (400 ``null_not_allowed``)."""

    expected_version: Annotated[int, Field(ge=1, strict=True)]
    title: _Line | None = None
    concept: _Text | None = None
    shot_notes: _Text | None = None
    keywords_seed: _Seeds | None = None
    target_platforms: _Platforms | None = None
    priority: PriorityName | None = None
    task_id: uuid.UUID | None = None


class StockIdeaMove(RequestModel):
    expected_version: Annotated[int, Field(ge=1, strict=True)]


class StockIdeaOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    concept: str
    shot_notes: str | None
    keywords_seed: list[str]
    target_platforms: list[str]
    priority: str
    status: str
    source: str = Field(description="HUMAN, or AGENT for a proposal an agent drafted from general knowledge.")
    rationale: str | None
    task_id: uuid.UUID | None
    created_by: UserRef | None
    created_by_run_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


class StockIdeaPageOut(BaseModel):
    items: list[StockIdeaOut]
    next_cursor: str | None
