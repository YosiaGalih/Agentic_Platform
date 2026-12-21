"""Request/response models of the Client Video Services API (docs/phase-4/DESIGN.md section 11).

Request models forbid unknown fields and bound the raw size of every value; the text rules (no control,
invisible or bidi characters, the plan's length limits, phone/e-mail/NPWP shapes) are applied by the client
services, which answer 400 ``VALIDATION_FAILED`` with one field error per refused field. Money is a string of
whole rupiah (``^(0|[1-9][0-9]{0,10})$``), never a JSON number.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel, UserRef

MONEY_PATTERN = r"^(0|[1-9][0-9]{0,10})$"
Money = Annotated[str, Field(pattern=MONEY_PATTERN, description='Whole rupiah as a string, e.g. "1500000".')]
ClientStatusName = Literal["ACTIVE", "ARCHIVED"]
SettingsStatusName = Literal["DRAFT", "ACTIVE", "RETIRED"]
ItemKindName = Literal["PACKAGE", "ADDON"]
LineUnitName = Literal["PER_PACKAGE", "PER_ITEM", "PER_REVISION", "PER_10_SECONDS"]

_Line = Annotated[str, Field(max_length=1000)]
_Text = Annotated[str, Field(max_length=16_000)]
_Version = Annotated[int, Field(ge=1, strict=True)]


class VersionedCommand(RequestModel):
    expected_version: _Version


# ---------------------------------------------------------------------- clients
class ClientCreate(RequestModel):
    business_unit_id: uuid.UUID
    display_name: _Line = Field(description="1-120 characters, one line.")
    contact_name: _Line | None = Field(default=None, description="At most 120 characters.")
    phone: _Line | None = Field(default=None, description="6-30 of: digits, space, + ( ) -.")
    email: _Line | None = Field(default=None, description="At most 254 characters.")
    billing_address: _Text | None = Field(default=None, description="At most 500 characters, 10 lines.")
    npwp: _Line | None = Field(default=None, description="15 or 16 digits; dots and dashes are removed.")
    note: _Text | None = Field(default=None, description="At most 2000 characters.")


class ClientUpdate(RequestModel):
    """Only the fields present in the body change; every field but ``display_name`` may be set to null."""

    expected_version: _Version
    display_name: _Line | None = None
    contact_name: _Line | None = None
    phone: _Line | None = None
    email: _Line | None = None
    billing_address: _Text | None = None
    npwp: _Line | None = None
    note: _Text | None = None


class ClientDetailsOut(BaseModel):
    contact_name: str | None
    phone: str | None
    email: str | None
    billing_address: str | None
    npwp: str | None
    note: str | None


class ClientOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    display_name: str
    status: ClientStatusName
    details: ClientDetailsOut | None = Field(
        description="Null unless the reader holds clients.read in the client's unit (names-only readers)."
    )
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int


class ClientPageOut(BaseModel):
    items: list[ClientOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- rate cards
class RateCardItemIn(RequestModel):
    code: Annotated[str, Field(pattern=r"^[A-Z0-9_]{2,30}$")]
    kind: ItemKindName
    name: _Line = Field(description="1-120 characters, one line.")
    description: _Text | None = Field(default=None, description="At most 1000 characters.")
    unit_price: Money = Field(description="1 to 1000000000.")
    unit: LineUnitName = Field(description="PER_PACKAGE for a package; another unit for an add-on.")
    base_duration_s: Annotated[int, Field(ge=1, le=3600, strict=True)] | None = Field(
        default=None, description="Required for a package; not allowed for an add-on."
    )
    revision_allowance: Annotated[int, Field(ge=0, le=10, strict=True)] | None = Field(
        default=None,
        description="Required for a package; 1 by default for an add-on making a video; else not allowed.",
    )
    creates_video: bool | None = Field(
        default=None, description="Always true for a package; an add-on that creates a video is PER_ITEM."
    )


class RateCardContent(RequestModel):
    max_discount_percent: Annotated[int, Field(ge=0, le=50, strict=True)] = 20
    default_dp_percent: Annotated[int, Field(ge=0, le=100, multiple_of=5, strict=True)] = 50
    items: Annotated[list[RateCardItemIn], Field(min_length=1, max_length=50)]


class RateCardCreate(RateCardContent):
    business_unit_id: uuid.UUID


class RateCardUpdate(RateCardContent):
    """Replaces a draft's limits and items whole (409 ``RATE_CARD_LOCKED`` once activated)."""

    expected_version: _Version


class RateCardItemOut(BaseModel):
    id: uuid.UUID
    position: int
    code: str
    kind: ItemKindName
    name: str
    description: str | None
    unit_price: Money
    currency_code: Literal["IDR"]
    unit: LineUnitName
    base_duration_s: int | None
    revision_allowance: int | None
    creates_video: bool


class RateCardOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: SettingsStatusName
    max_discount_percent: int
    default_dp_percent: int
    items: list[RateCardItemOut]
    created_by: UserRef
    activated_by: UserRef | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class RateCardPageOut(BaseModel):
    items: list[RateCardOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- document profiles
class DocumentProfileCreate(RequestModel):
    business_unit_id: uuid.UUID
    business_name: _Line = Field(description="1-120 characters, one line.")
    address: _Text = Field(description="1-500 characters, 10 lines.")
    phone: _Line | None = None
    email: _Line | None = None
    npwp: _Line | None = Field(default=None, description="15 or 16 digits; dots and dashes are removed.")
    bank_name: _Line = Field(description="1-60 characters.")
    bank_account_number: _Line = Field(description="6-20 digits, nothing else.")
    bank_account_holder: _Line = Field(description="1-120 characters.")


class DocumentProfileOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: SettingsStatusName
    business_name: str
    address: str
    phone: str | None
    email: str | None
    npwp: str | None
    bank_name: str
    bank_account_number: str
    bank_account_holder: str
    created_by: UserRef
    activated_by: UserRef | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    version: int


class DocumentProfilePageOut(BaseModel):
    items: list[DocumentProfileOut]
    next_cursor: str | None
