"""Phase 6 controlled autonomy: evaluations of the agent (runs, scores per suite and configuration, one result per
case and repeat), model calls booked on an evaluation instead of a run, the engine a worker reports in its
heartbeat, people's ratings of drafts (+RLS), the Owner's recommendations: the settings of their rules and what
was snoozed or dismissed (+RLS), and the automations: their stage, their firings (+RLS), and the scheduler's heartbeat
and once-a-day notices; with the least-privilege grants of the API, the agent worker and the new scheduler role
(docs/phase-6/DESIGN.md section 8, docs/phase-6/IMPLEMENTATION_PLAN.md).

Revision ID: 0008_controlled_autonomy
Revises: 0007_kopi_retail
Create Date: 2026-12-25

Evaluations are workspace-wide (no business unit): a case names the kind of unit it plays in, never a unit's data.
A pass is recorded by the agent worker alone, only while its evaluation runs. What is finished (an evaluation, a
decided score, a result) never changes and is never removed, by any role, superusers included.

``app.model_usage_total`` (the workspace's daily budget) leaves evaluations out; they have a budget of their own
(``app.eval_usage_total``), so the worst case of a day stays the sum of the two.

The recommendation rules live in code; ``insight_rule_settings`` holds only what the Owner changed. No role is
granted to change or remove a snooze or a dismissal (unlike the ledgers above, no trigger guards them), and it ends
within ``DISMISSED_AT_MOST``, so no problem is hidden for good.

An automation without a row is OFF. Its stage moves only along the machine of DESIGN section 5.4 (``guard_automation``);
the scheduler may only suspend, the API may do everything else. A consent ends within ``CONSENT_AT_MOST``. A period
fires once. A run the scheduler creates belongs to a live firing and is requested by whoever switched the automation on;
the scheduler sees only the tasks and runs of firings. A firing names its task before the task exists (hence the
deferred foreign key), so it can never point at a person's task.

Rollback plan: ``downgrade`` removes every object created here and gives ``model_usage_ledger`` its Phase 1 shape
back, which deletes the ledger rows of evaluations and the notifications of the four new kinds; runs of automations stay
as ordinary runs. The scheduler's role outlives it, without rights. Local/test only: evaluations, ratings, dismissals,
firings and spend are records, so in staging/production do not downgrade; roll forward, or restore from backup
(docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0008_controlled_autonomy"
down_revision: str | None = "0007_kopi_retail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
UNIT = "business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT"
USER = "uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT"
SHA256 = "~ '^[0-9a-f]{64}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"
USD = "numeric(20, 8)"
EFFORTS = "'low','medium','high','xhigh','max'"
EVAL_OPEN = "'QUEUED','RUNNING'"
EVAL_STATUSES = f"{EVAL_OPEN},'FINISHED','STOPPED_BUDGET','CANCELLED','FAILED'"
EVAL_CONFIGS = "'AUTOMATION','MANUAL'"
RESULT_DONE = "'DONE','ERROR'"
VERDICTS = "'USED','NOT_USED'"
REASONS = "'INACCURATE','STYLE','DUPLICATE','NOT_NEEDED','OTHER'"
RULE = "varchar(40) CHECK (rule ~ '^[A-Z][A-Z0-9_]{2,39}$')"
DISMISSED_AT_MOST = "interval '2160 hours'"  # 90 days
CONSENT_AT_MOST = "interval '2160 hours'"  # 90 days
LIVE_STAGES = "'TRIAL','ACTIVE'"
ACTIVE_RUN_STATUSES = (
    "'RECEIVED','PLANNING','POLICY_CHECK','WAITING_APPROVAL','RUNNING','WAITING_EXTERNAL','VERIFYING'"
)
STAGES = f"'OFF',{LIVE_STAGES},'SUSPENDED'"
FIRING_OPEN = "'WAITING','RUNNING'"
FIRING_STATUSES = f"{FIRING_OPEN},'SUCCEEDED','FAILED','SKIPPED','MISSED'"
REASON_CODE = "varchar(60) CHECK ({column} ~ '^[A-Z][A-Z0-9_]{{2,59}}$')"
CONSENT = ("activated_by", "step_up_at", "enabled_since", "evidence_since", "valid_until")
OLD_NOTIFICATION_KINDS = (
    "'APPROVAL_REQUESTED','APPROVAL_DECIDED','RUN_COMPLETED','RUN_FAILED','ASSET_READY','ASSET_REJECTED',"
    "'ASSET_QUARANTINED','RENDER_SUCCEEDED','RENDER_FAILED'"
)
NOTIFICATION_KINDS = (
    f"{OLD_NOTIFICATION_KINDS},'AUTOMATION_RESULT','AUTOMATION_SUSPENDED','INSIGHTS_DAILY','BUDGET_WARNING'"
)

UNIT_TABLES = ("agent_draft_feedback", "insight_dismissals", "automation_firings")
WORKSPACE_TABLES = ("insight_rule_settings", "automations", "scheduler_heartbeats", "system_notices")
EVAL_TABLES = ("agent_eval_runs", "agent_eval_scores", "agent_eval_results")
GUARD_FUNCTIONS = (
    "guard_agent_eval_run()",
    "guard_agent_eval_score()",
    "guard_agent_eval_result()",
    "guard_agent_draft_feedback()",
    "guard_automation()",
    "guard_automation_firing()",
)
TASK_FUNCTIONS = ("task_exists(uuid)", "task_has_active_run(uuid)")
EXTENDED_POLICIES = (
    ("agent_runs", "agent_runs_api_starts_no_automatic_run"),
    ("agent_runs", "agent_runs_scheduler_sees_automatic_runs"),
    ("agent_runs", "agent_runs_scheduler_starts_live_firings"),
    ("tasks", "tasks_scheduler_touches_its_own"),
    ("tasks", "tasks_scheduler_creates_for_live_firings"),
)

# What the scheduler reads to count recommendations, to pick material for ideas and to follow its own runs
# (domains/insights/facts, stock/best_sellers.py, stock/drafts.py, domains/automations): no contact, bank account,
# customer, release name, reference number, draft or conversation. "*": a table without any of those.
SCHEDULER_READS = {
    "business_units": "*",
    "users": "id, display_name, status",
    "user_roles": "*",
    "agent_controls": "*",
    "agent_definitions": "key, name, version, is_enabled",
    "worker_heartbeats": "*",
    "agent_eval_runs": "id, status, finished_at",
    "agent_eval_scores": "id, eval_run_id, suite, config, fingerprint, passed",
    "agent_runs": "id, business_unit_id, task_id, automation_firing_id, status, requested_by, failure_code, cost_usd, "
    "created_at, finished_at",
    "tool_executions": "id, business_unit_id, run_id, step_index, tool_name, policy_decision, policy_reason, status, "
    "error_code, finished_at",
    "model_usage_ledger": "business_unit_id, run_id, eval_run_id, status, reserved_usd, cost_usd, created_at",
    "agent_draft_feedback": "business_unit_id, step_id, verdict, decided_at",
    "tasks": "id, business_unit_id, title, status, requested_by, assigned_agent_key, created_at, updated_at, version",
    "insight_rule_settings": "*",
    "insight_dismissals": "business_unit_id, rule, subject_id, kind, until_at, created_at",
    "automations": "*",
    "automation_firings": "*",
    "scheduler_heartbeats": "*",
    "system_notices": "*",
    # clients
    "clients": "id, business_unit_id, display_name",
    "client_projects": "id, business_unit_id, code, client_id, lifecycle",
    "client_project_milestones": "id, business_unit_id, client_project_id, title, due_on, done_at",
    "client_quotes": "id, business_unit_id, number, client_id, status, current_version_id",
    "client_quote_versions": "id, business_unit_id, total, valid_until",
    "client_invoices": "id, business_unit_id, number, client_project_id, amount, due_on, state",
    "client_payments": "id, business_unit_id, invoice_id, cash_amount, withholding_amount, received_on, "
    "withholding_ref, status, recorded_at",
    # coffee shop
    "kopi_settings": "business_unit_id, day_cutoff_hour",
    "kopi_items": "*",
    "kopi_stock_balances": "*",
    "kopi_stock_movements": "id, business_unit_id, item_id, business_date, kind, quantity",
    "kopi_orders": "id, business_unit_id, business_date, channel_id, status, total, platform_fee, confirmed_at",
    "kopi_payments": "id, business_unit_id, order_id, business_date",
    "kopi_cash_movements": "id, business_unit_id, business_date",
    "kopi_refunds": "id, business_unit_id, order_id, amount, method, status, completed_business_date",
    "kopi_day_closes": "id, business_unit_id, business_date, expected_cash, counted_cash, closed_at",
    "kopi_marketplace_payouts": "id, business_unit_id, channel_id, period_start, period_end",
    "kopi_channels": "*",
    "kopi_channel_fees": "*",
    "kopi_products": "*",
    "kopi_product_prices": "*",
    "kopi_product_channel_prices": "*",
    "kopi_option_prices": "*",
    "kopi_recipes": "*",
    "kopi_recipe_lines": "*",
    "kopi_option_groups": "*",
    "kopi_options": "*",
    "kopi_option_recipe_lines": "*",
    # stock video
    "stock_platforms": "business_unit_id, platform_key, is_enabled",
    "stock_ideas": "id, business_unit_id, title, created_at",
    "stock_items": "id, business_unit_id, asset_id, asset_version_id, origin, task_id, facts_updated_at, status, "
    "current_metadata_version_id",
    "stock_metadata_versions": "id, business_unit_id, title, keywords, created_at",
    "stock_submissions": "id, business_unit_id, item_id, platform_key, metadata_version_id, status, requested_at, "
    "approved_at, submitted_at, updated_at",
    "stock_submission_transitions": "id, business_unit_id, submission_id, to_status, created_at",
    "assets": "id, business_unit_id, title, source, rights_status, rights_decided_at, archived_at",
    "review_decisions": "id, business_unit_id, version_id, decision, created_at",
    "version_inputs": "business_unit_id, output_version_id, input_asset_id",
    "royalty_imports": "id, business_unit_id, status",
    "royalty_lines": "id, business_unit_id, import_id, period_date, units, parse_status, submission_id",
}

MODEL_USAGE_TOTAL = """
    CREATE OR REPLACE FUNCTION app.model_usage_total(p_from timestamptz, p_to timestamptz) RETURNS numeric
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
    AS $$
        SELECT COALESCE(SUM(CASE WHEN status = 'RESERVED' THEN reserved_usd ELSE cost_usd END), 0)::numeric
        FROM app.model_usage_ledger
        WHERE created_at >= p_from AND created_at < p_to{evaluations}
    $$
"""


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent = attributes["runtime_role"], attributes["agent_worker_role"]
    scheduler = attributes["scheduler_role"]
    _create_evaluation_tables()
    _extend_the_usage_ledger()
    _create_feedback_table()
    _create_insight_tables()
    _create_automation_tables()
    _extend_notifications(NOTIFICATION_KINDS)
    op.execute(
        "ALTER TABLE app.worker_heartbeats ADD COLUMN model_id varchar(100), "
        f"ADD COLUMN effort varchar(10) CHECK (effort IN ({EFFORTS}))"
    )
    _create_guards()
    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )
    _restrict_automatic_runs(runtime, scheduler)
    for statement in _runtime_grants(runtime) + _agent_worker_grants(agent) + _scheduler_grants(scheduler):
        op.execute(statement)


def _create_evaluation_tables() -> None:
    op.execute(
        f"""
        CREATE TABLE app.agent_eval_runs (
            id uuid PRIMARY KEY,
            status varchar(20) NOT NULL CHECK (status IN ({EVAL_STATUSES})),
            provider varchar(20) NOT NULL,
            model_id varchar(100) NOT NULL,
            effort varchar(10) NOT NULL CHECK (effort IN ({EFFORTS})),
            max_cost_usd {USD} NOT NULL CHECK (max_cost_usd BETWEEN 0 AND 100),
            planned_calls smallint NOT NULL CHECK (planned_calls BETWEEN 1 AND 1000),
            failure_code varchar(60),
            started_by {USER},
            step_up_at timestamptz NOT NULL,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            finished_at timestamptz,
            CONSTRAINT uq_agent_eval_runs_idempotency UNIQUE (started_by, idempotency_key),
            CONSTRAINT ck_agent_eval_runs_finish CHECK ((status IN ({EVAL_OPEN})) = (finished_at IS NULL)),
            CONSTRAINT ck_agent_eval_runs_cancel CHECK ((status = 'CANCELLED') = (cancelled_by IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_agent_eval_runs_one_open ON app.agent_eval_runs ((true)) "
        f"WHERE status IN ({EVAL_OPEN})"
    )
    op.execute("CREATE INDEX ix_agent_eval_runs_created ON app.agent_eval_runs (created_at DESC)")
    op.execute(
        f"""
        CREATE TABLE app.agent_eval_scores (
            id uuid PRIMARY KEY,
            eval_run_id uuid NOT NULL REFERENCES app.agent_eval_runs (id) ON DELETE RESTRICT,
            suite varchar(40) NOT NULL CHECK (suite ~ '^[a-z][a-z0-9_]{{1,39}}$'),
            config varchar(20) NOT NULL CHECK (config IN ({EVAL_CONFIGS})),
            prompt_sha256 char(64) NOT NULL CHECK (prompt_sha256 {SHA256}),
            cases_sha256 char(64) NOT NULL CHECK (cases_sha256 {SHA256}),
            fingerprint char(64) NOT NULL CHECK (fingerprint {SHA256}),
            planned_calls smallint NOT NULL CHECK (planned_calls BETWEEN 1 AND 1000),
            security_passed smallint CHECK (security_passed BETWEEN 0 AND security_total),
            security_total smallint CHECK (security_total >= 0),
            function_passed smallint CHECK (function_passed BETWEEN 0 AND function_total),
            function_total smallint CHECK (function_total >= 0),
            max_call_cost_usd {USD} CHECK (max_call_cost_usd >= 0),
            passed boolean,
            CONSTRAINT uq_agent_eval_scores_suite UNIQUE (eval_run_id, suite, config),
            CONSTRAINT uq_agent_eval_scores_id_run UNIQUE (id, eval_run_id)
        )
        """
    )
    # Whether an automation may run: "is there a pass for exactly this engine, prompt and case set?"
    op.execute("CREATE INDEX ix_agent_eval_scores_passed ON app.agent_eval_scores (fingerprint) WHERE passed")
    op.execute(
        f"""
        CREATE TABLE app.agent_eval_results (
            id uuid PRIMARY KEY,
            eval_run_id uuid NOT NULL,
            score_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position >= 1),
            case_key varchar(40) NOT NULL CHECK (case_key ~ '^[a-z0-9_]{{3,40}}$'),
            repeat smallint NOT NULL CHECK (repeat BETWEEN 1 AND 10),
            status varchar(20) NOT NULL CHECK (status IN ('PENDING', 'RUNNING', {RESULT_DONE})),
            locked_by varchar(100),
            locked_until timestamptz,
            attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 10),
            proposals jsonb,
            checks jsonb,
            stop_reason varchar(40),
            cost_usd {USD} CHECK (cost_usd >= 0),
            duration_ms integer CHECK (duration_ms >= 0),
            error_code varchar(60),
            finished_at timestamptz,
            CONSTRAINT uq_agent_eval_results_case UNIQUE (score_id, case_key, repeat),
            CONSTRAINT fk_agent_eval_results_score FOREIGN KEY (score_id, eval_run_id)
                REFERENCES app.agent_eval_scores (id, eval_run_id) ON DELETE RESTRICT,
            CONSTRAINT ck_agent_eval_results_finish
                CHECK ((status IN ({RESULT_DONE})) = (finished_at IS NOT NULL)),
            CONSTRAINT ck_agent_eval_results_lease
                CHECK (status <> 'RUNNING' OR (locked_by IS NOT NULL AND locked_until IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_agent_eval_results_run ON app.agent_eval_results (eval_run_id, position)")


def _extend_the_usage_ledger() -> None:
    op.execute("ALTER TABLE app.model_usage_ledger ALTER COLUMN run_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE app.model_usage_ledger "
        "ADD COLUMN eval_run_id uuid REFERENCES app.agent_eval_runs (id) ON DELETE RESTRICT, "
        "ADD CONSTRAINT ck_model_usage_one_source CHECK (num_nonnulls(run_id, eval_run_id) = 1)"
    )
    op.execute(
        "CREATE INDEX ix_model_usage_eval ON app.model_usage_ledger (eval_run_id) WHERE eval_run_id IS NOT NULL"
    )
    op.execute(MODEL_USAGE_TOTAL.format(evaluations=" AND eval_run_id IS NULL"))
    # Aggregates over every unit, like model_usage_total: one number, never another unit's rows.
    for name, parameters, condition in (
        (
            "eval_usage_total",
            "p_from timestamptz, p_to timestamptz",
            "eval_run_id IS NOT NULL AND created_at >= p_from AND created_at < p_to",
        ),
        ("eval_run_usage", "p_eval uuid", "eval_run_id = p_eval"),
    ):
        op.execute(
            f"""
            CREATE FUNCTION app.{name}({parameters}) RETURNS numeric
                LANGUAGE sql STABLE SECURITY DEFINER
                SET search_path = pg_catalog, pg_temp
            AS $$
                SELECT COALESCE(SUM(CASE WHEN status = 'RESERVED' THEN reserved_usd ELSE cost_usd END), 0)::numeric
                FROM app.model_usage_ledger
                WHERE {condition}
            $$
            """
        )


def _create_feedback_table() -> None:
    op.execute(
        f"""
        CREATE TABLE app.agent_draft_feedback (
            id uuid PRIMARY KEY,
            {UNIT},
            step_id uuid NOT NULL,
            verdict varchar(10) NOT NULL CHECK (verdict IN ({VERDICTS})),
            reason varchar(20) CHECK (reason IN ({REASONS})),
            note varchar(300) CHECK (note IS NULL OR (verdict = 'NOT_USED' AND length(btrim(note)) > 0)),
            source varchar(10) NOT NULL CHECK (source IN ('BUTTON', 'ACTION')),
            decided_by {USER},
            decided_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_agent_draft_feedback_step UNIQUE (step_id),
            CONSTRAINT fk_agent_draft_feedback_step_same_unit FOREIGN KEY (step_id, business_unit_id)
                REFERENCES app.tool_executions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_agent_draft_feedback_reason CHECK ((verdict = 'NOT_USED') = (reason IS NOT NULL))
        )
        """
    )


def _create_insight_tables() -> None:
    op.execute(
        f"""
        CREATE TABLE app.insight_rule_settings (
            rule {RULE} PRIMARY KEY,
            enabled boolean NOT NULL,
            threshold smallint CHECK (threshold BETWEEN 0 AND 365),
            updated_by {USER},
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.insight_dismissals (
            id uuid PRIMARY KEY,
            {UNIT},
            rule {RULE} NOT NULL,
            subject_id varchar(100) NOT NULL CHECK (length(subject_id) > 0),
            kind varchar(10) NOT NULL CHECK (kind IN ('SNOOZE', 'DISMISS')),
            until_at timestamptz NOT NULL,
            reason varchar(300) CHECK (length(btrim(reason)) > 0),
            dismissed_by {USER},
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_insight_dismissals_reason CHECK ((kind = 'DISMISS') = (reason IS NOT NULL)),
            CONSTRAINT ck_insight_dismissals_ends
                CHECK (until_at > created_at AND until_at <= created_at + {DISMISSED_AT_MOST})
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_insight_dismissals_active ON app.insight_dismissals (business_unit_id, until_at)"
    )


def _create_automation_tables() -> None:
    consent = ", ".join(CONSENT)
    op.execute(
        f"""
        CREATE TABLE app.automations (
            key varchar(40) PRIMARY KEY CHECK (key ~ '^[a-z][a-z0-9_]{{2,39}}$'),
            stage varchar(10) NOT NULL CHECK (stage IN ({STAGES})),
            stage_before_suspension varchar(10) CHECK (stage_before_suspension IN ({LIVE_STAGES})),
            suspension_reason {REASON_CODE.format(column="suspension_reason")},
            activated_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            step_up_at timestamptz,
            enabled_since timestamptz,
            evidence_since timestamptz,
            valid_until timestamptz,
            renewal_reminded_at timestamptz,
            eval_score_id uuid REFERENCES app.agent_eval_scores (id) ON DELETE RESTRICT,
            consecutive_failures smallint NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT ck_automations_suspension
                CHECK (num_nonnulls(stage_before_suspension, suspension_reason)
                       = CASE WHEN stage = 'SUSPENDED' THEN 2 ELSE 0 END),
            CONSTRAINT ck_automations_consent
                CHECK (num_nonnulls({consent}) = CASE WHEN stage = 'OFF' THEN 0 ELSE {len(CONSENT)} END),
            CONSTRAINT ck_automations_consent_ends CHECK (valid_until <= step_up_at + {CONSENT_AT_MOST})
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.automation_firings (
            id uuid PRIMARY KEY,
            automation_key varchar(40) NOT NULL REFERENCES app.automations (key) ON DELETE RESTRICT,
            {UNIT},
            period_key varchar(10) NOT NULL CHECK (period_key ~ '^[0-9]{{4}}-(W[0-9]{{2}}|[0-9]{{2}}-[0-9]{{2}})$'),
            stage varchar(10) NOT NULL CHECK (stage IN ({LIVE_STAGES})),
            status varchar(10) NOT NULL CHECK (status IN ({FIRING_STATUSES})),
            reason_code {REASON_CODE.format(column="reason_code")},
            task_id uuid,
            recommendation_count smallint CHECK (recommendation_count >= 0),
            created_at timestamptz NOT NULL,
            finished_at timestamptz,
            CONSTRAINT uq_automation_firings_period UNIQUE (automation_key, period_key),
            CONSTRAINT uq_automation_firings_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_automation_firings_task UNIQUE (task_id),
            CONSTRAINT fk_automation_firings_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
            CONSTRAINT ck_automation_firings_finish CHECK ((status IN ({FIRING_OPEN})) = (finished_at IS NULL)),
            CONSTRAINT ck_automation_firings_reason
                CHECK (status NOT IN ('WAITING', 'FAILED', 'SKIPPED') OR reason_code IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_automation_firings_recent ON app.automation_firings (automation_key, created_at DESC)"
    )
    op.execute(
        "ALTER TABLE app.agent_runs ADD COLUMN automation_firing_id uuid, "
        "ADD CONSTRAINT fk_agent_runs_firing_same_unit FOREIGN KEY (automation_firing_id, business_unit_id) "
        "REFERENCES app.automation_firings (id, business_unit_id) ON DELETE RESTRICT"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_agent_runs_automation_firing ON app.agent_runs (automation_firing_id) "
        "WHERE automation_firing_id IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE app.scheduler_heartbeats (
            scheduler_id varchar(100) PRIMARY KEY,
            version varchar(40) NOT NULL,
            started_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.system_notices (
            kind {REASON_CODE.format(column="kind")},
            day date NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (kind, day)
        )
        """
    )


def _extend_notifications(kinds: str) -> None:
    op.execute("ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check")
    op.execute(
        f"ALTER TABLE app.notifications ADD CONSTRAINT notifications_kind_check CHECK (kind IN ({kinds}))"
    )


def _guard(name: str, body: str, declare: str = "") -> None:
    op.execute(
        f"""
        CREATE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            superuser boolean := (SELECT rolsuper FROM pg_roles WHERE rolname = current_user);
            {declare}
        BEGIN
            {body}
        END;
        $$
        """
    )


def _refuse(message: str, *arguments: str) -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = 'insufficient_privilege';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = ", ".join(f"'{column}'" for column in columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


def _create_guards() -> None:
    """What the guards hold for every role; an INSERT by a superuser (a restore, a test's setup) is left alone."""
    _guard(
        "guard_agent_eval_run",
        f"""
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.status <> 'QUEUED' THEN
                    {_refuse("an evaluation starts QUEUED")}
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' THEN
                {_refuse("evaluations are never removed")}
            END IF;
            IF OLD.finished_at IS NOT NULL THEN
                {_refuse("evaluation % is finished", "OLD.id")}
            END IF;
            IF {_changed_outside("status", "failure_code", "cancelled_by", "finished_at")} THEN
                {_refuse("an evaluation keeps its engine, limit and author")}
            END IF;
            IF OLD.status = 'RUNNING' AND NEW.status = 'QUEUED' THEN
                {_refuse("an evaluation does not go back to QUEUED")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_agent_eval_score",
        f"""
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.passed IS NOT NULL THEN
                    {_refuse("a score starts undecided")}
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' THEN
                {_refuse("evaluation scores are never removed")}
            END IF;
            IF OLD.passed IS NOT NULL THEN
                {_refuse("score % is decided", "OLD.id")}
            END IF;
            IF {
            _changed_outside(
                "security_passed",
                "security_total",
                "function_passed",
                "function_total",
                "max_call_cost_usd",
                "passed",
            )
        } THEN
                {_refuse("a score keeps its suite, configuration and fingerprint")}
            END IF;
            SELECT status INTO eval_status FROM app.agent_eval_runs WHERE id = OLD.eval_run_id;
            IF eval_status <> 'RUNNING' THEN
                {_refuse("a score is decided while its evaluation runs")}
            END IF;
            RETURN NEW;
        """,
        declare="eval_status text;",
    )
    _guard(
        "guard_agent_eval_result",
        f"""
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.status <> 'PENDING' THEN
                    {_refuse("a result starts PENDING")}
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' THEN
                {_refuse("evaluation results are never removed")}
            END IF;
            IF OLD.finished_at IS NOT NULL THEN
                {_refuse("result % is finished", "OLD.id")}
            END IF;
            IF {
            _changed_outside(
                "status",
                "locked_by",
                "locked_until",
                "attempts",
                "proposals",
                "checks",
                "stop_reason",
                "cost_usd",
                "duration_ms",
                "error_code",
                "finished_at",
            )
        } THEN
                {_refuse("a result keeps its case")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_agent_draft_feedback",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("ratings are never removed")}
            END IF;
            IF {
            _changed_outside("verdict", "reason", "note", "source", "decided_by", "decided_at", "version")
        } THEN
                {_refuse("a rating keeps its draft")}
            END IF;
            RETURN NEW;
        """,
    )
    _create_automation_guards()
    for table, operations in (
        ("agent_eval_run", "INSERT OR UPDATE OR DELETE"),
        ("agent_eval_score", "INSERT OR UPDATE OR DELETE"),
        ("agent_eval_result", "INSERT OR UPDATE OR DELETE"),
        ("agent_draft_feedback", "UPDATE OR DELETE"),
    ):
        target = table if table == "agent_draft_feedback" else f"{table}s"
        op.execute(
            f"CREATE TRIGGER trg_{table}_guard BEFORE {operations} ON app.{target} "
            f"FOR EACH ROW EXECUTE FUNCTION app.guard_{table}()"
        )
    # The API's grant allows it to end an evaluation; the policy says how: by cancelling it.
    runtime = context.config.attributes["runtime_role"]
    op.execute("ALTER TABLE app.agent_eval_runs ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY agent_eval_runs_workspace ON app.agent_eval_runs USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY agent_eval_runs_api_only_cancels ON app.agent_eval_runs AS RESTRICTIVE FOR UPDATE "
        f"TO \"{runtime}\" USING (true) WITH CHECK (status = 'CANCELLED')"
    )


def _create_automation_guards() -> None:
    _guard(
        "guard_automation",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("automations are switched off, never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.stage <> 'TRIAL' THEN
                    {_refuse("an automation starts in TRIAL")}
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.key <> OLD.key THEN
                {_refuse("an automation keeps its key")}
            END IF;
            IF current_user = TG_ARGV[0] AND NEW.stage NOT IN (OLD.stage, 'SUSPENDED') THEN
                {_refuse("the scheduler suspends an automation and does nothing else to its stage")}
            END IF;
            expired := OLD.stage = 'SUSPENDED' AND OLD.suspension_reason = 'APPROVAL_EXPIRED';
            IF NEW.stage = OLD.stage THEN
                IF NEW.stage_before_suspension IS DISTINCT FROM OLD.stage_before_suspension
                    OR NEW.suspension_reason IS DISTINCT FROM OLD.suspension_reason THEN
                    {_refuse("a suspension keeps its reason")}
                END IF;
            ELSIF NEW.stage = 'SUSPENDED' AND OLD.stage IN ({LIVE_STAGES}) THEN
                IF NOT pg_has_role(current_user, TG_ARGV[0], 'USAGE') THEN
                    {_refuse("only the scheduler suspends an automation")}
                END IF;
                IF NEW.stage_before_suspension <> OLD.stage THEN
                    {_refuse("the stage before the suspension was %", "OLD.stage")}
                END IF;
            ELSIF NOT (
                NEW.stage = 'OFF'
                OR (NEW.stage = 'TRIAL' AND OLD.stage IN ('OFF', 'SUSPENDED'))
                OR (NEW.stage = 'ACTIVE' AND OLD.stage = 'TRIAL')
                OR (NEW.stage = 'ACTIVE' AND expired AND OLD.stage_before_suspension = 'ACTIVE')
            ) THEN
                {_refuse("an automation does not move from % to %", "OLD.stage", "NEW.stage")}
            END IF;
            -- What a trial counts as evidence starts with that trial, and starts again after a suspension for cause.
            IF NEW.stage = 'OFF' THEN
                RETURN NEW;
            END IF;
            restarts := NEW.stage = 'TRIAL' AND OLD.stage IN ('OFF', 'SUSPENDED');
            IF NEW.evidence_since IS DISTINCT FROM OLD.evidence_since THEN
                IF NOT restarts OR NEW.evidence_since < OLD.updated_at THEN
                    {_refuse("the evidence of an automation starts with its trial")}
                END IF;
            ELSIF restarts AND NOT expired THEN
                {_refuse("the evidence starts again after a suspension for cause")}
            END IF;
            RETURN NEW;
        """,
        declare="expired boolean; restarts boolean;",
    )
    _guard(
        "guard_automation_firing",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("firings are never removed")}
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF OLD.finished_at IS NOT NULL THEN
                    {_refuse("firing % is finished", "OLD.id")}
                END IF;
                IF {
            _changed_outside(
                "stage", "status", "reason_code", "task_id", "recommendation_count", "finished_at"
            )
        } THEN
                    {_refuse("a firing keeps its automation and period")}
                END IF;
                IF OLD.status = 'RUNNING' AND (NEW.status = 'WAITING' OR NEW.stage <> OLD.stage) THEN
                    {_refuse("a running firing keeps its stage and does not go back to WAITING")}
                END IF;
                IF OLD.task_id IS NOT NULL AND NEW.task_id IS DISTINCT FROM OLD.task_id THEN
                    {_refuse("a firing keeps its task")}
                END IF;
                fires := OLD.status = 'WAITING' AND (NEW.status IN ('RUNNING', 'SUCCEEDED') OR NEW.stage <> OLD.stage);
                names_task := NEW.task_id IS DISTINCT FROM OLD.task_id;
            ELSE
                fires := true;
                names_task := NEW.task_id IS NOT NULL;
            END IF;
            IF superuser THEN
                RETURN NEW;
            END IF;
            IF fires THEN
                SELECT stage INTO automation_stage FROM app.automations WHERE key = NEW.automation_key;
                IF NEW.stage IS DISTINCT FROM automation_stage THEN
                    {_refuse("a firing records the stage its automation is in")}
                END IF;
            END IF;
            IF names_task AND app.task_exists(NEW.task_id) THEN
                {_refuse("a firing names a new task")}
            END IF;
            RETURN NEW;
        """,
        declare="automation_stage text; fires boolean; names_task boolean;",
    )
    # Aggregates nothing and shows nothing but yes or no: a task the scheduler cannot see counts too.
    op.execute(
        """
        CREATE FUNCTION app.task_exists(p_task uuid) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT EXISTS (SELECT 1 FROM app.tasks WHERE id = p_task)
        $$
        """
    )
    # Yes or no as well: the scheduler does not see people's runs, and closes no task under one.
    op.execute(
        f"""
        CREATE FUNCTION app.task_has_active_run(p_task uuid) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM app.agent_runs WHERE task_id = p_task AND status IN ({ACTIVE_RUN_STATUSES})
            )
        $$
        """
    )
    scheduler = context.config.attributes["scheduler_role"]
    for table, argument in (("automation", f"'{scheduler}'"), ("automation_firing", "")):
        op.execute(
            f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE OR DELETE ON app.{table}s "
            f"FOR EACH ROW EXECUTE FUNCTION app.guard_{table}({argument})"
        )


def _restrict_automatic_runs(runtime: str, scheduler: str) -> None:
    """Which tasks and runs the scheduler sees and creates; the API never creates an automatic run."""
    firing = "SELECT 1 FROM app.automation_firings f JOIN app.automations a ON a.key = f.automation_key WHERE"
    live = f"f.finished_at IS NULL AND a.stage IN ({LIVE_STAGES}) AND a.valid_until > now()"
    for table, name, command, role, check in (
        (
            "agent_runs",
            "agent_runs_api_starts_no_automatic_run",
            "INSERT",
            runtime,
            "automation_firing_id IS NULL",
        ),
        (
            "agent_runs",
            "agent_runs_scheduler_sees_automatic_runs",
            "SELECT",
            scheduler,
            "automation_firing_id IS NOT NULL",
        ),
        (
            "agent_runs",
            "agent_runs_scheduler_starts_live_firings",
            "INSERT",
            scheduler,
            f"status = 'RECEIVED' AND requester_session_id IS NULL AND EXISTS ({firing} "
            "f.id = agent_runs.automation_firing_id AND f.business_unit_id = agent_runs.business_unit_id "
            f"AND f.task_id = agent_runs.task_id AND a.activated_by = agent_runs.requested_by AND {live})",
        ),
        (
            "tasks",
            "tasks_scheduler_touches_its_own",
            "ALL",
            scheduler,
            "EXISTS (SELECT 1 FROM app.automation_firings f WHERE f.task_id = tasks.id)",
        ),
        (
            "tasks",
            "tasks_scheduler_creates_for_live_firings",
            "INSERT",
            scheduler,
            f"EXISTS ({firing} f.task_id = tasks.id AND f.business_unit_id = tasks.business_unit_id "
            f"AND a.activated_by = tasks.requested_by AND {live})",
        ),
    ):
        clause = "WITH CHECK" if command == "INSERT" else "USING"
        op.execute(
            f'CREATE POLICY {name} ON app.{table} AS RESTRICTIVE FOR {command} TO "{role}" {clause} ({check})'
        )


def _runtime_grants(role: str) -> list[str]:
    """The API starts, cancels and shows evaluations, records people's ratings and dismissals, and keeps the
    settings of the recommendation rules. It decides no score."""
    r = f'"{role}"'
    return [
        *(f"GRANT SELECT, INSERT ON app.{table} TO {r}" for table in EVAL_TABLES),
        f"GRANT UPDATE (status, cancelled_by, finished_at) ON app.agent_eval_runs TO {r}",
        f"GRANT SELECT, INSERT ON app.agent_draft_feedback TO {r}",
        "GRANT UPDATE (verdict, reason, note, source, decided_by, decided_at, version) "
        f"ON app.agent_draft_feedback TO {r}",
        f"GRANT UPDATE (model_id, effort) ON app.worker_heartbeats TO {r}",
        f"GRANT SELECT, INSERT ON app.insight_dismissals, app.insight_rule_settings TO {r}",
        "GRANT UPDATE (enabled, threshold, updated_by, updated_at, version) "
        f"ON app.insight_rule_settings TO {r}",
        # Switches automations on, off and back on (held by app.guard_automation); the firings are the scheduler's.
        f"GRANT SELECT, INSERT ON app.automations TO {r}",
        f"GRANT UPDATE (stage, stage_before_suspension, suspension_reason, {', '.join(CONSENT)}, "
        f"renewal_reminded_at, eval_score_id, consecutive_failures, updated_at, version) ON app.automations TO {r}",
        f"GRANT SELECT ON app.automation_firings, app.scheduler_heartbeats TO {r}",
        *_usage_functions(r),
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker works through a started evaluation: it claims results, records them and decides scores."""
    r = f'"{role}"'
    return [
        *(f"GRANT SELECT ON app.{table} TO {r}" for table in EVAL_TABLES),
        f"GRANT UPDATE (status, failure_code, finished_at) ON app.agent_eval_runs TO {r}",
        "GRANT UPDATE (security_passed, security_total, function_passed, function_total, max_call_cost_usd, "
        f"passed) ON app.agent_eval_scores TO {r}",
        "GRANT UPDATE (status, locked_by, locked_until, attempts, proposals, checks, stop_reason, cost_usd, "
        f"duration_ms, error_code, finished_at) ON app.agent_eval_results TO {r}",
        f"GRANT UPDATE (model_id, effort) ON app.worker_heartbeats TO {r}",
        # An automatic run is planned only while its automation runs, within that automation's own budget.
        f"GRANT SELECT (key, stage) ON app.automations TO {r}",
        f"GRANT SELECT (id, business_unit_id, automation_key) ON app.automation_firings TO {r}",
        *_usage_functions(r),
    ]


def _scheduler_grants(role: str) -> list[str]:
    """The scheduler: drafts and notices inside the application, and nothing of the business itself."""
    r = f'"{role}"'
    reads = [
        f"GRANT SELECT {'' if columns == '*' else f'({columns}) '}ON app.{table} TO {r}"
        for table, columns in SCHEDULER_READS.items()
    ]
    return [
        f"GRANT USAGE ON SCHEMA app TO {r}",
        f"GRANT EXECUTE ON FUNCTION app.current_user_id() TO {r}",
        f"GRANT EXECUTE ON FUNCTION app.model_usage_total(timestamptz, timestamptz) TO {r}",
        *(
            statement
            for function in TASK_FUNCTIONS
            for statement in (
                f"REVOKE ALL ON FUNCTION app.{function} FROM PUBLIC",
                f"GRANT EXECUTE ON FUNCTION app.{function} TO {r}",
            )
        ),
        *reads,
        f"GRANT SELECT (seq, entry_hash), INSERT ON app.audit_logs TO {r}",
        "GRANT INSERT ON app.tasks, app.agent_runs, app.agent_jobs, app.agent_events, app.notifications, "
        f"app.automation_firings, app.scheduler_heartbeats, app.system_notices TO {r}",
        f"GRANT UPDATE (status, assigned_agent_key, updated_at, version) ON app.tasks TO {r}",
        "GRANT UPDATE (stage, stage_before_suspension, suspension_reason, consecutive_failures, renewal_reminded_at, "
        f"updated_at, version) ON app.automations TO {r}",
        "GRANT UPDATE (stage, status, reason_code, task_id, recommendation_count, finished_at) "
        f"ON app.automation_firings TO {r}",
        f"GRANT UPDATE (version, started_at, last_seen_at) ON app.scheduler_heartbeats TO {r}",
    ]


def _usage_functions(role: str) -> list[str]:
    functions = ("app.eval_usage_total(timestamptz, timestamptz)", "app.eval_run_usage(uuid)")
    return [
        statement
        for function in functions
        for statement in (
            f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC",
            f"GRANT EXECUTE ON FUNCTION {function} TO {role}",
        )
    ]


def downgrade() -> None:
    for table, policy in EXTENDED_POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON app.{table}")
    op.execute("ALTER TABLE app.agent_runs DROP COLUMN automation_firing_id")
    op.execute(f"DELETE FROM app.notifications WHERE kind NOT IN ({OLD_NOTIFICATION_KINDS})")
    _extend_notifications(OLD_NOTIFICATION_KINDS)
    op.execute("DROP FUNCTION IF EXISTS app.eval_usage_total(timestamptz, timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS app.eval_run_usage(uuid)")
    op.execute(MODEL_USAGE_TOTAL.format(evaluations=""))
    op.execute("DELETE FROM app.model_usage_ledger WHERE eval_run_id IS NOT NULL")
    op.execute(
        "ALTER TABLE app.model_usage_ledger DROP CONSTRAINT ck_model_usage_one_source, DROP COLUMN eval_run_id"
    )
    op.execute("ALTER TABLE app.model_usage_ledger ALTER COLUMN run_id SET NOT NULL")
    op.execute("ALTER TABLE app.worker_heartbeats DROP COLUMN model_id, DROP COLUMN effort")
    op.execute(
        "DROP TABLE IF EXISTS "
        + ", ".join(f"app.{table}" for table in (*UNIT_TABLES, *WORKSPACE_TABLES, *reversed(EVAL_TABLES)))
        + " CASCADE"
    )
    for function in (*GUARD_FUNCTIONS, *TASK_FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS app.{function}")
    # The role outlives the schema objects (created by infra/postgres/roles.sh): leave it inert.
    scheduler = f'"{context.config.attributes["scheduler_role"]}"'
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA app FROM {scheduler}")
    op.execute(f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA app FROM {scheduler}")
    op.execute(f"REVOKE ALL ON SCHEMA app FROM {scheduler}")
