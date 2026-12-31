"""Request and response models of the Owner's recommendations and their rules."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError

from app.api.v1.kopi_schemas import ReportSummaryOut
from app.api.v1.schemas import RequestModel, Usd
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
    business_unit_id: uuid.UUID | None = Field(description="Null: about the company as a whole.")
    business_unit_code: str = Field(description="``COMPANY`` for the company as a whole.")
    subject_id: str = Field(description="What it is about; with the rule it names one recommendation.")
    title: str = Field(description="May hold names typed by people: show it as text.")
    detail: str
    amount: str | None = Field(description='Whole rupiah as a string, e.g. "4500000".')
    age_days: int | None
    link: str = Field(description="The page in this application where a person acts on it.")


class RecommendationListOut(BaseModel):
    items: list[RecommendationOut] = Field(description="The most urgent first; at most 50 per unit.")
    truncated_unit_codes: list[str] = Field(description="Units that had more than 50; ``COMPANY`` as above.")


class DismissIn(RequestModel):
    rule: RuleKey
    subject_id: Annotated[str, Field(min_length=1, max_length=100)]
    kind: DismissKind = Field(description="SNOOZE: 7 days. DISMISS: 90 days, with a reason.")
    reason: Annotated[str | None, Field(max_length=300), AfterValidator(_reason)] = None


class DismissedOut(BaseModel):
    until: datetime


class RuleOut(BaseModel):
    rule: str
    business_unit_code: str = Field(description="``COMPANY``: a rule for every unit and the company.")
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


# ---------------------------------------------------------------------- the month over the units
class KopiBeforeOut(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)

    start: date = Field(alias="from")
    end: date = Field(alias="to")
    net: str


class KopiMonthOut(BaseModel):
    """Sales of the month up to its last whole business day, against the same dates of the month before."""

    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)

    business_unit_id: uuid.UUID
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    summary: ReportSummaryOut
    open_days: int = Field(description="Days with sales that nobody closed yet: their figures can change.")
    running: bool = Field(description="The first day of a month, still taking sales: compared with nothing.")
    previous: KopiBeforeOut | None
    change_percent: int | None = Field(description="Net sales; null without sales to compare with.")
    caveat: str


class MoneyMonthOut(BaseModel):
    month: str
    cash_in: str
    withholding: str
    refunds: str
    net: str


class ClientMonthOut(BaseModel):
    """Money received in the month, beside the whole month before; no percentage."""

    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)

    business_unit_id: uuid.UUID
    end: date = Field(alias="to")
    current: MoneyMonthOut
    previous: MoneyMonthOut
    receivables: str = Field(description="Unpaid on receivables_as_of, whatever the month.")
    receivables_as_of: date


class RoyaltyMonthOut(BaseModel):
    currency: str
    gross: str | None
    withholding: str | None
    net: str | None
    units: int


class StockMonthOut(BaseModel):
    """Posted royalties of the month per currency, beside the whole month before; no percentage."""

    business_unit_id: uuid.UUID
    current: list[RoyaltyMonthOut]
    previous: list[RoyaltyMonthOut]
    previous_month: str
    last_posted_at: datetime | None = Field(description="Royalties later than this are not in yet.")


class AiMonthOut(BaseModel):
    runs_usd: Usd
    evals_usd: Usd
    videos_usd: Usd = Field(description="Automatic videos, beside the other two and in neither.")
    drafts_days: int = Field(description="The drafts are those of this many days until now.")
    drafts_rated: int
    drafts_used: int
    drafts_used_percent: int | None = Field(description="Of the rated ones; null while none is.")


class OverviewOut(BaseModel):
    """Three units side by side. They count different things, so there is no total."""

    month: str
    kopi: KopiMonthOut | None = Field(description="Null when the unit is off or its month has not begun.")
    clients: ClientMonthOut | None
    stock: StockMonthOut | None
    ai: AiMonthOut
