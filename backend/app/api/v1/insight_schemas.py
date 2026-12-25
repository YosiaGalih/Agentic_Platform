"""Request and response models of the Owner's recommendations and their rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field
from pydantic_core import PydanticCustomError

from app.api.v1.schemas import RequestModel
from app.core.text import TextRejected, clean_visible_text
from app.domains.insights.catalog import Level
from app.domains.insights.service import DismissKind

RuleKey = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")]


def _reason(value: str | None) -> str | None:
    """One line of at most 300 characters with nothing invisible in it; blank is no reason."""
    if value is None or not value.strip():
        return None
    try:
        return clean_visible_text(value, max_length=300, max_lines=1)
    except TextRejected as exc:
        raise PydanticCustomError(exc.code, "text rejected") from exc


class RecommendationOut(BaseModel):
    rule: str
    level: Level
    business_unit_id: uuid.UUID
    business_unit_code: str
    subject_id: str = Field(description="What it is about; with the rule it names one recommendation.")
    title: str = Field(description="May hold names typed by people: show it as text.")
    detail: str
    amount: str | None = Field(description='Whole rupiah as a string, e.g. "4500000".')
    age_days: int | None
    link: str = Field(description="The page in this application where a person acts on it.")


class RecommendationListOut(BaseModel):
    items: list[RecommendationOut] = Field(description="The most urgent first; at most 50 per unit.")
    truncated_unit_codes: list[str] = Field(description="Units that had more than 50.")


class DismissIn(RequestModel):
    rule: RuleKey
    subject_id: Annotated[str, Field(min_length=1, max_length=100)]
    kind: DismissKind = Field(description="SNOOZE: 7 days. DISMISS: 90 days, with a reason.")
    reason: Annotated[str | None, Field(max_length=300), AfterValidator(_reason)] = None


class DismissedOut(BaseModel):
    until: datetime


class RuleOut(BaseModel):
    rule: str
    business_unit_code: str
    level: Level
    enabled: bool
    threshold: int | None = Field(description="Null for a rule that takes none.")
    default: int | None
    minimum: int | None
    maximum: int | None
    version: int = Field(description="0 until somebody changes the rule; send it back with a change.")


class RuleListOut(BaseModel):
    items: list[RuleOut]


class RuleIn(RequestModel):
    rule: RuleKey
    enabled: bool
    threshold: Annotated[int | None, Field(ge=0, le=365)]
    version: Annotated[int, Field(ge=0)]
