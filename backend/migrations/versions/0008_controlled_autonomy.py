"""Phase 6 controlled autonomy: evaluations of the agent (runs, scores per suite and configuration, one result per
case and repeat), model calls booked on an evaluation instead of a run, the engine a worker reports in its
heartbeat, people's ratings of drafts (+RLS), and the Owner's recommendations: the settings of their rules and what
was snoozed or dismissed (+RLS); with the least-privilege grants of the API role and of the agent worker
(docs/phase-6/DESIGN.md section 8, docs/phase-6/IMPLEMENTATION_PLAN.md).

Revision ID: 0008_controlled_autonomy
Revises: 0007_kopi_retail
Create Date: 2026-12-25

Evaluations are workspace-wide (no business unit): a case names the kind of unit it plays in, never a unit's data.
A pass is recorded by the agent worker alone, only while its evaluation runs. What is finished (an evaluation, a
decided score, a result) never changes and is never removed, by any role, superusers included.

``app.model_usage_total`` (the workspace's daily budget) leaves evaluations out; they have a budget of their own
(``app.eval_usage_total``), so the worst case of a day stays the sum of the two.

The recommendation rules live in code; ``insight_rule_settings`` holds only what the Owner changed. A snooze or a
dismissal is never changed or removed and ends within ``DISMISSED_AT_MOST``, so no problem is hidden for good.

Rollback plan: ``downgrade`` removes every object created here and gives ``model_usage_ledger`` its Phase 1 shape
back, which deletes the ledger rows of evaluations. Local/test only: evaluations, ratings, dismissals and spend are
records, so in staging/production do not downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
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

UNIT_TABLES = ("agent_draft_feedback", "insight_dismissals")
WORKSPACE_TABLES = ("insight_rule_settings",)
EVAL_TABLES = ("agent_eval_runs", "agent_eval_scores", "agent_eval_results")
GUARD_FUNCTIONS = (
    "guard_agent_eval_run()",
    "guard_agent_eval_score()",
    "guard_agent_eval_result()",
    "guard_agent_draft_feedback()",
)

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
    _create_evaluation_tables()
    _extend_the_usage_ledger()
    _create_feedback_table()
    _create_insight_tables()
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
    for statement in _runtime_grants(runtime) + _agent_worker_grants(agent):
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
        *_usage_functions(r),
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
    for function in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS app.{function}")
