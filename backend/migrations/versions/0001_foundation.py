"""Phase 0 foundation: identity, sessions, RBAC mirror, audit log, business units, tasks (+RLS).

Revision ID: 0001_foundation
Revises:
Create Date: 2026-12-11

Rollback plan: ``downgrade`` drops every Phase 0 object and is intended for local/test databases
only. In staging/production never downgrade this revision (it destroys the audit trail); restore
from backup instead (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0001_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TASK_STATUSES = (
    "'DRAFT','QUEUED','ASSIGNED','IN_PROGRESS','WAITING_APPROVAL','BLOCKED','COMPLETED','FAILED','CANCELLED'"
)
SESSION_REVOKE_REASONS = (
    "'LOGOUT','USER_REVOKED','ADMIN_REVOKED','ROLE_CHANGED','USER_SUSPENDED','SESSION_ROTATED','EXPIRED'"
)


def upgrade() -> None:
    runtime = context.config.attributes["runtime_role"]  # validated identifier (see env.py)

    # --- RLS helper: the business units visible in the current transaction (empty -> no rows).
    op.execute(
        """
        CREATE FUNCTION app.current_business_unit_ids() RETURNS uuid[]
            LANGUAGE sql STABLE PARALLEL SAFE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT COALESCE(NULLIF(current_setting('app.business_unit_ids', true), '')::uuid[], '{}'::uuid[])
        $$
        """
    )

    op.execute(
        """
        CREATE TABLE app.business_units (
            id uuid PRIMARY KEY,
            code varchar(40) NOT NULL UNIQUE
                CHECK (code IN ('STOCK_VIDEO', 'CLIENT_SERVICES', 'KOPI_RETAIL')),
            name varchar(160) NOT NULL,
            currency_code varchar(3) NOT NULL DEFAULT 'IDR' CHECK (currency_code ~ '^[A-Z]{3}$'),
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        INSERT INTO app.business_units (id, code, name) VALUES
            (gen_random_uuid(), 'STOCK_VIDEO', 'Stock Video Business'),
            (gen_random_uuid(), 'CLIENT_SERVICES', 'Client Video Services'),
            (gen_random_uuid(), 'KOPI_RETAIL', 'KOPI BUKA TUTUP')
        """
    )

    op.execute(
        """
        CREATE TABLE app.users (
            id uuid PRIMARY KEY,
            email varchar(320) NOT NULL CHECK (email = btrim(email) AND position('@' IN email) > 1),
            display_name varchar(160) NOT NULL CHECK (length(btrim(display_name)) > 0),
            status varchar(20) NOT NULL CHECK (status IN ('INVITED', 'ACTIVE', 'SUSPENDED')),
            identity_issuer varchar(500) NOT NULL,
            identity_subject varchar(255),
            last_login_at timestamptz,
            created_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_users_active_has_subject CHECK (status <> 'ACTIVE' OR identity_subject IS NOT NULL),
            CONSTRAINT uq_users_identity UNIQUE (identity_issuer, identity_subject)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_users_email_lower ON app.users (lower(email))")

    op.execute(
        """
        CREATE TABLE app.roles (
            code varchar(60) PRIMARY KEY,
            name varchar(120) NOT NULL,
            description text NOT NULL,
            requires_mfa boolean NOT NULL,
            global_only boolean NOT NULL,
            privileged boolean NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.permissions (
            code varchar(120) PRIMARY KEY,
            scope varchar(20) NOT NULL CHECK (scope IN ('GLOBAL', 'BUSINESS_UNIT')),
            description text NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.role_permissions (
            role_code varchar(60) NOT NULL REFERENCES app.roles (code) ON DELETE CASCADE,
            permission_code varchar(120) NOT NULL REFERENCES app.permissions (code) ON DELETE CASCADE,
            PRIMARY KEY (role_code, permission_code)
        )
        """
    )

    # Starter schema used PRIMARY KEY (user_id, role_id, business_unit_id): a PK column cannot be NULL,
    # so global grants were impossible. Scope is explicit here; NULL never means "all units".
    op.execute(
        """
        CREATE TABLE app.user_roles (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
            role_code varchar(60) NOT NULL REFERENCES app.roles (code) ON DELETE RESTRICT,
            scope_type varchar(20) NOT NULL CHECK (scope_type IN ('GLOBAL', 'BUSINESS_UNIT')),
            business_unit_id uuid REFERENCES app.business_units (id) ON DELETE RESTRICT,
            granted_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            granted_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_user_roles_scope CHECK (
                (scope_type = 'GLOBAL' AND business_unit_id IS NULL)
                OR (scope_type = 'BUSINESS_UNIT' AND business_unit_id IS NOT NULL)
            ),
            CONSTRAINT uq_user_roles_grant UNIQUE NULLS NOT DISTINCT (user_id, role_code, business_unit_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_user_roles_user ON app.user_roles (user_id)")

    op.execute(
        f"""
        CREATE TABLE app.user_sessions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
            token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
            created_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            idle_expires_at timestamptz NOT NULL,
            absolute_expires_at timestamptz NOT NULL,
            auth_time timestamptz NOT NULL,
            mfa_authenticated boolean NOT NULL,
            amr text[] NOT NULL DEFAULT '{{}}',
            created_ip inet,
            user_agent varchar(300),
            revoked_at timestamptz,
            revoke_reason varchar(40) CHECK (revoke_reason IN ({SESSION_REVOKE_REASONS})),
            CONSTRAINT ck_user_sessions_revocation CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
            CONSTRAINT ck_user_sessions_expiry CHECK (idle_expires_at <= absolute_expires_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_user_sessions_user_active ON app.user_sessions (user_id) WHERE revoked_at IS NULL"
    )

    # Audit log: no foreign keys (audit must outlive and never be mutated by referenced rows).
    op.execute(
        """
        CREATE TABLE app.audit_logs (
            id uuid PRIMARY KEY,
            seq bigint GENERATED ALWAYS AS IDENTITY,
            occurred_at timestamptz NOT NULL,
            actor_type varchar(20) NOT NULL
                CHECK (actor_type IN ('USER', 'AGENT', 'SYSTEM', 'INTEGRATION', 'ANONYMOUS')),
            actor_user_id uuid,
            actor_session_id uuid,
            business_unit_id uuid,
            action varchar(160) NOT NULL,
            resource_type varchar(100) NOT NULL,
            resource_id varchar(160),
            outcome varchar(20) NOT NULL CHECK (outcome IN ('SUCCESS', 'DENIED', 'FAILED')),
            reason_code varchar(100),
            request_id varchar(100),
            client_ip inet,
            run_id uuid,
            safe_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            prev_hash bytea NOT NULL CHECK (octet_length(prev_hash) = 32),
            entry_hash bytea NOT NULL CHECK (octet_length(entry_hash) = 32),
            hmac_key_id varchar(40) NOT NULL,
            CONSTRAINT uq_audit_logs_seq UNIQUE (seq)
        )
        """
    )
    for ddl in (
        "CREATE INDEX ix_audit_logs_occurred ON app.audit_logs (occurred_at DESC)",
        "CREATE INDEX ix_audit_logs_actor ON app.audit_logs (actor_user_id, seq DESC)",
        "CREATE INDEX ix_audit_logs_resource ON app.audit_logs (resource_type, resource_id)",
        "CREATE INDEX ix_audit_logs_business_unit ON app.audit_logs (business_unit_id, seq DESC)",
        "CREATE INDEX ix_audit_logs_action ON app.audit_logs (action, seq DESC)",
    ):
        op.execute(ddl)
    op.execute(
        """
        CREATE FUNCTION app.reject_audit_mutation() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            RAISE EXCEPTION 'app.audit_logs is append-only (% rejected)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_audit_logs_append_only BEFORE UPDATE OR DELETE ON app.audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION app.reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_audit_logs_no_truncate BEFORE TRUNCATE ON app.audit_logs "
        "FOR EACH STATEMENT EXECUTE FUNCTION app.reject_audit_mutation()"
    )

    op.execute(
        f"""
        CREATE TABLE app.tasks (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            title varchar(240) NOT NULL CHECK (length(btrim(title)) > 0),
            description text CHECK (description IS NULL OR length(description) <= 10000),
            task_type varchar(80) NOT NULL,
            status varchar(30) NOT NULL CHECK (status IN ({TASK_STATUSES})),
            priority smallint NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            assigned_agent_key varchar(100),
            parent_task_id uuid,
            due_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_tasks_id_business_unit UNIQUE (id, business_unit_id),
            -- A parent must live in the same business unit (prevents cross-unit linking).
            CONSTRAINT fk_tasks_parent_same_unit FOREIGN KEY (parent_task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_tasks_unit_status_created ON app.tasks (business_unit_id, status, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_tasks_unit_created ON app.tasks (business_unit_id, created_at DESC, id DESC)")
    op.execute("ALTER TABLE app.tasks ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tasks_business_unit_isolation ON app.tasks
            USING (business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[]))
            WITH CHECK (business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[]))
        """
    )

    # --- least-privilege grants for the runtime role (no DDL, no audit mutation, no BYPASSRLS)
    for statement in (
        "REVOKE ALL ON FUNCTION app.reject_audit_mutation() FROM PUBLIC",
        f'GRANT USAGE ON SCHEMA app TO "{runtime}"',
        f'GRANT SELECT ON app.business_units, app.roles, app.permissions, app.role_permissions TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.users TO "{runtime}"',
        f'GRANT UPDATE (display_name, status, identity_subject, last_login_at, updated_at) ON app.users TO "{runtime}"',
        f'GRANT SELECT, INSERT, DELETE ON app.user_roles TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.user_sessions TO "{runtime}"',
        f'GRANT UPDATE (last_seen_at, idle_expires_at, revoked_at, revoke_reason) ON app.user_sessions TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.audit_logs TO "{runtime}"',
        f'GRANT SELECT, INSERT ON app.tasks TO "{runtime}"',
        f"GRANT UPDATE (title, description, status, priority, assigned_agent_key, due_at, updated_at) "
        f'ON app.tasks TO "{runtime}"',
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS app.tasks, app.audit_logs, app.user_sessions, app.user_roles, "
        "app.role_permissions, app.permissions, app.roles, app.users, app.business_units CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS app.reject_audit_mutation()")
    op.execute("DROP FUNCTION IF EXISTS app.current_business_unit_ids()")
