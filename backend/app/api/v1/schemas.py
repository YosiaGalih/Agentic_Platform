"""Request/response models of the public API (``/api/v1``).

Request models forbid unknown fields (mass-assignment defence) and validate free text; business
rules are validated again in the domain services.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import email_validator
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError

from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.identity.policy import RoleCode, ScopeType


def _single_line(max_length: int) -> AfterValidator:
    def validate(value: str) -> str:
        try:
            return clean_single_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc

    return AfterValidator(validate)


def _multi_line(max_length: int) -> AfterValidator:
    def validate(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            cleaned = clean_multi_line(value, max_length=max_length)
        except TextRejected as exc:
            raise PydanticCustomError(exc.code, "text rejected") from exc
        return cleaned or None

    return AfterValidator(validate)


def _email(value: str) -> str:
    try:
        result = email_validator.validate_email(
            value.strip(),
            check_deliverability=False,  # no DNS lookups from request handling
            test_environment=True,  # permits the reserved ".test" domain used by local fixtures
            allow_smtputf8=False,
            allow_quoted_local=False,
            allow_domain_literal=False,
            allow_display_name=False,
        )
    except email_validator.EmailNotValidError as exc:
        raise PydanticCustomError("invalid_email", "invalid e-mail address") from exc
    return result.normalized


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise PydanticCustomError("timezone_required", "timezone required")
    return value


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------- shared
class RoleGrantOut(BaseModel):
    grant_id: uuid.UUID
    role: RoleCode
    role_name: str
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None


class RevokedCount(BaseModel):
    revoked: int


# ---------------------------------------------------------------------- me / units
class MeUser(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    status: str


class MeSession(BaseModel):
    id: uuid.UUID
    created_at: datetime
    auth_time: datetime
    mfa_authenticated: bool
    idle_expires_at: datetime
    expires_at: datetime
    step_up_valid_until: datetime | None


class MeBusinessUnit(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    permissions: list[str]


class MeResponse(BaseModel):
    user: MeUser
    session: MeSession
    csrf_token: str
    roles: list[RoleGrantOut]
    global_permissions: list[str]
    business_units: list[MeBusinessUnit]


class BusinessUnitOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    currency_code: str


class BusinessUnitList(BaseModel):
    items: list[BusinessUnitOut]


# ---------------------------------------------------------------------- office
class UnitOverviewOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    task_counts: dict[str, int]
    open_task_count: int


class OverviewTotals(BaseModel):
    task_counts: dict[str, int]
    open_task_count: int


class AgentsStatus(BaseModel):
    enabled: Literal[False] = False
    phase: int = 1


class OfficeOverviewOut(BaseModel):
    generated_at: datetime
    business_units: list[UnitOverviewOut]
    totals: OverviewTotals
    agents: AgentsStatus


# ---------------------------------------------------------------------- tasks
TaskStatus = Literal[
    "DRAFT",
    "QUEUED",
    "ASSIGNED",
    "IN_PROGRESS",
    "WAITING_APPROVAL",
    "BLOCKED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
]


class TaskCreate(RequestModel):
    business_unit_id: uuid.UUID
    title: Annotated[str, Field(max_length=1000), _single_line(240)]
    description: Annotated[str | None, Field(default=None, max_length=20_000), _multi_line(10_000)] = None
    task_type: Literal["GENERAL"] = "GENERAL"
    priority: Annotated[int, Field(ge=1, le=5, strict=True)] = 3
    due_at: Annotated[datetime | None, AfterValidator(_aware)] = None


class UserRef(BaseModel):
    id: uuid.UUID
    display_name: str


class TaskOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    task_type: str
    status: str
    priority: int
    requested_by: UserRef
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskPageOut(BaseModel):
    items: list[TaskOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- sessions
class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    mfa_authenticated: bool
    ip_address: str | None
    user_agent: str | None
    current: bool


class SessionList(BaseModel):
    items: list[SessionOut]


# ---------------------------------------------------------------------- users & roles
class RoleOut(BaseModel):
    code: RoleCode
    name: str
    description: str
    requires_mfa: bool
    global_only: bool
    privileged: bool
    permissions: list[str]


class RoleList(BaseModel):
    items: list[RoleOut]


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    status: str
    last_login_at: datetime | None
    created_at: datetime
    roles: list[RoleGrantOut]


class UserList(BaseModel):
    items: list[UserOut]


class UserInvite(RequestModel):
    email: Annotated[str, Field(max_length=320), AfterValidator(_email)]
    display_name: Annotated[str, Field(max_length=1000), _single_line(160)]


class RoleGrantCreate(RequestModel):
    role: RoleCode
    scope_type: ScopeType
    business_unit_id: uuid.UUID | None = None


# ---------------------------------------------------------------------- audit
class AuditEntryOut(BaseModel):
    id: uuid.UUID
    seq: int
    occurred_at: datetime
    actor_type: str
    actor_user_id: uuid.UUID | None
    business_unit_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    reason_code: str | None
    request_id: str | None
    metadata: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEntryOut]
    next_cursor: str | None


# ---------------------------------------------------------------------- health
class HealthOut(BaseModel):
    status: Literal["ok"]


class ReadinessOut(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, bool]
