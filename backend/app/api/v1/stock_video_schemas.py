"""Request/response models of automatic video (``/api/v1/stock/videos``, docs/phase-7/DESIGN.md section 11).

Request models forbid unknown fields and bound the raw size of every value. The rules (how long a script may
be, which format fits a purpose) belong to the video service, which answers 400 ``VALIDATION_FAILED`` with one
field error per refused field."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel, Usd, UserRef

PurposeName = Literal["SOCIAL", "STOCK"]
FormatName = Literal["vertical", "square", "landscape"]
ProjectStatusName = Literal["WORKING", "REVIEW"]
VersionStatusName = Literal[
    "QUEUED",
    "PLANNING",
    "DESIGNING",
    "WRITING",
    "STILLS",
    "REVIEWING",
    "DRAWING",
    "READY",
    "FAILED",
    "CANCELLED",
]

_Seconds = Annotated[int, Field(strict=True, description="5 to 60.")]


# ---------------------------------------------------------------------- requests
class VideoCreate(RequestModel):
    business_unit_id: uuid.UUID
    script: Annotated[str, Field(max_length=16_000, description="10 to 6000 characters.")]
    purpose: PurposeName
    format: FormatName = Field(description="A video for marketplaces is landscape or vertical.")
    seconds: _Seconds | None = Field(default=None, description="Null: as long as the script needs.")


class VideoRevise(RequestModel):
    base_version_id: uuid.UUID = Field(description="The version that is changed; it stays as it is.")
    text: Annotated[str, Field(max_length=6_000, description="3 to 2000 characters.")]
    scene: Annotated[int, Field(ge=1, strict=True)] | None = Field(
        default=None, description="The scene it is about; null: the text says so."
    )


class VideoEstimateRequest(RequestModel):
    business_unit_id: uuid.UUID
    seconds: _Seconds | None = None
    base_version_id: uuid.UUID | None = Field(default=None, description="For a revision of this version.")


# ---------------------------------------------------------------------- responses
class VideoSceneOut(BaseModel):
    position: int
    state: Literal["WAITING", "WRITING", "WRITTEN"]
    description: str
    seconds: float
    action: str = Field(description="Against the version it revises.")
    source_position: int | None


class VideoNoteOut(BaseModel):
    """Something that was seen in the pictures and is still there."""

    scene: int
    note: str
    code: str | None = Field(description="Null: the review of the AI said it, not a check.")


class VideoVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    base_number: int | None
    instruction: str | None
    instruction_scene: int | None
    status: VersionStatusName
    failure_code: str | None
    failure_message: str | None = Field(description="Why it stopped, for people.")
    can_cancel: bool
    can_retry: bool = Field(description="It goes on where it stopped; what is finished is not paid again.")
    can_revise: bool
    simulated: bool = Field(description="Made without AI, to try the application out.")
    scenes: list[VideoSceneOut]
    notes: list[VideoNoteOut]
    review: Literal["PENDING", "DONE", "SKIPPED", "NOT_NEEDED"]
    omitted: str | None = Field(description="What of the script did not fit.")
    cost_usd: Usd = Field(description="Of the AI; a running call counts with the most it can cost.")
    duration_seconds: float | None
    size_bytes: int | None
    requested_by: UserRef
    created_at: datetime
    finished_at: datetime | None


class VideoOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None = Field(description="From the plan of the AI; null until there is one.")
    script: str
    purpose: PurposeName
    format: FormatName
    seconds: int | None = Field(description="What was asked for.")
    status: ProjectStatusName
    ai_paused: bool = Field(description="Nothing goes on until an Owner or Administrator switches it on.")
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    versions: list[VideoVersionOut] = Field(description="Newest first.")


class VideoLatestOut(BaseModel):
    id: uuid.UUID
    number: int
    status: VersionStatusName
    failure_code: str | None


class VideoItemOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None
    purpose: PurposeName
    format: FormatName
    status: ProjectStatusName
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    latest: VideoLatestOut


class VideoPageOut(BaseModel):
    items: list[VideoItemOut]
    next_cursor: str | None


class VideoEstimateOut(BaseModel):
    low_usd: Usd
    high_usd: Usd
    basis: Literal["TABLE", "AVERAGE", "SIMULATED"] = Field(
        description="An estimate, the average of finished videos like it, or the simulator, which is free."
    )
    version_limit_usd: Usd
    daily_limit_usd: Usd
    spent_today_usd: Usd = Field(description="With what running calls can still cost.")
