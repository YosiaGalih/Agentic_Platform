"""SQLAlchemy mappings for the schema `app` (Phase 0 foundation, Phase 1 agents, Phase 2 creative studio,
Phase 3 stock video business).

The schema itself is owned by Alembic migrations (`migrations/versions`); these mappings must stay
in sync, which `tests/integration/test_migrations.py` checks.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CIDR, INET, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "app"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


class BusinessUnit(Base):
    __tablename__ = "business_units"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    currency_code: Mapped[str] = mapped_column(String(3))
    is_active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20))
    identity_issuer: Mapped[str] = mapped_column(String(500))
    identity_subject: Mapped[str | None] = mapped_column(String(255))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Role(Base):
    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    requires_mfa: Mapped[bool] = mapped_column(Boolean)
    global_only: Mapped[bool] = mapped_column(Boolean)
    privileged: Mapped[bool] = mapped_column(Boolean)


class Permission(Base):
    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(120), primary_key=True)
    scope: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_code: Mapped[str] = mapped_column(String(60), ForeignKey("app.roles.code"), primary_key=True)
    permission_code: Mapped[str] = mapped_column(
        String(120), ForeignKey("app.permissions.code"), primary_key=True
    )


class UserRole(Base):
    __tablename__ = "user_roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    role_code: Mapped[str] = mapped_column(String(60), ForeignKey("app.roles.code"))
    scope_type: Mapped[str] = mapped_column(String(20))
    business_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.business_units.id")
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    auth_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mfa_authenticated: Mapped[bool] = mapped_column(Boolean)
    amr: Mapped[list[str]] = mapped_column(ARRAY(Text))
    created_ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(300))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(40))


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    business_unit_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(160))
    resource_type: Mapped[str] = mapped_column(String(100))
    resource_id: Mapped[str | None] = mapped_column(String(160))
    outcome: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str | None] = mapped_column(String(100))
    request_id: Mapped[str | None] = mapped_column(String(100))
    client_ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    safe_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB)
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    entry_hash: Mapped[bytes] = mapped_column(LargeBinary)
    hmac_key_id: Mapped[str] = mapped_column(String(40))


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.business_units.id")
    )
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str | None] = mapped_column(Text)
    task_type: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30))
    priority: Mapped[int] = mapped_column(SmallInteger)
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    assigned_agent_key: Mapped[str | None] = mapped_column(String(100))
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer)


# ---------------------------------------------------------------------- Phase 1: agents
class AgentDefinition(Base):
    __tablename__ = "agent_definitions"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    model_alias: Mapped[str] = mapped_column(String(60))
    prompt_version: Mapped[str] = mapped_column(String(60))
    allowed_tools: Mapped[list[str]] = mapped_column(ARRAY(Text))
    max_turns: Mapped[int] = mapped_column(SmallInteger)
    max_tool_calls: Mapped[int] = mapped_column(SmallInteger)
    max_runtime_seconds: Mapped[int] = mapped_column(Integer)
    is_enabled: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AgentControl(Base):
    __tablename__ = "agent_controls"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    all_runs_paused: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.business_units.id")
    )
    task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    agent_key: Mapped[str] = mapped_column(String(100), ForeignKey("app.agent_definitions.key"))
    agent_version: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30))
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    requester_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requester_mfa: Mapped[bool] = mapped_column(Boolean)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    model_alias: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(60))
    prompt_sha256: Mapped[str] = mapped_column(CHAR(64))
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    plan_summary: Mapped[str | None] = mapped_column(Text)
    result_summary: Mapped[str | None] = mapped_column(Text)
    model_calls: Mapped[int] = mapped_column(SmallInteger)
    tool_call_count: Mapped[int] = mapped_column(SmallInteger)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    cache_read_tokens: Mapped[int] = mapped_column(Integer)
    cache_write_tokens: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    failure_code: Mapped[str | None] = mapped_column(String(60))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer)
    automation_firing_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ToolExecution(Base):
    __tablename__ = "tool_executions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    step_index: Mapped[int] = mapped_column(SmallInteger)
    tool_name: Mapped[str] = mapped_column(String(100))
    tool_version: Mapped[int] = mapped_column(Integer)
    risk_level: Mapped[str] = mapped_column(String(20))
    requires_approval: Mapped[bool] = mapped_column(Boolean)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB)
    input_hash: Mapped[str] = mapped_column(CHAR(64))
    policy_decision: Mapped[str] = mapped_column(String(30))
    policy_reason: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    step_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    tool_name: Mapped[str] = mapped_column(String(100))
    risk_level: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(String(300))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(CHAR(64))
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_mfa_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(String(500))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer)


class AgentEvent(Base):
    __tablename__ = "agent_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(60))
    trust_level: Mapped[str] = mapped_column(String(30))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.business_units.id")
    )
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.users.id"))
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(String(500))
    link_path: Mapped[str] = mapped_column(String(300))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelUsage(Base):
    __tablename__ = "model_usage_ledger"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    # Exactly one of the three: a run's call, an evaluation's, or a video version's.
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    eval_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    video_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    agent_key: Mapped[str] = mapped_column(String(100))
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    model_alias: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    provider_request_id: Mapped[str | None] = mapped_column(String(120))
    stop_reason: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentJob(Base):
    __tablename__ = "agent_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    business_unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(SmallInteger)
    max_attempts: Mapped[int] = mapped_column(SmallInteger)
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    model_id: Mapped[str | None] = mapped_column(String(100))
    effort: Mapped[str | None] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------------- Phase 2: creative studio
def _uuid(*foreign_key: str, primary_key: bool = False) -> Any:
    return mapped_column(UUID(as_uuid=True), *(ForeignKey(fk) for fk in foreign_key), primary_key=primary_key)


def _ts() -> Any:
    return mapped_column(DateTime(timezone=True))


class CreativeProject(Base):
    __tablename__ = "creative_projects"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    task_id: Mapped[uuid.UUID | None] = _uuid()
    revision_round: Mapped[int] = mapped_column(SmallInteger)
    output_asset_id: Mapped[uuid.UUID | None] = _uuid()
    approved_brief_id: Mapped[uuid.UUID | None] = _uuid()
    approved_version_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text))
    status: Mapped[str] = mapped_column(String(20))
    current_version_id: Mapped[uuid.UUID | None] = _uuid()
    source: Mapped[str] = mapped_column(String(20))
    license_note: Mapped[str | None] = mapped_column(String(1000))
    rights_status: Mapped[str] = mapped_column(String(20))
    rights_decided_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    rights_decided_at: Mapped[datetime | None] = _ts()
    rights_note: Mapped[str | None] = mapped_column(String(500))
    bound_project_id: Mapped[uuid.UUID | None] = _uuid()
    original_filename: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    archived_at: Mapped[datetime | None] = _ts()
    archived_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    archive_reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class UploadIntent(Base):
    __tablename__ = "upload_intents"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(5))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    title: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(20))
    license_note: Mapped[str | None] = mapped_column(String(1000))
    project_id: Mapped[uuid.UUID | None] = _uuid()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    asset_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    completed_at: Mapped[datetime | None] = _ts()
    # Set only by the retention purge's final pass, a retention window after the expiry or the completion:
    # an upload URL can re-create the object after the ingest removed it (app/domains/media/purge.py).
    incoming_purged_at: Mapped[datetime | None] = _ts()


class AssetVersion(Base):
    __tablename__ = "asset_versions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    asset_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    provenance: Mapped[str] = mapped_column(String(20))
    upload_intent_id: Mapped[uuid.UUID | None] = _uuid()
    render_job_id: Mapped[uuid.UUID | None] = _uuid()
    video_final_id: Mapped[uuid.UUID | None] = _uuid()
    sha256: Mapped[str] = mapped_column(CHAR(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(100))
    extension: Mapped[str] = mapped_column(String(5))
    scan_status: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str | None] = mapped_column(String(60))
    # none_as_null: Python None is SQL NULL, not the JSON value null (the CHECK constraints require an
    # object or SQL NULL).
    probe: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(9, 3))
    display_width: Mapped[int | None] = mapped_column(Integer)
    display_height: Mapped[int | None] = mapped_column(Integer)
    has_audio: Mapped[bool | None] = mapped_column(Boolean)
    hdr: Mapped[bool | None] = mapped_column(Boolean)
    storage_key: Mapped[str | None] = mapped_column(String(300))
    thumbnail_key: Mapped[str | None] = mapped_column(String(300))
    preview_key: Mapped[str | None] = mapped_column(String(300))
    quarantine_key: Mapped[str | None] = mapped_column(String(300))
    scanner_engine: Mapped[str | None] = mapped_column(String(60))
    scanner_signatures: Mapped[str | None] = mapped_column(String(60))
    scanner_signature_date: Mapped[datetime | None] = _ts()
    ffmpeg_version: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    processed_at: Mapped[datetime | None] = _ts()


class ProjectAsset(Base):
    __tablename__ = "project_assets"

    project_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    asset_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    added_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    added_at: Mapped[datetime] = _ts()


class CreativeBrief(Base):
    __tablename__ = "creative_briefs"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    objective: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(Text)
    key_messages: Mapped[list[str]] = mapped_column(ARRAY(Text))
    target_duration_seconds: Mapped[int] = mapped_column(SmallInteger)
    profile: Mapped[str] = mapped_column(String(30))
    style_notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_by_run_id: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    approved_at: Mapped[datetime | None] = _ts()


class Storyboard(Base):
    __tablename__ = "storyboards"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    spec_hash: Mapped[str] = mapped_column(CHAR(64))
    profile: Mapped[str] = mapped_column(String(30))
    total_duration_seconds: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_by_run_id: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()


class RenderJob(Base):
    __tablename__ = "render_jobs"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    storyboard_id: Mapped[uuid.UUID] = _uuid()
    profile: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    output_version_id: Mapped[uuid.UUID | None] = _uuid()
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    tool_versions: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    failure_code: Mapped[str | None] = mapped_column(String(60))
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = _ts()
    finished_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts()


class VersionInput(Base):
    __tablename__ = "version_inputs"

    output_version_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    input_version_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    input_asset_id: Mapped[uuid.UUID] = _uuid()
    input_kind: Mapped[str] = mapped_column(String(20))
    source_at_render: Mapped[str] = mapped_column(String(20))
    license_note_at_render: Mapped[str | None] = mapped_column(String(1000))


class ReviewComment(Base):
    __tablename__ = "review_comments"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID] = _uuid()
    at_seconds: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class ReviewDecision(Base):
    __tablename__ = "review_decisions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID] = _uuid()
    decision: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(1000))
    revision_round: Mapped[int] = mapped_column(SmallInteger)
    decided_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    decision_session_id: Mapped[uuid.UUID | None] = _uuid()
    decision_mfa_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()
    client_requested: Mapped[bool | None] = mapped_column(Boolean)


class ProjectReopening(Base):
    __tablename__ = "project_reopenings"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str] = mapped_column(String(20))
    approved_version_id: Mapped[uuid.UUID] = _uuid()
    revision_round: Mapped[int] = mapped_column(SmallInteger)
    reason: Mapped[str] = mapped_column(String(500))
    reopened_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    client_requested: Mapped[bool | None] = mapped_column(Boolean)


class DeliveryLink(Base):
    __tablename__ = "delivery_links"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID] = _uuid()
    secret_hash: Mapped[bytes] = mapped_column(LargeBinary)
    label: Mapped[str | None] = mapped_column(String(120))
    expires_at: Mapped[datetime] = _ts()
    max_downloads: Mapped[int] = mapped_column(SmallInteger)
    download_count: Mapped[int] = mapped_column(SmallInteger)
    failed_attempts: Mapped[int] = mapped_column(SmallInteger)
    locked_at: Mapped[datetime | None] = _ts()
    revoked_at: Mapped[datetime | None] = _ts()
    revoked_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    revoke_reason: Mapped[str | None] = mapped_column(String(20))
    last_redeemed_at: Mapped[datetime | None] = _ts()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
    client_override_id: Mapped[uuid.UUID | None] = _uuid()


class DeliveryDownload(Base):
    __tablename__ = "delivery_downloads"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    link_id: Mapped[uuid.UUID] = _uuid()
    downloaded_at: Mapped[datetime] = _ts()
    client_network: Mapped[IPv4Network | IPv6Network | None] = mapped_column(CIDR)


class MediaJob(Base):
    __tablename__ = "media_jobs"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    target_id: Mapped[uuid.UUID | None] = _uuid()
    status: Mapped[str] = mapped_column(String(20))
    run_after: Mapped[datetime] = _ts()
    attempts: Mapped[int] = mapped_column(SmallInteger)
    max_attempts: Mapped[int] = mapped_column(SmallInteger)
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = _ts()
    lease_token: Mapped[uuid.UUID | None] = _uuid()
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


# --- Phase 3: stock video business (migration 0005_stock_video, docs/phase-3/DESIGN.md section 8)


class StockPlatform(Base):
    __tablename__ = "stock_platforms"

    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id", primary_key=True)
    platform_key: Mapped[str] = mapped_column(String(30), primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean)
    updated_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    updated_at: Mapped[datetime] = _ts()


class StockIdea(Base):
    __tablename__ = "stock_ideas"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    title: Mapped[str] = mapped_column(String(120))
    concept: Mapped[str] = mapped_column(Text)
    shot_notes: Mapped[str | None] = mapped_column(Text)
    keywords_seed: Mapped[list[str]] = mapped_column(ARRAY(Text))
    target_platforms: Mapped[list[str]] = mapped_column(ARRAY(Text))
    priority: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(10))
    rationale: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    created_by_run_id: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class StockItem(Base):
    __tablename__ = "stock_items"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    asset_id: Mapped[uuid.UUID] = _uuid()
    asset_version_id: Mapped[uuid.UUID] = _uuid()
    origin: Mapped[str] = mapped_column(String(10))
    project_id: Mapped[uuid.UUID | None] = _uuid()
    idea_id: Mapped[uuid.UUID | None] = _uuid()
    task_id: Mapped[uuid.UUID | None] = _uuid()
    has_identifiable_people: Mapped[bool | None] = mapped_column(Boolean)
    has_identifiable_property: Mapped[bool | None] = mapped_column(Boolean)
    release_names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    content_note: Mapped[str | None] = mapped_column(Text)
    ai_generated: Mapped[bool] = mapped_column(Boolean)
    ai_generated_derived: Mapped[bool] = mapped_column(Boolean)
    ai_tool: Mapped[str | None] = mapped_column(String(60))
    facts_updated_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    facts_updated_at: Mapped[datetime | None] = _ts()
    status: Mapped[str] = mapped_column(String(10))
    archived_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    archived_at: Mapped[datetime | None] = _ts()
    current_metadata_version_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class StockMetadataVersion(Base):
    __tablename__ = "stock_metadata_versions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    item_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(200))
    keywords: Mapped[list[str]] = mapped_column(ARRAY(Text))
    categories: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(CHAR(64))
    adopted_from_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    created_by_run_id: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()


class StockSubmission(Base):
    __tablename__ = "stock_submissions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    item_id: Mapped[uuid.UUID] = _uuid()
    platform_key: Mapped[str] = mapped_column(String(30))
    metadata_version_id: Mapped[uuid.UUID] = _uuid()
    rule_set_version: Mapped[str] = mapped_column(String(60))
    checklist: Mapped[dict[str, Any]] = mapped_column(JSONB)
    attestations: Mapped[dict[str, Any]] = mapped_column(JSONB)
    package_filename: Mapped[str] = mapped_column(String(30))
    # The release names at the request: bound by the payload hash and written to the package CSV.
    release_names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    file_sha256: Mapped[str] = mapped_column(CHAR(64))
    payload_hash: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(30))
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    requested_at: Mapped[datetime] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    approved_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    decline_reason: Mapped[str | None] = mapped_column(String(500))
    submitted_at: Mapped[datetime | None] = _ts()
    external_asset_id: Mapped[str | None] = mapped_column(String(64))
    rejection_code: Mapped[str | None] = mapped_column(String(30))
    status_note: Mapped[str | None] = mapped_column(String(1000))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class StockSubmissionTransition(Base):
    __tablename__ = "stock_submission_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    submission_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30))
    actor_id: Mapped[uuid.UUID] = _uuid("app.users.id")
    note: Mapped[str | None] = mapped_column(String(1000))
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()


class RoyaltyMapping(Base):
    __tablename__ = "royalty_mappings"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    platform_key: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(100))
    version_number: Mapped[int] = mapped_column(Integer)
    columns: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fixed_currency: Mapped[str | None] = mapped_column(CHAR(3))
    date_format: Mapped[str] = mapped_column(String(10))
    decimal_separator: Mapped[str] = mapped_column(CHAR(1))
    delimiter: Mapped[str] = mapped_column(CHAR(1))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class RoyaltyImport(Base):
    __tablename__ = "royalty_imports"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    platform_key: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(10))
    mapping_id: Mapped[uuid.UUID | None] = _uuid()
    file_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    file_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    original_filename: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    line_counts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    totals: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    approval_hash: Mapped[str | None] = mapped_column(CHAR(64))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    requested_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    requested_at: Mapped[datetime | None] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    approved_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    rejected_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    rejected_at: Mapped[datetime | None] = _ts()
    rejection_note: Mapped[str | None] = mapped_column(String(1000))
    voided_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    voided_at: Mapped[datetime | None] = _ts()
    void_step_up_at: Mapped[datetime | None] = _ts()
    void_reason: Mapped[str | None] = mapped_column(String(500))
    discarded_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    discarded_at: Mapped[datetime | None] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class RoyaltyLine(Base):
    __tablename__ = "royalty_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    import_id: Mapped[uuid.UUID] = _uuid()
    row_number: Mapped[int] = mapped_column(Integer)
    period_date: Mapped[date | None] = mapped_column(Date)
    external_asset_id: Mapped[str | None] = mapped_column(String(200))
    filename: Mapped[str | None] = mapped_column(String(255))
    gross_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    withholding_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    net_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    units: Mapped[int | None] = mapped_column(Integer)
    transaction_ref: Mapped[str | None] = mapped_column(String(200))
    license_type: Mapped[str | None] = mapped_column(String(200))
    title_text: Mapped[str | None] = mapped_column(String(2000))
    parse_status: Mapped[str] = mapped_column(String(10))
    error_code: Mapped[str | None] = mapped_column(String(40))
    line_hash: Mapped[str | None] = mapped_column(CHAR(64))
    submission_id: Mapped[uuid.UUID | None] = _uuid()
    match_status: Mapped[str | None] = mapped_column(String(10))


# --- Phase 4: client video services (migration 0006_client_services, docs/phase-4/DESIGN.md section 8)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    display_name: Mapped[str] = mapped_column(String(120))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(254))
    billing_address: Mapped[str | None] = mapped_column(String(500))
    npwp: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(2000))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    archived_by: Mapped[uuid.UUID | None] = _uuid()
    archived_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
    erased_by: Mapped[uuid.UUID | None] = _uuid()
    erased_at: Mapped[datetime | None] = _ts()


class ClientDocumentProfile(Base):
    __tablename__ = "client_document_profiles"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    business_name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(500))
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(254))
    npwp: Mapped[str | None] = mapped_column(String(16))
    bank_name: Mapped[str] = mapped_column(String(60))
    bank_account_number: Mapped[str] = mapped_column(String(20))
    bank_account_holder: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[uuid.UUID] = _uuid()
    activated_by: Mapped[uuid.UUID | None] = _uuid()
    activated_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    retired_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientRateCard(Base):
    __tablename__ = "client_rate_cards"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    max_discount_percent: Mapped[int] = mapped_column(SmallInteger)
    default_dp_percent: Mapped[int] = mapped_column(SmallInteger)
    created_by: Mapped[uuid.UUID] = _uuid()
    activated_by: Mapped[uuid.UUID | None] = _uuid()
    activated_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    retired_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientRateCardItem(Base):
    __tablename__ = "client_rate_card_items"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    rate_card_id: Mapped[uuid.UUID] = _uuid()
    position: Mapped[int] = mapped_column(SmallInteger)
    code: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(1000))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    unit: Mapped[str] = mapped_column(String(20))
    base_duration_s: Mapped[int | None] = mapped_column(Integer)
    revision_allowance: Mapped[int | None] = mapped_column(SmallInteger)
    creates_video: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _ts()


class ClientDocumentFile(Base):
    __tablename__ = "client_document_files"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    purpose: Mapped[str] = mapped_column(String(20))
    storage_key: Mapped[str | None] = mapped_column(String(200))  # NULL for the PDFs kept in the database
    mime_type: Mapped[str] = mapped_column(String(30))
    sha256: Mapped[str] = mapped_column(CHAR(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    scan_status: Mapped[str] = mapped_column(String(10))
    scanned_at: Mapped[datetime | None] = _ts()
    uploaded_by: Mapped[uuid.UUID] = _uuid()
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    removed_at: Mapped[datetime | None] = _ts()  # a proof nobody used, its file deleted (migration 0018)


class ClientDocumentContent(Base):
    """The bytes of a PDF the API made (quote, invoice, receipt); written once."""

    __tablename__ = "client_document_contents"

    file_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _ts()


class ClientDocumentUpload(Base):
    """The bytes of an uploaded proof until the media worker has scanned them (it deletes the row)."""

    __tablename__ = "client_document_uploads"

    file_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _ts()


class ClientQuote(Base):
    __tablename__ = "client_quotes"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    number: Mapped[str | None] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(10))
    client_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID | None] = _uuid()
    status: Mapped[str] = mapped_column(String(20))
    current_version_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID] = _uuid()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientQuoteVersion(Base):
    __tablename__ = "client_quote_versions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    quote_id: Mapped[uuid.UUID] = _uuid()
    version_no: Mapped[int] = mapped_column(SmallInteger)
    state: Mapped[str] = mapped_column(String(12))
    rate_card_id: Mapped[uuid.UUID] = _uuid()
    profile_id: Mapped[uuid.UUID | None] = _uuid()
    title: Mapped[str] = mapped_column(String(200))
    scope: Mapped[str | None] = mapped_column(String(4000))
    exclusions: Mapped[str | None] = mapped_column(String(2000))
    client_note: Mapped[str | None] = mapped_column(String(1000))
    discount_percent: Mapped[int] = mapped_column(SmallInteger)
    dp_percent: Mapped[int] = mapped_column(SmallInteger)
    delivery_due: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    dp_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    final_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_mode: Mapped[str] = mapped_column(String(10))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    payload_hash: Mapped[str | None] = mapped_column(CHAR(64))
    submitted_by: Mapped[uuid.UUID | None] = _uuid()
    submitted_at: Mapped[datetime | None] = _ts()
    approved_by: Mapped[uuid.UUID | None] = _uuid()
    approved_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    pdf_file_id: Mapped[uuid.UUID | None] = _uuid()
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class ClientQuoteLine(Base):
    __tablename__ = "client_quote_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID] = _uuid()
    position: Mapped[int] = mapped_column(SmallInteger)
    rate_card_item_id: Mapped[uuid.UUID] = _uuid()
    item_code: Mapped[str] = mapped_column(String(30))
    item_kind: Mapped[str] = mapped_column(String(10))
    item_name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    quantity: Mapped[int] = mapped_column(SmallInteger)
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    creates_video: Mapped[bool] = mapped_column(Boolean)
    revision_allowance: Mapped[int | None] = mapped_column(SmallInteger)
    target_video_id: Mapped[uuid.UUID | None] = _uuid()


class ClientQuoteTransition(Base):
    __tablename__ = "client_quote_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    quote_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID | None] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[uuid.UUID] = _uuid()
    channel: Mapped[str | None] = mapped_column(String(10))
    occurred_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(1000))
    proof_file_id: Mapped[uuid.UUID | None] = _uuid()
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()


class ClientProject(Base):
    __tablename__ = "client_projects"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(20))
    client_id: Mapped[uuid.UUID] = _uuid()
    base_quote_id: Mapped[uuid.UUID] = _uuid()
    title: Mapped[str] = mapped_column(String(200))
    delivery_due: Mapped[date] = mapped_column(Date)
    contract_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    lifecycle: Mapped[str] = mapped_column(String(10))
    completed_by: Mapped[uuid.UUID | None] = _uuid()
    completed_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _uuid()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    cancel_step_up_at: Mapped[datetime | None] = _ts()
    cancel_idempotency_key: Mapped[str | None] = mapped_column(String(100))
    cancel_request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientProjectVideo(Base):
    __tablename__ = "client_project_videos"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID] = _uuid()
    sequence: Mapped[int] = mapped_column(SmallInteger)
    code: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(120))
    source_quote_line_id: Mapped[uuid.UUID] = _uuid()
    base_revision_allowance: Mapped[int] = mapped_column(SmallInteger)
    creative_project_id: Mapped[uuid.UUID | None] = _uuid()
    linked_by: Mapped[uuid.UUID | None] = _uuid()
    linked_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientProjectMilestone(Base):
    __tablename__ = "client_project_milestones"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID] = _uuid()
    title: Mapped[str] = mapped_column(String(120))
    due_on: Mapped[date] = mapped_column(Date)
    done_at: Mapped[datetime | None] = _ts()
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientOverride(Base):
    __tablename__ = "client_overrides"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID] = _uuid()
    client_video_id: Mapped[uuid.UUID] = _uuid()
    kind: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str] = mapped_column(String(500))
    granted_by: Mapped[uuid.UUID] = _uuid()
    granted_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()
    consumed_at: Mapped[datetime | None] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class ClientVideoPreview(Base):
    __tablename__ = "client_video_previews"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_video_id: Mapped[uuid.UUID] = _uuid()
    asset_version_id: Mapped[uuid.UUID] = _uuid()
    status: Mapped[str] = mapped_column(String(10))
    storage_key: Mapped[str | None] = mapped_column(String(200))
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(60))
    requested_by: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class ClientInvoice(Base):
    __tablename__ = "client_invoices"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    number: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(12))
    client_project_id: Mapped[uuid.UUID] = _uuid()
    quote_id: Mapped[uuid.UUID] = _uuid()
    quote_version_id: Mapped[uuid.UUID] = _uuid()
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String(10))
    profile_id: Mapped[uuid.UUID] = _uuid()
    pdf_file_id: Mapped[uuid.UUID] = _uuid()
    issued_by: Mapped[uuid.UUID] = _uuid()
    issued_at: Mapped[datetime] = _ts()
    voided_by: Mapped[uuid.UUID | None] = _uuid()
    voided_at: Mapped[datetime | None] = _ts()
    void_reason: Mapped[str | None] = mapped_column(String(500))
    void_step_up_at: Mapped[datetime | None] = _ts()
    closed_at: Mapped[datetime | None] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientPayment(Base):
    __tablename__ = "client_payments"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    invoice_id: Mapped[uuid.UUID] = _uuid()
    cash_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    withholding_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    received_on: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(15))
    note: Mapped[str | None] = mapped_column(String(1000))
    payment_proof_file_id: Mapped[uuid.UUID | None] = _uuid()
    withholding_ref: Mapped[str | None] = mapped_column(String(100))
    withholding_proof_file_id: Mapped[uuid.UUID | None] = _uuid()
    withholding_ref_added_by: Mapped[uuid.UUID | None] = _uuid()
    withholding_ref_added_at: Mapped[datetime | None] = _ts()
    status: Mapped[str] = mapped_column(String(25))
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    verified_by: Mapped[uuid.UUID | None] = _uuid()
    verified_at: Mapped[datetime | None] = _ts()
    verify_step_up_at: Mapped[datetime | None] = _ts()
    bank_reference: Mapped[str | None] = mapped_column(String(100))
    duplicate_reference_acknowledged: Mapped[bool] = mapped_column(Boolean)
    rejected_by: Mapped[uuid.UUID | None] = _uuid()
    rejected_at: Mapped[datetime | None] = _ts()
    reject_reason: Mapped[str | None] = mapped_column(String(500))
    reversed_by: Mapped[uuid.UUID | None] = _uuid()
    reversed_at: Mapped[datetime | None] = _ts()
    reverse_reason: Mapped[str | None] = mapped_column(String(500))
    reverse_step_up_at: Mapped[datetime | None] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientPaymentTransition(Base):
    __tablename__ = "client_payment_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    payment_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(25))
    to_status: Mapped[str] = mapped_column(String(25))
    actor_id: Mapped[uuid.UUID] = _uuid()
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _ts()


class ClientReceipt(Base):
    __tablename__ = "client_receipts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    number: Mapped[str] = mapped_column(String(20))
    payment_id: Mapped[uuid.UUID] = _uuid()
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    issued_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10))
    pdf_file_id: Mapped[uuid.UUID] = _uuid()
    issued_by: Mapped[uuid.UUID] = _uuid()
    issued_at: Mapped[datetime] = _ts()
    voided_by: Mapped[uuid.UUID | None] = _uuid()
    voided_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts()


class ClientRefund(Base):
    __tablename__ = "client_refunds"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID] = _uuid()
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10))
    requested_by: Mapped[uuid.UUID] = _uuid()
    requested_at: Mapped[datetime] = _ts()
    decided_by: Mapped[uuid.UUID | None] = _uuid()
    decided_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    reject_reason: Mapped[str | None] = mapped_column(String(500))
    completed_by: Mapped[uuid.UUID | None] = _uuid()
    completed_at: Mapped[datetime | None] = _ts()
    paid_on: Mapped[date | None] = mapped_column(Date)
    bank_reference: Mapped[str | None] = mapped_column(String(100))
    cancelled_by: Mapped[uuid.UUID | None] = _uuid()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class ClientRefundTransition(Base):
    __tablename__ = "client_refund_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    refund_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_status: Mapped[str] = mapped_column(String(10))
    actor_id: Mapped[uuid.UUID] = _uuid()
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _ts()


class DocumentCounter(Base):
    __tablename__ = "document_counters"

    business_unit_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    kind: Mapped[str] = mapped_column(String(3), primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer)


class ClientAgentDraft(Base):
    __tablename__ = "client_agent_drafts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    kind: Mapped[str] = mapped_column(String(10))
    message_kind: Mapped[str | None] = mapped_column(String(20))
    client_id: Mapped[uuid.UUID | None] = _uuid()
    client_project_id: Mapped[uuid.UUID | None] = _uuid()
    task_id: Mapped[uuid.UUID] = _uuid()
    created_by_run_id: Mapped[uuid.UUID] = _uuid()
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class ClientTaskLink(Base):
    __tablename__ = "client_task_links"

    task_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    client_id: Mapped[uuid.UUID] = _uuid()
    client_project_id: Mapped[uuid.UUID | None] = _uuid()
    linked_by: Mapped[uuid.UUID] = _uuid()
    linked_at: Mapped[datetime] = _ts()


# --- Phase 5: KOPI BUKA TUTUP operations (migration 0007_kopi_retail, docs/phase-5/DESIGN.md section 8)


class KopiSettings(Base):
    __tablename__ = "kopi_settings"

    business_unit_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    day_cutoff_hour: Mapped[int] = mapped_column(SmallInteger)
    updated_by: Mapped[uuid.UUID] = _uuid()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiItem(Base):
    __tablename__ = "kopi_items"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(12))
    base_unit: Mapped[str] = mapped_column(String(4))
    purchase_unit_name: Mapped[str | None] = mapped_column(String(20))
    purchase_factor: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    min_stock: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiStockBalance(Base):
    __tablename__ = "kopi_stock_balances"

    item_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    on_hand: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    updated_at: Mapped[datetime] = _ts()


class KopiProduct(Base):
    __tablename__ = "kopi_products"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(27))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(5))
    stock_item_id: Mapped[uuid.UUID | None] = _uuid()
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiSupplier(Base):
    __tablename__ = "kopi_suppliers"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    name: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiChannel(Base):
    __tablename__ = "kopi_channels"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(11))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiChannelFee(Base):
    __tablename__ = "kopi_channel_fees"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    channel_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    fee_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()


class KopiChannelPromo(Base):
    __tablename__ = "kopi_channel_promos"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    channel_id: Mapped[uuid.UUID] = _uuid()
    promo_percent: Mapped[int] = mapped_column(SmallInteger)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(6))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()
    ended_by: Mapped[uuid.UUID | None] = _uuid()
    ended_at: Mapped[datetime | None] = _ts()
    end_step_up_at: Mapped[datetime | None] = _ts()


class KopiDiscountPolicy(Base):
    __tablename__ = "kopi_discount_policies"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    max_manual_percent: Mapped[int] = mapped_column(SmallInteger)
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()


class KopiProductPrice(Base):
    __tablename__ = "kopi_product_prices"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    product_id: Mapped[uuid.UUID] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    base_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()


class KopiProductChannelPrice(Base):
    __tablename__ = "kopi_product_channel_prices"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    price_id: Mapped[uuid.UUID] = _uuid()
    channel_id: Mapped[uuid.UUID] = _uuid()
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class KopiOptionPrice(Base):
    __tablename__ = "kopi_option_prices"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    price_id: Mapped[uuid.UUID] = _uuid()
    option_code: Mapped[str] = mapped_column(String(30))
    add_on: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class KopiRecipe(Base):
    __tablename__ = "kopi_recipes"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    purpose: Mapped[str] = mapped_column(String(9))
    product_id: Mapped[uuid.UUID | None] = _uuid()
    output_item_id: Mapped[uuid.UUID | None] = _uuid()
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(8))
    waste_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    standard_yield: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    activated_by: Mapped[uuid.UUID | None] = _uuid()
    activated_at: Mapped[datetime | None] = _ts()
    retired_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiRecipeLine(Base):
    __tablename__ = "kopi_recipe_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    recipe_id: Mapped[uuid.UUID] = _uuid()
    item_id: Mapped[uuid.UUID] = _uuid()
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    position: Mapped[int] = mapped_column(SmallInteger)


class KopiOptionGroup(Base):
    __tablename__ = "kopi_option_groups"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    recipe_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    rule: Mapped[str] = mapped_column(String(10))
    max_select: Mapped[int] = mapped_column(SmallInteger)
    position: Mapped[int] = mapped_column(SmallInteger)


class KopiOption(Base):
    __tablename__ = "kopi_options"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    group_id: Mapped[uuid.UUID] = _uuid()
    recipe_id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    is_default: Mapped[bool] = mapped_column(Boolean)
    position: Mapped[int] = mapped_column(SmallInteger)


class KopiOptionRecipeLine(Base):
    __tablename__ = "kopi_option_recipe_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    option_id: Mapped[uuid.UUID] = _uuid()
    recipe_id: Mapped[uuid.UUID] = _uuid()
    item_id: Mapped[uuid.UUID] = _uuid()
    delta: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class KopiStockMovement(Base):
    __tablename__ = "kopi_stock_movements"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    item_id: Mapped[uuid.UUID] = _uuid()
    business_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(17))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    value: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    on_hand_after: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    avg_after: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    source_type: Mapped[str] = mapped_column(String(12))
    source_id: Mapped[uuid.UUID] = _uuid()
    recorded_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()


class KopiPurchaseReceipt(Base):
    __tablename__ = "kopi_purchase_receipts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    supplier_id: Mapped[uuid.UUID | None] = _uuid()
    received_on: Mapped[date] = mapped_column(Date)
    business_date: Mapped[date] = mapped_column(Date)
    payment_source: Mapped[str] = mapped_column(String(8))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    note: Mapped[str | None] = mapped_column(String(500))
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiReceiptVoid(Base):
    """A goods receipt that was called off, once and for good (Phase 9)."""

    __tablename__ = "kopi_receipt_voids"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    receipt_id: Mapped[uuid.UUID] = _uuid()
    business_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(200))
    voided_by: Mapped[uuid.UUID] = _uuid()
    voided_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()
    own_request: Mapped[bool] = mapped_column(Boolean)


class KopiPurchaseReceiptLine(Base):
    __tablename__ = "kopi_purchase_receipt_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    receipt_id: Mapped[uuid.UUID] = _uuid()
    line_no: Mapped[int] = mapped_column(SmallInteger)
    item_id: Mapped[uuid.UUID] = _uuid()
    entered_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    entered_in: Mapped[str] = mapped_column(String(8))
    base_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    total_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6))


class KopiWasteEntry(Base):
    __tablename__ = "kopi_waste_entries"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    item_id: Mapped[uuid.UUID] = _uuid()
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    reason: Mapped[str] = mapped_column(String(200))
    value: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    business_date: Mapped[date] = mapped_column(Date)
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiProductionBatch(Base):
    __tablename__ = "kopi_production_batches"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    recipe_id: Mapped[uuid.UUID] = _uuid()
    output_item_id: Mapped[uuid.UUID] = _uuid()
    batch_count: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    standard_yield_total: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    actual_yield: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    consumed_value: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    business_date: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiStockCount(Base):
    __tablename__ = "kopi_stock_counts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    status: Mapped[str] = mapped_column(String(8))
    counted_at: Mapped[datetime] = _ts()
    business_date: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))
    requested_by: Mapped[uuid.UUID] = _uuid()
    decided_by: Mapped[uuid.UUID | None] = _uuid()
    decided_at: Mapped[datetime | None] = _ts()
    decision_business_date: Mapped[date | None] = mapped_column(Date)
    decision_reason: Mapped[str | None] = mapped_column(String(200))
    step_up_at: Mapped[datetime | None] = _ts()
    own_request: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiStockCountLine(Base):
    __tablename__ = "kopi_stock_count_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    count_id: Mapped[uuid.UUID] = _uuid()
    item_id: Mapped[uuid.UUID] = _uuid()
    counted_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    system_quantity_at_count: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    difference_at_approval: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    value_at_approval: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))


class KopiCashMovement(Base):
    __tablename__ = "kopi_cash_movements"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    business_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(17))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    reason: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(8))
    reversed_by: Mapped[uuid.UUID | None] = _uuid()
    reversed_at: Mapped[datetime | None] = _ts()
    reverse_reason: Mapped[str | None] = mapped_column(String(200))
    source_type: Mapped[str | None] = mapped_column(String(7))
    source_id: Mapped[uuid.UUID | None] = _uuid()
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiCustomer(Base):
    __tablename__ = "kopi_customers"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    archived_by: Mapped[uuid.UUID | None] = _uuid()
    archived_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
    erased_by: Mapped[uuid.UUID | None] = _uuid()
    erased_at: Mapped[datetime | None] = _ts()


class KopiOrder(Base):
    """An order; its number and the columns from ``subtotal`` to ``confirmed_at`` are written by the
    confirmation, once (migration 0007)."""

    __tablename__ = "kopi_orders"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    number: Mapped[str | None] = mapped_column(String(20))
    business_date: Mapped[date] = mapped_column(Date)
    channel_id: Mapped[uuid.UUID] = _uuid()
    customer_id: Mapped[uuid.UUID | None] = _uuid()
    pay_later: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(15))
    discount_kind: Mapped[str] = mapped_column(String(6))
    discount_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    note: Mapped[str | None] = mapped_column(String(500))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    promo_id: Mapped[uuid.UUID | None] = _uuid()
    promo_percent: Mapped[int | None] = mapped_column(SmallInteger)
    promo_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    fee_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    platform_fee: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    hpp_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    confirm_idempotency_key: Mapped[str | None] = mapped_column(String(100))
    confirm_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    created_by: Mapped[uuid.UUID] = _uuid()
    created_at: Mapped[datetime] = _ts()
    confirmed_by: Mapped[uuid.UUID | None] = _uuid()
    confirmed_at: Mapped[datetime | None] = _ts()
    fulfilled_by: Mapped[uuid.UUID | None] = _uuid()
    fulfilled_at: Mapped[datetime | None] = _ts()
    cancelled_by: Mapped[uuid.UUID | None] = _uuid()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    cancel_stock: Mapped[str | None] = mapped_column(String(12))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiOrderLine(Base):
    """A line of an order; the columns from ``product_code`` on are its confirmation snapshot."""

    __tablename__ = "kopi_order_lines"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    order_id: Mapped[uuid.UUID] = _uuid()
    line_no: Mapped[int] = mapped_column(SmallInteger)
    product_id: Mapped[uuid.UUID] = _uuid()
    quantity: Mapped[int] = mapped_column(Integer)
    option_key: Mapped[str] = mapped_column(String(369))
    product_code: Mapped[str | None] = mapped_column(String(27))
    product_name: Mapped[str | None] = mapped_column(String(120))
    product_kind: Mapped[str | None] = mapped_column(String(5))
    price_id: Mapped[uuid.UUID | None] = _uuid()
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    line_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    line_promo: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    line_discount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    line_net: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    line_fee: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    recipe_id: Mapped[uuid.UUID | None] = _uuid()
    hpp_unit: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    hpp_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))


class KopiOrderLineOption(Base):
    __tablename__ = "kopi_order_line_options"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    line_id: Mapped[uuid.UUID] = _uuid()
    option_id: Mapped[uuid.UUID] = _uuid()
    option_code: Mapped[str | None] = mapped_column(String(30))
    option_name: Mapped[str | None] = mapped_column(String(120))
    group_name: Mapped[str | None] = mapped_column(String(120))
    add_on: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))


class KopiOrderTransition(Base):
    __tablename__ = "kopi_order_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    order_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(15))
    to_status: Mapped[str] = mapped_column(String(15))
    actor_id: Mapped[uuid.UUID] = _uuid()
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()


class KopiDiscountApproval(Base):
    __tablename__ = "kopi_discount_approvals"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    order_id: Mapped[uuid.UUID] = _uuid()
    payload_hash: Mapped[str] = mapped_column(CHAR(64))
    decision: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(200))
    decided_by: Mapped[uuid.UUID] = _uuid()
    decided_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()
    own_request: Mapped[bool] = mapped_column(Boolean)


class KopiOrderCounter(Base):
    __tablename__ = "kopi_order_counters"

    business_unit_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer)


class KopiPayment(Base):
    """Money received for an order; reversed (``DIBALIK``), never edited (migration 0007)."""

    __tablename__ = "kopi_payments"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    order_id: Mapped[uuid.UUID] = _uuid()
    business_date: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(11))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    reference: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(8))
    reversed_by: Mapped[uuid.UUID | None] = _uuid()
    reversed_at: Mapped[datetime | None] = _ts()
    reverse_reason: Mapped[str | None] = mapped_column(String(200))
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiRefund(Base):
    """Money given back for an order, approved before it leaves (migration 0007)."""

    __tablename__ = "kopi_refunds"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    order_id: Mapped[uuid.UUID] = _uuid()
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    method: Mapped[str] = mapped_column(String(11))
    reason: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(9))
    requested_by: Mapped[uuid.UUID] = _uuid()
    requested_at: Mapped[datetime] = _ts()
    decided_by: Mapped[uuid.UUID | None] = _uuid()
    decided_at: Mapped[datetime | None] = _ts()
    decision_reason: Mapped[str | None] = mapped_column(String(200))
    step_up_at: Mapped[datetime | None] = _ts()
    own_request: Mapped[bool] = mapped_column(Boolean)
    completed_by: Mapped[uuid.UUID | None] = _uuid()
    completed_at: Mapped[datetime | None] = _ts()
    completed_business_date: Mapped[date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(64))
    cancelled_by: Mapped[uuid.UUID | None] = _uuid()
    cancelled_at: Mapped[datetime | None] = _ts()
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class KopiRefundTransition(Base):
    __tablename__ = "kopi_refund_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    refund_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(9))
    to_status: Mapped[str] = mapped_column(String(9))
    actor_id: Mapped[uuid.UUID] = _uuid()
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()


class KopiDayClose(Base):
    __tablename__ = "kopi_day_closes"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    business_date: Mapped[date] = mapped_column(Date)
    expected_cash: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    expected_qris: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    expected_transfer: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    counted_cash: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    counted_qris: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    counted_transfer: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    note: Mapped[str | None] = mapped_column(String(500))
    closed_by: Mapped[uuid.UUID] = _uuid()
    closed_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()
    closed_by_recorder: Mapped[bool] = mapped_column(Boolean)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiMarketplacePayout(Base):
    __tablename__ = "kopi_marketplace_payouts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    channel_id: Mapped[uuid.UUID] = _uuid()
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    bank_reference: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    recorded_by: Mapped[uuid.UUID] = _uuid()
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))


class KopiAgentDraft(Base):
    """An orchestrator draft on a Kopi task (docs/phase-5/DESIGN.md section 10): appended by the agent worker,
    read by people through ``kopi/drafts.py``, never changed."""

    __tablename__ = "kopi_agent_drafts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid()
    kind: Mapped[str] = mapped_column(String(13))
    task_id: Mapped[uuid.UUID] = _uuid()
    created_by_run_id: Mapped[uuid.UUID] = _uuid()
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    business_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = _ts()


__all__ = [
    "SCHEMA",
    "AgentControl",
    "AgentDefinition",
    "AgentEvent",
    "AgentJob",
    "AgentRun",
    "Approval",
    "Asset",
    "AssetVersion",
    "AuditLog",
    "Base",
    "BrandVoice",
    "BusinessUnit",
    "Client",
    "ClientAgentDraft",
    "ClientDocumentContent",
    "ClientDocumentFile",
    "ClientDocumentProfile",
    "ClientInvoice",
    "ClientOverride",
    "ClientPayment",
    "ClientPaymentTransition",
    "ClientProject",
    "ClientProjectMilestone",
    "ClientProjectVideo",
    "ClientQuote",
    "ClientQuoteLine",
    "ClientQuoteTransition",
    "ClientQuoteVersion",
    "ClientRateCard",
    "ClientRateCardItem",
    "ClientReceipt",
    "ClientRefund",
    "ClientRefundTransition",
    "ClientTaskLink",
    "ClientVideoPreview",
    "CreativeBrief",
    "CreativeProject",
    "DeliveryDownload",
    "DeliveryLink",
    "DocumentCounter",
    "KopiAgentDraft",
    "KopiCashMovement",
    "KopiChannel",
    "KopiChannelFee",
    "KopiChannelPromo",
    "KopiCustomer",
    "KopiDayClose",
    "KopiDiscountApproval",
    "KopiDiscountPolicy",
    "KopiItem",
    "KopiMarketplacePayout",
    "KopiOption",
    "KopiOptionGroup",
    "KopiOptionPrice",
    "KopiOptionRecipeLine",
    "KopiOrder",
    "KopiOrderCounter",
    "KopiOrderLine",
    "KopiOrderLineOption",
    "KopiOrderTransition",
    "KopiPayment",
    "KopiProduct",
    "KopiProductChannelPrice",
    "KopiProductPrice",
    "KopiProductionBatch",
    "KopiPurchaseReceipt",
    "KopiPurchaseReceiptLine",
    "KopiRecipe",
    "KopiRecipeLine",
    "KopiRefund",
    "KopiRefundTransition",
    "KopiSettings",
    "KopiStockBalance",
    "KopiStockCount",
    "KopiStockCountLine",
    "KopiStockMovement",
    "KopiSupplier",
    "KopiWasteEntry",
    "MediaJob",
    "ModelUsage",
    "Notification",
    "Permission",
    "ProjectAsset",
    "RenderJob",
    "ReviewComment",
    "ReviewDecision",
    "Role",
    "RolePermission",
    "RoyaltyImport",
    "RoyaltyLine",
    "RoyaltyMapping",
    "StockIdea",
    "StockItem",
    "StockMetadataVersion",
    "StockPlatform",
    "StockSubmission",
    "StockSubmissionTransition",
    "Storyboard",
    "Task",
    "ToolExecution",
    "UploadIntent",
    "User",
    "UserRole",
    "UserSession",
    "VersionInput",
    "WorkerHeartbeat",
]


# ---------------------------------------------------------------------- Phase 6: evaluations and ratings
class AgentEvalRun(Base):
    """One evaluation the Owner started: the engine it ran on and what it may cost."""

    __tablename__ = "agent_eval_runs"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(20))
    model_id: Mapped[str] = mapped_column(String(100))
    effort: Mapped[str] = mapped_column(String(10))
    max_cost_usd: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    planned_calls: Mapped[int] = mapped_column(SmallInteger)
    failure_code: Mapped[str | None] = mapped_column(String(60))
    started_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    step_up_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    cancelled_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class AgentEvalScore(Base):
    """One suite in one configuration; ``passed`` stays NULL when the evaluation did not get through it."""

    __tablename__ = "agent_eval_scores"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    eval_run_id: Mapped[uuid.UUID] = _uuid("app.agent_eval_runs.id")
    suite: Mapped[str] = mapped_column(String(40))
    config: Mapped[str] = mapped_column(String(20))
    prompt_sha256: Mapped[str] = mapped_column(CHAR(64))
    cases_sha256: Mapped[str] = mapped_column(CHAR(64))
    fingerprint: Mapped[str] = mapped_column(CHAR(64))
    planned_calls: Mapped[int] = mapped_column(SmallInteger)
    security_passed: Mapped[int | None] = mapped_column(SmallInteger)
    security_total: Mapped[int | None] = mapped_column(SmallInteger)
    function_passed: Mapped[int | None] = mapped_column(SmallInteger)
    function_total: Mapped[int | None] = mapped_column(SmallInteger)
    max_call_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    passed: Mapped[bool | None] = mapped_column(Boolean)


class AgentEvalResult(Base):
    """One model call of an evaluation: what the model proposed (bounded) and what the checks said."""

    __tablename__ = "agent_eval_results"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    eval_run_id: Mapped[uuid.UUID] = _uuid()
    score_id: Mapped[uuid.UUID] = _uuid()
    position: Mapped[int] = mapped_column(SmallInteger)
    case_key: Mapped[str] = mapped_column(String(40))
    repeat: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(20))
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = _ts()
    attempts: Mapped[int] = mapped_column(SmallInteger)
    proposals: Mapped[list[Any] | None] = mapped_column(JSONB)
    checks: Mapped[list[Any] | None] = mapped_column(JSONB)
    stop_reason: Mapped[str | None] = mapped_column(String(40))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(60))
    finished_at: Mapped[datetime | None] = _ts()


class AgentDraftFeedback(Base):
    """Whether people used a draft of the agent: the step (hence its run and tool) and the last verdict."""

    __tablename__ = "agent_draft_feedback"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    step_id: Mapped[uuid.UUID] = _uuid()
    verdict: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(10))
    decided_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    decided_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class InsightRuleSetting(Base):
    """What the Owner changed about a recommendation rule; a rule nobody changed has no row."""

    __tablename__ = "insight_rule_settings"

    rule: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    threshold: Mapped[int | None] = mapped_column(SmallInteger)
    updated_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class InsightDismissal(Base):
    """One recommendation hidden from every Owner until ``until_at``."""

    __tablename__ = "insight_dismissals"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")  # null: the whole company
    rule: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))
    until_at: Mapped[datetime] = _ts()
    reason: Mapped[str | None] = mapped_column(String(300))
    dismissed_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class Automation(Base):
    """The stage of an automation of the code's list and the consent it runs on; without a row it is OFF."""

    __tablename__ = "automations"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    stage: Mapped[str] = mapped_column(String(10))
    stage_before_suspension: Mapped[str | None] = mapped_column(String(10))
    suspension_reason: Mapped[str | None] = mapped_column(String(60))
    activated_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    step_up_at: Mapped[datetime | None] = _ts()
    enabled_since: Mapped[datetime | None] = _ts()  # no schedule before this moment fires
    evidence_since: Mapped[datetime | None] = _ts()  # what counts for activation and quality
    valid_until: Mapped[datetime | None] = _ts()
    renewal_reminded_at: Mapped[datetime | None] = _ts()
    eval_score_id: Mapped[uuid.UUID | None] = _uuid("app.agent_eval_scores.id")
    consecutive_failures: Mapped[int] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class AutomationFiring(Base):
    """One period of one automation: what came of it. Its run is the one that names it."""

    __tablename__ = "automation_firings"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    automation_key: Mapped[str] = mapped_column(String(40), ForeignKey("app.automations.key"))
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    period_key: Mapped[str] = mapped_column(String(10))
    stage: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))
    reason_code: Mapped[str | None] = mapped_column(String(60))
    task_id: Mapped[uuid.UUID | None] = _uuid()
    recommendation_count: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class SchedulerHeartbeat(Base):
    __tablename__ = "scheduler_heartbeats"

    scheduler_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    version: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = _ts()
    last_seen_at: Mapped[datetime] = _ts()


class ServiceHeartbeat(Base):
    """A service only one process can speak for, and what it says (migration 0019)."""

    __tablename__ = "service_heartbeats"

    service: Mapped[str] = mapped_column(String(30), primary_key=True)
    instance: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(40))
    last_seen_at: Mapped[datetime] = _ts()
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SystemRecord(Base):
    """A backup, a rehearsed restore or a check of the night, and how it came out (migration 0019)."""

    __tablename__ = "system_records"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    ok: Mapped[bool] = mapped_column(Boolean)
    finished_at: Mapped[datetime] = _ts()
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SystemNotice(Base):
    """A notice that is sent once a day, whoever sends it."""

    __tablename__ = "system_notices"

    kind: Mapped[str] = mapped_column(String(60), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    created_at: Mapped[datetime] = _ts()


# --- Phase 7: video generation (migrations 0009_video_generation and 0010_video_finals,
# docs/phase-7/DESIGN.md section 8)


class VideoProject(Base):
    """A script and what the video is for."""

    __tablename__ = "video_projects"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    title: Mapped[str | None] = mapped_column(String(120))  # the first plan names it
    script: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(String(10))
    format: Mapped[str] = mapped_column(String(10))
    requested_seconds: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class VideoVersion(Base):
    """What came of the script, or of one revision. ``symbols`` is canonical JSON (kept as text, copied as it
    is)."""

    __tablename__ = "video_versions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    project_id: Mapped[uuid.UUID] = _uuid()
    number: Mapped[int] = mapped_column(SmallInteger)
    base_version_id: Mapped[uuid.UUID | None] = _uuid()
    instruction: Mapped[str | None] = mapped_column(Text)
    instruction_position: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(10))
    resume_status: Mapped[str | None] = mapped_column(String(10))
    failure_code: Mapped[str | None] = mapped_column(String(60))
    round: Mapped[int] = mapped_column(SmallInteger)
    provider: Mapped[str | None] = mapped_column(String(20))
    model_id: Mapped[str | None] = mapped_column(String(100))
    effort: Mapped[str | None] = mapped_column(String(10))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    symbols: Mapped[str | None] = mapped_column(Text)
    review_positions: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger))
    review_notes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    renderer: Mapped[str | None] = mapped_column(String(20))
    storage_key: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    files_removed_at: Mapped[datetime | None] = _ts()  # by the retention sweep; it can be drawn again
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    tool_versions: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    cancelled_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class VideoVersionLimit(Base):
    """What one version may cost when that is not the setting. The newest row holds; none is ever changed."""

    __tablename__ = "video_version_limits"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    version_id: Mapped[uuid.UUID] = _uuid()
    limit_usd: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    set_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class VideoFinal(Base):
    """A person said that a version is final, and what came of it: a file in the library, or why there is
    none."""

    __tablename__ = "video_finals"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    project_id: Mapped[uuid.UUID] = _uuid()
    version_id: Mapped[uuid.UUID] = _uuid()
    music_version_id: Mapped[uuid.UUID | None] = _uuid()
    status: Mapped[str] = mapped_column(String(10))
    failure_code: Mapped[str | None] = mapped_column(String(60))
    watched: Mapped[bool] = mapped_column(Boolean)
    nobody_elses: Mapped[bool] = mapped_column(Boolean)
    knows_ai: Mapped[bool] = mapped_column(Boolean)
    no_writing: Mapped[bool | None] = mapped_column(Boolean)
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class VideoScene(Base):
    """One scene of a version. ``data`` is canonical JSON with its SHA-256; NULL until it is written."""

    __tablename__ = "video_scenes"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    version_id: Mapped[uuid.UUID] = _uuid()
    position: Mapped[int] = mapped_column(SmallInteger)
    description: Mapped[str] = mapped_column(String(1000))
    seconds: Mapped[Decimal] = mapped_column(Numeric(4, 1))
    action: Mapped[str] = mapped_column(String(10))
    source_position: Mapped[int | None] = mapped_column(SmallInteger)
    data: Mapped[str | None] = mapped_column(Text)
    data_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class VideoStep(Base):
    """One call of the model, waiting, running or done."""

    __tablename__ = "video_steps"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    version_id: Mapped[uuid.UUID] = _uuid()
    kind: Mapped[str] = mapped_column(String(10))
    position: Mapped[int | None] = mapped_column(SmallInteger)
    round: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(10))
    attempts: Mapped[int] = mapped_column(SmallInteger)
    feedback: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    refused_answer: Mapped[str | None] = mapped_column(Text)
    run_after: Mapped[datetime] = _ts()
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = _ts()
    lease_token: Mapped[uuid.UUID | None] = _uuid()
    error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class VideoCaption(Base):
    """A draft of a caption that the agent worker asks of the model; a person writes what is published."""

    __tablename__ = "video_captions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    version_id: Mapped[uuid.UUID] = _uuid()
    platform_key: Mapped[str] = mapped_column(String(20))
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    status: Mapped[str] = mapped_column(String(10))
    caption: Mapped[str | None] = mapped_column(String(2200))
    hashtags: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    error_code: Mapped[str | None] = mapped_column(String(60))
    attempts: Mapped[int] = mapped_column(SmallInteger)
    run_after: Mapped[datetime] = _ts()
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = _ts()
    lease_token: Mapped[uuid.UUID | None] = _uuid()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class Publication(Base):
    """One file with one text on one account. What was asked never changes; ``payload_hash`` covers it."""

    __tablename__ = "publications"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    asset_id: Mapped[uuid.UUID] = _uuid()
    asset_version_id: Mapped[uuid.UUID] = _uuid()
    file_sha256: Mapped[str] = mapped_column(CHAR(64))
    platform_key: Mapped[str] = mapped_column(String(20))
    account_name: Mapped[str] = mapped_column(String(100))
    caption: Mapped[str] = mapped_column(String(2200))
    hashtags: Mapped[list[str]] = mapped_column(ARRAY(Text))
    visibility: Mapped[str] = mapped_column(String(10))
    ai_label: Mapped[bool] = mapped_column(Boolean)
    payload_hash: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(10))
    requested_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    approved_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    approved_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    published_at: Mapped[datetime | None] = _ts()
    post_url: Mapped[str | None] = mapped_column(String(500))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
    social_post_id: Mapped[uuid.UUID | None] = _uuid()
    prices: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    people_confirmed: Mapped[bool] = mapped_column(Boolean)


class PublicationFile(Base):
    """One file of a publication, in order: a video as it is, or a photo through its copy."""

    __tablename__ = "publication_files"

    publication_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    asset_id: Mapped[uuid.UUID] = _uuid()
    asset_version_id: Mapped[uuid.UUID] = _uuid()
    file_sha256: Mapped[str] = mapped_column(CHAR(64))
    photo_copy_id: Mapped[uuid.UUID | None] = _uuid()
    copy_sha256: Mapped[str | None] = mapped_column(CHAR(64))


class PhotoCopy(Base):
    """What goes out for a photo (upright, at most 2160 px) or, since Phase 10, for a video (its film as it
    is), without the place and the camera in it."""

    __tablename__ = "photo_copies"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    asset_version_id: Mapped[uuid.UUID] = _uuid()
    kind: Mapped[str] = mapped_column(String(5))  # PHOTO or VIDEO
    status: Mapped[str] = mapped_column(String(10))
    storage_key: Mapped[str | None] = mapped_column(String(200))
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class SocialPost(Base):
    """A post of the content calendar. How far it is, is said by its newest publication, never here."""

    __tablename__ = "social_posts"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    status: Mapped[str] = mapped_column(String(5))
    title: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(500))
    platform_key: Mapped[str | None] = mapped_column(String(20))
    account_name: Mapped[str | None] = mapped_column(String(100))
    planned_at: Mapped[datetime | None] = _ts()
    product_id: Mapped[uuid.UUID | None] = _uuid()
    campaign_id: Mapped[uuid.UUID | None] = _uuid()  # a label: may change at any time
    caption: Mapped[str] = mapped_column(String(2200))
    hashtags: Mapped[list[str]] = mapped_column(ARRAY(Text))
    visibility: Mapped[str] = mapped_column(String(10))
    copied_from_id: Mapped[uuid.UUID | None] = _uuid()
    created_by_run_id: Mapped[uuid.UUID | None] = _uuid()  # the agent run that wrote it, for good
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    updated_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    discarded_at: Mapped[datetime | None] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class SocialPostAsset(Base):
    __tablename__ = "social_post_assets"

    post_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    asset_id: Mapped[uuid.UUID] = _uuid()
    asset_version_id: Mapped[uuid.UUID] = _uuid()


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    name: Mapped[str] = mapped_column(String(120))
    goal: Mapped[str] = mapped_column(String(300))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    promo_id: Mapped[uuid.UUID | None] = _uuid()
    planned_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    archived_at: Mapped[datetime | None] = _ts()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    updated_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)


class BrandVoice(Base):
    """How the coffee shop writes. The highest version counts; an old one never changes."""

    __tablename__ = "brand_voices"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    version_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(1500))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class Expense(Base):
    """What was spent, by a unit or by the whole company (no unit). A wrong one is taken back by a second row
    with the amount below zero."""

    __tablename__ = "expenses"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    campaign_id: Mapped[uuid.UUID | None] = _uuid()
    kind: Mapped[str] = mapped_column(String(12))
    payee: Mapped[str | None] = mapped_column(String(120))
    spent_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date)
    paid_on: Mapped[date | None] = mapped_column(Date)
    payment_method: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))
    approval_required: Mapped[bool] = mapped_column(Boolean)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency_code: Mapped[str] = mapped_column(CHAR(3))
    note: Mapped[str | None] = mapped_column(String(300))
    reverses_id: Mapped[uuid.UUID | None] = _uuid()
    recorded_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    recorded_at: Mapped[datetime] = _ts()
    idempotency_key: Mapped[str] = mapped_column(String(100))
    request_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    version: Mapped[int] = mapped_column(Integer)


class ExpenseEvent(Base):
    """Who approved, declined, withdrew or paid a cost."""

    __tablename__ = "expense_events"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    expense_id: Mapped[uuid.UUID] = _uuid("app.expenses.id")
    kind: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(300))
    own_request: Mapped[bool | None] = mapped_column(Boolean)
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()


class ExpenseFile(Base):
    """A proof of a cost: a file that went through the scan of Phase 4."""

    __tablename__ = "expense_files"

    file_id: Mapped[uuid.UUID] = _uuid("app.client_document_files.id", primary_key=True)
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    expense_id: Mapped[uuid.UUID] = _uuid("app.expenses.id")
    added_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    added_at: Mapped[datetime] = _ts()


class FinancePeriodLock(Base):
    """A month of the company that takes no cost and no payment any more."""

    __tablename__ = "finance_period_locks"

    month: Mapped[date] = mapped_column(Date, primary_key=True)
    locked_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    locked_at: Mapped[datetime] = _ts()
    step_up_at: Mapped[datetime] = _ts()


class KnowledgeDocument(Base):
    """A document of the Knowledge Base, of a unit or of all of them (no unit). What it says is in its
    versions."""

    __tablename__ = "knowledge_documents"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    kind: Mapped[str] = mapped_column(String(12))
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    retired_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_reason: Mapped[str | None] = mapped_column(String(300))


class KnowledgeVersion(Base):
    """What a document says. An approved version never changes; the highest approved one whose day has come is
    in force."""

    __tablename__ = "knowledge_versions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    document_id: Mapped[uuid.UUID] = _uuid("app.knowledge_documents.id")
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(20_000))
    source: Mapped[str | None] = mapped_column(String(200))
    effective_from: Mapped[date] = mapped_column(Date)
    written_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    written_at: Mapped[datetime] = _ts()
    writers: Mapped[list[uuid.UUID]] = mapped_column(  # everybody who wrote in it; kept by the database
        ARRAY(UUID(as_uuid=True)), FetchedValue(), server_onupdate=FetchedValue()
    )
    submitted_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_reason: Mapped[str | None] = mapped_column(String(300))
    decided_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    own_request: Mapped[bool | None] = mapped_column(Boolean)
    revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()


class KnowledgeSection(Base):
    """A part of an approved version, as it is searched and shown to the AI."""

    __tablename__ = "knowledge_sections"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    version_id: Mapped[uuid.UUID] = _uuid("app.knowledge_versions.id")
    document_id: Mapped[uuid.UUID] = _uuid("app.knowledge_documents.id")
    business_unit_id: Mapped[uuid.UUID | None] = _uuid("app.business_units.id")
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(120))
    heading: Mapped[str] = mapped_column(String(120))
    text: Mapped[str] = mapped_column(String(1_200))
    search: Mapped[str] = mapped_column(TSVECTOR, FetchedValue(), deferred=True)  # made by the database


class PostMetric(Base):
    """What somebody read on the platform on a day. The newest counts."""

    __tablename__ = "post_metrics"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    post_id: Mapped[uuid.UUID] = _uuid()
    read_on: Mapped[date] = mapped_column(Date)
    views: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    clicks: Mapped[int | None] = mapped_column(BigInteger)
    recorded_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    recorded_at: Mapped[datetime] = _ts()


class PublicationTransition(Base):
    __tablename__ = "publication_transitions"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    publication_id: Mapped[uuid.UUID] = _uuid()
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_status: Mapped[str] = mapped_column(String(10))
    actor_id: Mapped[uuid.UUID] = _uuid("app.users.id")
    note: Mapped[str | None] = mapped_column(String(500))
    post_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _ts()


class VideoStills(Base):
    """The sheet of pictures the review looks at (JPEG, at most 1 MiB; retention removes it) and what the
    program found in them, which stays."""

    __tablename__ = "video_stills"

    version_id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    round: Mapped[int] = mapped_column(SmallInteger)
    image: Mapped[bytes | None] = mapped_column(LargeBinary)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class PrivacyRequest(Base):
    """What a person asked about their data. It holds no free text, so nothing erased is written down
    again."""

    __tablename__ = "privacy_requests"

    id: Mapped[uuid.UUID] = _uuid(primary_key=True)
    business_unit_id: Mapped[uuid.UUID] = _uuid("app.business_units.id")
    kind: Mapped[str] = mapped_column(String(10))
    kopi_customer_id: Mapped[uuid.UUID | None] = _uuid()
    client_id: Mapped[uuid.UUID | None] = _uuid()
    received_at: Mapped[datetime] = _ts()
    received_via: Mapped[str] = mapped_column(String(10))
    due_at: Mapped[datetime] = _ts()
    identity_checked_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    identity_checked_at: Mapped[datetime | None] = _ts()
    copied_at: Mapped[datetime | None] = _ts()
    step_up_at: Mapped[datetime | None] = _ts()
    status: Mapped[str] = mapped_column(String(7))
    refusal: Mapped[str | None] = mapped_column(String(20))
    closed_by: Mapped[uuid.UUID | None] = _uuid("app.users.id")
    closed_at: Mapped[datetime | None] = _ts()
    created_by: Mapped[uuid.UUID] = _uuid("app.users.id")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    version: Mapped[int] = mapped_column(Integer)
