"""Phase 1 integrated office core: agent registry mirror, runs, steps, approvals, events, notifications,
model usage ledger, job queue, worker heartbeats (+RLS) and task versions.

Revision ID: 0002_agents
Revises: 0001_foundation
Create Date: 2026-12-11

Rollback plan: ``downgrade`` drops every Phase 1 object (agent history, approvals, usage ledger) and the
``tasks.version`` column; local/test only. In staging/production do not downgrade: disable agents with the
kill switch (docs/runbooks/AGENT_OPERATIONS.md) and roll forward, or restore from backup.
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0002_agents"
down_revision: str | None = "0001_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUN_STATUSES = (
    "'RECEIVED','PLANNING','POLICY_CHECK','WAITING_APPROVAL','RUNNING','WAITING_EXTERNAL','VERIFYING',"
    "'COMPLETED','REJECTED','FAILED','CANCELLED','EXPIRED'"
)
ACTIVE_RUN_STATUSES = (
    "'RECEIVED','PLANNING','POLICY_CHECK','WAITING_APPROVAL','RUNNING','WAITING_EXTERNAL','VERIFYING'"
)
STEP_STATUSES = "'PROPOSED','PENDING','SUCCEEDED','FAILED','DENIED','SKIPPED','CANCELLED'"
APPROVAL_STATUSES = "'PENDING','APPROVED','REJECTED','EXPIRED','CANCELLED','CONSUMED'"
IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
UNIT_TABLES = ("agent_runs", "tool_executions", "approvals", "agent_events", "model_usage_ledger")


def upgrade() -> None:
    runtime = context.config.attributes["runtime_role"]  # validated identifier (see env.py)

    # --- RLS helper: the user of the current transaction (NULL for the worker and the CLI).
    op.execute(
        """
        CREATE FUNCTION app.current_user_id() RETURNS uuid
            LANGUAGE sql STABLE PARALLEL SAFE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
        $$
        """
    )

    # --- optimistic locking for task edits
    op.execute("ALTER TABLE app.tasks ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version >= 1)")

    # --- agent registry mirror (source of truth: app/domains/agents/registry.py, synced by the migrator).
    # No foreign keys to users: configuration must survive user cleanup; the audit log names the actor.
    op.execute(
        """
        CREATE TABLE app.agent_definitions (
            key varchar(100) PRIMARY KEY CHECK (key ~ '^[a-z][a-z0-9_]{1,99}$'),
            name varchar(160) NOT NULL,
            description text NOT NULL,
            version integer NOT NULL CHECK (version >= 1),
            model_alias varchar(60) NOT NULL,
            prompt_version varchar(60) NOT NULL,
            allowed_tools text[] NOT NULL,
            max_turns smallint NOT NULL CHECK (max_turns BETWEEN 1 AND 30),
            max_tool_calls smallint NOT NULL CHECK (max_tool_calls BETWEEN 1 AND 50),
            max_runtime_seconds integer NOT NULL CHECK (max_runtime_seconds BETWEEN 5 AND 3600),
            is_enabled boolean NOT NULL DEFAULT true,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.agent_controls (
            id smallint PRIMARY KEY CHECK (id = 1),
            all_runs_paused boolean NOT NULL DEFAULT false,
            reason varchar(300),
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid
        )
        """
    )
    op.execute("INSERT INTO app.agent_controls (id) VALUES (1)")

    op.execute(
        f"""
        CREATE TABLE app.agent_runs (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            task_id uuid NOT NULL,
            agent_key varchar(100) NOT NULL REFERENCES app.agent_definitions (key) ON DELETE RESTRICT,
            agent_version integer NOT NULL,
            mode varchar(20) NOT NULL CHECK (mode IN ('PLAN_ONLY', 'PLAN_AND_EXECUTE')),
            status varchar(30) NOT NULL CHECK (status IN ({RUN_STATUSES})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requester_session_id uuid,
            requester_mfa boolean NOT NULL,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{{8,100}}$'),
            request_fingerprint char(64) NOT NULL,
            model_alias varchar(60) NOT NULL,
            model_id varchar(100),
            prompt_version varchar(60) NOT NULL,
            prompt_sha256 char(64) NOT NULL,
            input_snapshot jsonb NOT NULL,
            plan_summary text CHECK (plan_summary IS NULL OR length(plan_summary) <= 4000),
            result_summary text CHECK (result_summary IS NULL OR length(result_summary) <= 4000),
            model_calls smallint NOT NULL DEFAULT 0 CHECK (model_calls >= 0),
            tool_call_count smallint NOT NULL DEFAULT 0 CHECK (tool_call_count >= 0),
            input_tokens integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
            output_tokens integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
            cache_read_tokens integer NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0),
            cache_write_tokens integer NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
            cost_usd numeric(20, 8) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
            failure_code varchar(60),
            cancelled_by uuid,
            cancel_reason varchar(300),
            deadline_at timestamptz,
            created_at timestamptz NOT NULL,
            started_at timestamptz,
            finished_at timestamptz,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_agent_runs_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT uq_agent_runs_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_agent_runs_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX ux_agent_runs_one_active_per_task ON app.agent_runs (task_id) "
        f"WHERE status IN ({ACTIVE_RUN_STATUSES})"
    )
    op.execute(
        "CREATE INDEX ix_agent_runs_unit_created ON app.agent_runs (business_unit_id, created_at DESC, id DESC)"
    )
    op.execute("CREATE INDEX ix_agent_runs_task ON app.agent_runs (task_id, created_at DESC)")

    op.execute(
        f"""
        CREATE TABLE app.tool_executions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            run_id uuid NOT NULL,
            step_index smallint NOT NULL CHECK (step_index BETWEEN 1 AND 50),
            tool_name varchar(100) NOT NULL,
            tool_version integer NOT NULL,
            risk_level varchar(20) NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
            requires_approval boolean NOT NULL,
            input jsonb NOT NULL,
            input_hash char(64) NOT NULL CHECK (input_hash ~ '^[0-9a-f]{{64}}$'),
            policy_decision varchar(30) NOT NULL CHECK (policy_decision IN ('ALLOW', 'DENY', 'REQUIRES_APPROVAL')),
            policy_reason varchar(100),
            status varchar(20) NOT NULL CHECK (status IN ({STEP_STATUSES})),
            idempotency_key varchar(100) NOT NULL,
            output jsonb,
            error_code varchar(60),
            created_at timestamptz NOT NULL,
            started_at timestamptz,
            finished_at timestamptz,
            CONSTRAINT uq_tool_executions_run_step UNIQUE (run_id, step_index),
            CONSTRAINT uq_tool_executions_run_idempotency UNIQUE (run_id, idempotency_key),
            CONSTRAINT uq_tool_executions_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_tool_executions_run_same_unit FOREIGN KEY (run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        f"""
        CREATE TABLE app.approvals (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            run_id uuid NOT NULL,
            step_id uuid NOT NULL,
            tool_name varchar(100) NOT NULL,
            risk_level varchar(20) NOT NULL CHECK (risk_level IN ('MEDIUM', 'HIGH', 'CRITICAL')),
            status varchar(20) NOT NULL CHECK (status IN ({APPROVAL_STATUSES})),
            summary varchar(300) NOT NULL,
            payload jsonb NOT NULL,
            payload_hash char(64) NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{{64}}$'),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            decided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_at timestamptz,
            decision_session_id uuid,
            decision_mfa_at timestamptz,
            decision_reason varchar(500),
            consumed_at timestamptz,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_approvals_step UNIQUE (step_id),
            CONSTRAINT fk_approvals_run_same_unit FOREIGN KEY (run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_approvals_step_same_unit FOREIGN KEY (step_id, business_unit_id)
                REFERENCES app.tool_executions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_approvals_decision CHECK (
                status IN ('PENDING', 'EXPIRED', 'CANCELLED') OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)
            ),
            CONSTRAINT ck_approvals_consumed CHECK ((status = 'CONSUMED') = (consumed_at IS NOT NULL)),
            CONSTRAINT ck_approvals_expiry CHECK (expires_at > requested_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_approvals_unit_status ON app.approvals (business_unit_id, status, requested_at DESC)"
    )
    op.execute("CREATE INDEX ix_approvals_run ON app.approvals (run_id)")
    op.execute(
        "CREATE INDEX ix_approvals_pending_expiry ON app.approvals (expires_at) WHERE status = 'PENDING'"
    )

    # Append-only timeline of a run (the runtime role has SELECT/INSERT only).
    op.execute(
        """
        CREATE TABLE app.agent_events (
            id uuid PRIMARY KEY,
            seq bigint GENERATED ALWAYS AS IDENTITY,
            business_unit_id uuid NOT NULL,
            run_id uuid NOT NULL,
            event_type varchar(60) NOT NULL,
            trust_level varchar(30) NOT NULL
                CHECK (trust_level IN ('SYSTEM', 'USER', 'UNTRUSTED', 'VERIFIED_TOOL_RESULT')),
            actor_type varchar(20) NOT NULL CHECK (actor_type IN ('USER', 'AGENT', 'SYSTEM')),
            actor_user_id uuid,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_agent_events_seq UNIQUE (seq),
            CONSTRAINT fk_agent_events_run_same_unit FOREIGN KEY (run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_agent_events_run ON app.agent_events (run_id, seq)")
    op.execute("CREATE INDEX ix_agent_events_unit_seq ON app.agent_events (business_unit_id, seq DESC)")

    # In-app notifications: link paths are internal and built by the application, never by a model.
    op.execute(
        """
        CREATE TABLE app.notifications (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            recipient_user_id uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
            kind varchar(40) NOT NULL
                CHECK (kind IN ('APPROVAL_REQUESTED', 'APPROVAL_DECIDED', 'RUN_COMPLETED', 'RUN_FAILED')),
            title varchar(200) NOT NULL,
            body varchar(500),
            link_path varchar(300) NOT NULL CHECK (link_path ~ '^/[A-Za-z0-9_-][A-Za-z0-9/_-]*$'),
            run_id uuid,
            approval_id uuid,
            created_at timestamptz NOT NULL,
            read_at timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_notifications_recipient ON app.notifications (recipient_user_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_notifications_unread ON app.notifications (recipient_user_id) WHERE read_at IS NULL"
    )

    op.execute(
        """
        CREATE TABLE app.model_usage_ledger (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            run_id uuid NOT NULL,
            agent_key varchar(100) NOT NULL,
            requested_by uuid NOT NULL,
            model_alias varchar(60) NOT NULL,
            model_id varchar(100),
            status varchar(20) NOT NULL CHECK (status IN ('RESERVED', 'SETTLED', 'RELEASED')),
            reserved_usd numeric(20, 8) NOT NULL CHECK (reserved_usd >= 0),
            cost_usd numeric(20, 8) CHECK (cost_usd >= 0),
            input_tokens integer CHECK (input_tokens >= 0),
            output_tokens integer CHECK (output_tokens >= 0),
            cache_read_tokens integer CHECK (cache_read_tokens >= 0),
            cache_write_tokens integer CHECK (cache_write_tokens >= 0),
            provider_request_id varchar(120),
            stop_reason varchar(40),
            outcome varchar(40),
            created_at timestamptz NOT NULL,
            settled_at timestamptz,
            CONSTRAINT fk_model_usage_run_same_unit FOREIGN KEY (run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_model_usage_settlement CHECK ((status = 'RESERVED') = (settled_at IS NULL)),
            CONSTRAINT ck_model_usage_cost CHECK (status = 'RESERVED' OR cost_usd IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX ix_model_usage_created ON app.model_usage_ledger (created_at)")
    op.execute("CREATE INDEX ix_model_usage_run ON app.model_usage_ledger (run_id)")
    op.execute(
        "CREATE INDEX ix_model_usage_reserved ON app.model_usage_ledger (created_at) WHERE status = 'RESERVED'"
    )
    # Workspace-wide spend for the daily budget. SECURITY DEFINER (owned by the schema owner, which is not
    # subject to RLS) so the caller learns one aggregate number, never another unit's rows.
    op.execute(
        """
        CREATE FUNCTION app.model_usage_total(p_from timestamptz, p_to timestamptz) RETURNS numeric
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT COALESCE(SUM(CASE WHEN status = 'RESERVED' THEN reserved_usd ELSE cost_usd END), 0)::numeric
            FROM app.model_usage_ledger
            WHERE created_at >= p_from AND created_at < p_to
        $$
        """
    )

    # Worker routing table: no business content, no RLS (documented exemption, docs/phase-1/DESIGN.md s9).
    op.execute(
        """
        CREATE TABLE app.agent_jobs (
            id uuid PRIMARY KEY,
            run_id uuid NOT NULL,
            business_unit_id uuid NOT NULL,
            kind varchar(20) NOT NULL CHECK (kind IN ('PLAN', 'EXECUTE')),
            status varchar(20) NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'DEAD')),
            run_after timestamptz NOT NULL,
            attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            max_attempts smallint NOT NULL CHECK (max_attempts BETWEEN 1 AND 10),
            locked_by varchar(100),
            locked_until timestamptz,
            last_error_code varchar(60),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT fk_agent_jobs_run_same_unit FOREIGN KEY (run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_agent_jobs_lease CHECK (status <> 'RUNNING' OR (locked_by IS NOT NULL AND locked_until IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_agent_jobs_one_active_per_run ON app.agent_jobs (run_id) "
        "WHERE status IN ('QUEUED', 'RUNNING')"
    )
    op.execute("CREATE INDEX ix_agent_jobs_ready ON app.agent_jobs (run_after) WHERE status = 'QUEUED'")
    op.execute("CREATE INDEX ix_agent_jobs_lease ON app.agent_jobs (locked_until) WHERE status = 'RUNNING'")

    op.execute(
        """
        CREATE TABLE app.worker_heartbeats (
            worker_id varchar(100) PRIMARY KEY,
            provider varchar(20) NOT NULL,
            version varchar(40) NOT NULL,
            started_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL
        )
        """
    )

    # --- row-level security
    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )
    op.execute("ALTER TABLE app.notifications ENABLE ROW LEVEL SECURITY")
    # Anyone acting in a unit may notify that unit's users; only the recipient reads or marks them.
    op.execute(f"CREATE POLICY notifications_insert ON app.notifications FOR INSERT WITH CHECK ({IN_UNIT})")
    recipient = f"recipient_user_id = (SELECT app.current_user_id()) AND {IN_UNIT}"
    op.execute(f"CREATE POLICY notifications_select ON app.notifications FOR SELECT USING ({recipient})")
    op.execute(
        f"CREATE POLICY notifications_update ON app.notifications FOR UPDATE "
        f"USING ({recipient}) WITH CHECK ({recipient})"
    )

    # --- least-privilege grants for the runtime role
    for statement in (
        "REVOKE ALL ON FUNCTION app.current_user_id() FROM PUBLIC",
        f'GRANT EXECUTE ON FUNCTION app.current_user_id() TO "{runtime}"',
        "REVOKE ALL ON FUNCTION app.model_usage_total(timestamptz, timestamptz) FROM PUBLIC",
        f'GRANT EXECUTE ON FUNCTION app.model_usage_total(timestamptz, timestamptz) TO "{runtime}"',
        f'GRANT UPDATE (version) ON app.tasks TO "{runtime}"',
        f'GRANT SELECT ON app.agent_definitions, app.agent_controls TO "{runtime}"',
        f'GRANT UPDATE (is_enabled, updated_at, updated_by) ON app.agent_definitions TO "{runtime}"',
        f'GRANT UPDATE (all_runs_paused, reason, updated_at, updated_by) ON app.agent_controls TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.agent_runs TO "{runtime}"',
        "GRANT UPDATE (status, model_id, plan_summary, result_summary, model_calls, tool_call_count, "
        "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, failure_code, "
        "cancelled_by, cancel_reason, deadline_at, started_at, finished_at, updated_at, version) "
        f'ON app.agent_runs TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.tool_executions TO "{runtime}"',
        f'GRANT UPDATE (status, output, error_code, started_at, finished_at) ON app.tool_executions TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.approvals TO "{runtime}"',
        "GRANT UPDATE (status, decided_by, decided_at, decision_session_id, decision_mfa_at, "
        f'decision_reason, consumed_at, version) ON app.approvals TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.agent_events TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.notifications TO "{runtime}"',
        f'GRANT UPDATE (read_at) ON app.notifications TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.model_usage_ledger TO "{runtime}"',
        "GRANT UPDATE (status, model_id, cost_usd, input_tokens, output_tokens, cache_read_tokens, "
        "cache_write_tokens, provider_request_id, stop_reason, outcome, settled_at) "
        f'ON app.model_usage_ledger TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.agent_jobs TO "{runtime}"',
        "GRANT UPDATE (status, run_after, attempts, locked_by, locked_until, last_error_code, updated_at) "
        f'ON app.agent_jobs TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.worker_heartbeats TO "{runtime}"',
        f'GRANT UPDATE (provider, version, started_at, last_seen_at) ON app.worker_heartbeats TO "{runtime}"',
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS app.worker_heartbeats, app.agent_jobs, app.model_usage_ledger, app.notifications, "
        "app.agent_events, app.approvals, app.tool_executions, app.agent_runs, app.agent_controls, "
        "app.agent_definitions CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS app.model_usage_total(timestamptz, timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS app.current_user_id()")
    op.execute("ALTER TABLE app.tasks DROP COLUMN IF EXISTS version")
