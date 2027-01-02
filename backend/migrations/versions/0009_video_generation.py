"""Phase 7 video generation: projects (a script and what it is for), their versions (each the result of a script or of
one revision), the scenes of a version as typed data, the queue of its model calls, and the sheet of stills the
review looks at (+RLS); model calls booked on a version; two more kinds of media jobs and of notifications; with the
least-privilege grants of the API, the agent worker and the media worker (docs/phase-7/DESIGN.md section 8,
docs/phase-7/IMPLEMENTATION_PLAN.md).

Revision ID: 0009_video_generation
Revises: 0008_controlled_autonomy
Create Date: 2026-12-29

Three processes work on one version and each holds only its own part (``app.guard_video_version``): the API starts,
cancels and resumes it, the agent worker writes its plan, symbols and scenes, the media worker draws it. A version moves
along the machine of DESIGN section 4 and nowhere else, for every role. One runs per project. What a finished version
shows (plan, symbols, scenes, file) never changes, and nothing here is ever removed.

The canonical JSON of a scene and of the symbols is ``text``, not ``jsonb``: a scene that a revision leaves alone is
copied byte for byte and keeps its fingerprint, which ``jsonb`` (key order, number format) would not promise.

``app.model_usage_total`` (the agents' daily budget) leaves videos out; they have a budget of their own
(``app.video_usage_total``), as evaluations do. The functions of videos tell what was spent from what is held for
calls still running, and show sums only, never another unit's rows.

Rollback plan: ``downgrade`` removes every object created here and gives ``model_usage_ledger``, ``media_jobs`` and
``notifications`` their earlier shape back, which deletes the ledger rows of videos and the jobs and notifications of
the new kinds. Local/test only: scripts, versions and spend are records, so in staging/production do not downgrade;
roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md). Video files in object storage are not touched.
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0009_video_generation"
down_revision: str | None = "0008_controlled_autonomy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
UNIT = "business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT"
USER = "uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT"
SHA256 = "~ '^[0-9a-f]{64}$'"
CODE = "~ '^[A-Z][A-Z0-9_]{2,59}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"

RUNNING = ("QUEUED", "PLANNING", "DESIGNING", "WRITING", "STILLS", "REVIEWING", "DRAWING")
FINISHED = ("READY", "FAILED", "CANCELLED")
AGENT_MOVES = {
    "QUEUED": ("PLANNING", "FAILED"),
    "PLANNING": ("DESIGNING", "WRITING", "STILLS", "FAILED"),
    "DESIGNING": ("WRITING", "STILLS", "FAILED"),
    "WRITING": ("STILLS", "FAILED"),
    "REVIEWING": ("WRITING", "DRAWING", "FAILED"),
}
MEDIA_MOVES = {"STILLS": ("REVIEWING", "DRAWING", "FAILED"), "DRAWING": ("READY", "FAILED")}

OLD_MEDIA_JOB_KINDS = "'INGEST','RENDER','PURGE','SCAN_DOCUMENT','RENDER_PREVIEW'"
DRAWING_JOB_KINDS = "'DRAW_STILLS','DRAW_VIDEO'"
OLD_NOTIFICATION_KINDS = (
    "'APPROVAL_REQUESTED','APPROVAL_DECIDED','RUN_COMPLETED','RUN_FAILED','ASSET_READY','ASSET_REJECTED',"
    "'ASSET_QUARANTINED','RENDER_SUCCEEDED','RENDER_FAILED','AUTOMATION_RESULT','AUTOMATION_SUSPENDED',"
    "'INSIGHTS_DAILY','BUDGET_WARNING'"
)
NOTIFICATION_KINDS = f"{OLD_NOTIFICATION_KINDS},'VIDEO_READY','VIDEO_FAILED'"

# Children first: ``downgrade`` drops them in this order.
TABLES = ("video_stills", "video_steps", "video_scenes", "video_versions", "video_projects")
GUARDS = ("video_project", "video_version", "video_scene", "video_step")
USAGE_POLICY = "model_usage_api_books_no_video"

# What the two workers find out; the API starts a version with none of it.
AGENT_COLUMNS = (
    "provider",
    "model_id",
    "effort",
    "prompt_version",
    "plan",
    "symbols",
    "review_positions",
    "review_notes",
    "round",
)
MEDIA_COLUMNS = (
    "renderer",
    "storage_key",
    "sha256",
    "size_bytes",
    "duration_seconds",
    "qa_report",
    "tool_versions",
)
STATE_COLUMNS = ("status", "resume_status", "failure_code", "finished_at", "updated_at", "version")

MODEL_USAGE_TOTAL = """
    CREATE OR REPLACE FUNCTION app.model_usage_total(p_from timestamptz, p_to timestamptz) RETURNS numeric
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
    AS $$
        SELECT COALESCE(SUM(CASE WHEN status = 'RESERVED' THEN reserved_usd ELSE cost_usd END), 0)::numeric
        FROM app.model_usage_ledger
        WHERE created_at >= p_from AND created_at < p_to AND eval_run_id IS NULL{videos}
    $$
"""


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent, media = (attributes[name] for name in ("runtime_role", "agent_worker_role", "media_role"))
    _create_projects_and_versions()
    _create_scenes_steps_and_stills()
    _extend_the_usage_ledger()
    _set_kinds("media_jobs", f"{OLD_MEDIA_JOB_KINDS},{DRAWING_JOB_KINDS}")
    _set_kinds("notifications", NOTIFICATION_KINDS)
    _create_guards(runtime, agent, media)
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )
    _create_policies(runtime, agent, media)
    for statement in _runtime_grants(runtime) + _agent_worker_grants(agent) + _media_worker_grants(media):
        op.execute(statement)


def _create_projects_and_versions() -> None:
    op.execute(
        f"""
        CREATE TABLE app.video_projects (
            id uuid PRIMARY KEY,
            {UNIT},
            title varchar(120) CHECK (length(btrim(title)) > 0),
            script text NOT NULL CHECK (length(script) BETWEEN 10 AND 6000),
            purpose varchar(10) NOT NULL CHECK (purpose IN ('SOCIAL', 'STOCK')),
            format varchar(10) NOT NULL CHECK (format IN ('vertical', 'landscape', 'square')),
            requested_seconds smallint CHECK (requested_seconds BETWEEN 5 AND 60),
            status varchar(10) NOT NULL CHECK (status IN ('WORKING', 'REVIEW')),
            created_by {USER},
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_video_projects_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_video_projects_stock_format CHECK (purpose <> 'STOCK' OR format <> 'square')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_video_projects_unit ON app.video_projects (business_unit_id, updated_at DESC, id)"
    )
    op.execute(
        f"""
        CREATE TABLE app.video_versions (
            id uuid PRIMARY KEY,
            {UNIT},
            project_id uuid NOT NULL,
            number smallint NOT NULL CHECK (number >= 1),
            base_version_id uuid,
            instruction text CHECK (length(instruction) BETWEEN 3 AND 2000),
            instruction_position smallint CHECK (instruction_position BETWEEN 1 AND 12),
            status varchar(10) NOT NULL CHECK (status IN ({_quoted((*RUNNING, *FINISHED))})),
            resume_status varchar(10) CHECK (resume_status IN ({_quoted(RUNNING)})),
            failure_code varchar(60) CHECK (failure_code {CODE}),
            round smallint NOT NULL DEFAULT 1 CHECK (round BETWEEN 1 AND 2),
            provider varchar(20),
            model_id varchar(100),
            effort varchar(10),
            prompt_version varchar(40),
            plan jsonb CHECK (jsonb_typeof(plan) = 'object' AND octet_length(plan::text) <= 65536),
            symbols text CHECK (symbols IS JSON OBJECT AND octet_length(symbols) <= 65536),
            review_positions smallint[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(review_positions) <= 12 AND array_position(review_positions, NULL) IS NULL),
            review_notes jsonb CHECK (jsonb_typeof(review_notes) = 'array' AND octet_length(review_notes::text) <= 65536),
            renderer varchar(20),
            storage_key varchar(300),
            sha256 char(64) CHECK (sha256 {SHA256}),
            size_bytes bigint CHECK (size_bytes > 0),
            duration_seconds numeric(6, 3) CHECK (duration_seconds > 0),
            qa_report jsonb CHECK (jsonb_typeof(qa_report) = 'object'),
            tool_versions jsonb CHECK (jsonb_typeof(tool_versions) = 'object'),
            requested_by {USER},
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            finished_at timestamptz,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_video_versions_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_video_versions_id_project UNIQUE (id, project_id),
            CONSTRAINT uq_video_versions_number UNIQUE (project_id, number),
            CONSTRAINT uq_video_versions_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT fk_video_versions_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.video_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_video_versions_base_same_project FOREIGN KEY (base_version_id, project_id)
                REFERENCES app.video_versions (id, project_id) ON DELETE RESTRICT,
            CONSTRAINT ck_video_versions_revision CHECK (
                (base_version_id IS NULL) = (instruction IS NULL)
                AND (instruction_position IS NULL OR instruction IS NOT NULL)
            ),
            CONSTRAINT ck_video_versions_finish
                CHECK ((status IN ({_quoted(FINISHED)})) = (finished_at IS NOT NULL)),
            CONSTRAINT ck_video_versions_failure
                CHECK (num_nonnulls(resume_status, failure_code) = CASE WHEN status = 'FAILED' THEN 2 ELSE 0 END),
            CONSTRAINT ck_video_versions_cancel CHECK ((status = 'CANCELLED') = (cancelled_by IS NOT NULL)),
            CONSTRAINT ck_video_versions_file CHECK (
                status <> 'READY' OR num_nonnulls(storage_key, sha256, size_bytes, duration_seconds) = 4
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_video_versions_one_running ON app.video_versions (project_id) "
        f"WHERE status IN ({_quoted(RUNNING)})"
    )
    op.execute(
        "CREATE INDEX ix_video_versions_requester ON app.video_versions (requested_by, created_at DESC)"
    )


def _create_scenes_steps_and_stills() -> None:
    op.execute(
        f"""
        CREATE TABLE app.video_scenes (
            id uuid PRIMARY KEY,
            {UNIT},
            version_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 12),
            description varchar(1000) NOT NULL CHECK (length(btrim(description)) > 0),
            seconds numeric(4, 1) NOT NULL CHECK (seconds BETWEEN 2 AND 12),
            action varchar(10) NOT NULL CHECK (action IN ('TETAP', 'UBAH', 'TAMBAH')),
            source_position smallint CHECK (source_position BETWEEN 1 AND 12),
            data text CHECK (data IS JSON OBJECT AND octet_length(data) <= 32768),
            data_sha256 char(64) CHECK (data_sha256 {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_video_scenes_position UNIQUE (version_id, position),
            CONSTRAINT fk_video_scenes_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_video_scenes_fingerprint CHECK ((data IS NULL) = (data_sha256 IS NULL)),
            CONSTRAINT ck_video_scenes_kept CHECK (action <> 'TETAP' OR data IS NOT NULL)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.video_steps (
            id uuid PRIMARY KEY,
            {UNIT},
            version_id uuid NOT NULL,
            kind varchar(10) NOT NULL CHECK (kind IN ('PLAN', 'REVISE', 'SYMBOLS', 'SCENE', 'REVIEW')),
            position smallint CHECK (position BETWEEN 1 AND 12),
            round smallint NOT NULL DEFAULT 1 CHECK (round BETWEEN 1 AND 2),
            status varchar(10) NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED')),
            attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 10),
            feedback jsonb CHECK (jsonb_typeof(feedback) = 'array' AND octet_length(feedback::text) <= 32768),
            refused_answer text CHECK (octet_length(refused_answer) <= 65536),
            run_after timestamptz NOT NULL,
            locked_by varchar(100),
            locked_until timestamptz,
            lease_token uuid,
            error_code varchar(60) CHECK (error_code {CODE}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            finished_at timestamptz,
            CONSTRAINT uq_video_steps_once UNIQUE NULLS NOT DISTINCT (version_id, kind, position, round),
            CONSTRAINT fk_video_steps_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_video_steps_position CHECK ((kind = 'SCENE') = (position IS NOT NULL)),
            CONSTRAINT ck_video_steps_finish CHECK ((status IN ('DONE', 'FAILED')) = (finished_at IS NOT NULL)),
            CONSTRAINT ck_video_steps_lease CHECK (
                status <> 'RUNNING' OR num_nonnulls(locked_by, locked_until, lease_token) = 3
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_video_steps_ready ON app.video_steps (run_after) WHERE status = 'PENDING'")
    op.execute("CREATE INDEX ix_video_steps_lease ON app.video_steps (locked_until) WHERE status = 'RUNNING'")
    # One sheet per version, replaced when it is drawn again. In the database, like the PDFs of clients: the process
    # that holds the model key needs the picture and gets no access to object storage.
    op.execute(
        f"""
        CREATE TABLE app.video_stills (
            version_id uuid PRIMARY KEY,
            {UNIT},
            round smallint NOT NULL CHECK (round BETWEEN 1 AND 2),
            image bytea NOT NULL CHECK (octet_length(image) BETWEEN 1 AND 1048576),
            findings jsonb NOT NULL CHECK (jsonb_typeof(findings) = 'array'),
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_video_stills_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )


def _extend_the_usage_ledger() -> None:
    op.execute(
        "ALTER TABLE app.model_usage_ledger ADD COLUMN video_version_id uuid, "
        "ADD CONSTRAINT fk_model_usage_video_same_unit FOREIGN KEY (video_version_id, business_unit_id) "
        "REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT, "
        "DROP CONSTRAINT ck_model_usage_one_source, "
        "ADD CONSTRAINT ck_model_usage_one_source CHECK (num_nonnulls(run_id, eval_run_id, video_version_id) = 1)"
    )
    op.execute(
        "CREATE INDEX ix_model_usage_video ON app.model_usage_ledger (video_version_id) "
        "WHERE video_version_id IS NOT NULL"
    )
    op.execute(MODEL_USAGE_TOTAL.format(videos=" AND video_version_id IS NULL"))
    for name, parameters, condition in (
        (
            "video_usage_total",
            "p_from timestamptz, p_to timestamptz",
            "video_version_id IS NOT NULL AND created_at >= p_from AND created_at < p_to",
        ),
        ("video_version_usage", "p_version uuid", "video_version_id = p_version"),
    ):
        op.execute(
            f"""
            CREATE FUNCTION app.{name}({parameters}) RETURNS TABLE (spent numeric, held numeric)
                LANGUAGE sql STABLE SECURITY DEFINER
                SET search_path = pg_catalog, pg_temp
            AS $$
                SELECT COALESCE(SUM(cost_usd) FILTER (WHERE status <> 'RESERVED'), 0)::numeric,
                       COALESCE(SUM(reserved_usd) FILTER (WHERE status = 'RESERVED'), 0)::numeric
                FROM app.model_usage_ledger
                WHERE {condition}
            $$
            """
        )


def _set_kinds(table: str, kinds: str) -> None:
    op.execute(f"ALTER TABLE app.{table} DROP CONSTRAINT {table}_kind_check")
    op.execute(f"ALTER TABLE app.{table} ADD CONSTRAINT {table}_kind_check CHECK (kind IN ({kinds}))")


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


def _refuse(message: str, *arguments: str, code: str = "insufficient_privilege") -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = '{code}';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = _quoted(columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


def _moves(moves: dict[str, tuple[str, ...]]) -> str:
    """SQL: whether OLD.status -> NEW.status is one of ``moves``."""
    pairs = ", ".join(f"('{old}', '{new}')" for old, targets in moves.items() for new in targets)
    return f"(OLD.status, NEW.status) IN ({pairs})"


def _create_guards(runtime: str, agent: str, media: str) -> None:
    """What the guards hold for every role; an INSERT by a superuser (a restore, a test's setup) is left alone except
    for the unit a project belongs to."""
    _guard(
        "guard_video_project",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("video projects are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id AND code = 'STOCK_VIDEO'
                ) THEN
                    {_refuse("videos belong to the stock unit", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside("title", "status", "updated_at", "version")} THEN
                {_refuse("a video project keeps its script and purpose")}
            END IF;
            IF OLD.title IS NOT NULL AND NEW.title IS DISTINCT FROM OLD.title THEN
                {_refuse("a video project keeps its title")}
            END IF;
            RETURN NEW;
        """,
    )
    content = ("plan", "symbols")
    _guard(
        "guard_video_version",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("video versions are never removed")}
            END IF;
            IF {_changed_outside(*STATE_COLUMNS, "cancelled_by", *AGENT_COLUMNS, *MEDIA_COLUMNS)} THEN
                {_refuse("a video version keeps its request")}
            END IF;
            IF OLD.status IN ('READY', 'CANCELLED') OR OLD.status = 'FAILED' AND NEW.status = 'FAILED' THEN
                {_refuse("video version % is finished", "OLD.id")}
            END IF;
            IF NEW.status <> OLD.status AND NOT (
                ((superuser OR current_user = TG_ARGV[0]) AND (
                    (OLD.status <> 'FAILED' AND NEW.status = 'CANCELLED')
                    OR (OLD.status = 'FAILED' AND NEW.status = OLD.resume_status)
                ))
                OR ((superuser OR current_user = TG_ARGV[1]) AND {_moves(AGENT_MOVES)})
                OR ((superuser OR current_user = TG_ARGV[2]) AND {_moves(MEDIA_MOVES)})
            ) THEN
                {_refuse("a video version does not move from % to % here", "OLD.status", "NEW.status")}
            END IF;
            IF NEW.status = 'FAILED' AND OLD.status <> 'FAILED' AND NEW.resume_status IS DISTINCT FROM OLD.status THEN
                {_refuse("a failed version resumes where it stopped")}
            END IF;
            IF NEW.round <> OLD.round AND (OLD.status, NEW.status) <> ('REVIEWING', 'WRITING')
                OR (OLD.status, NEW.status) = ('REVIEWING', 'WRITING') AND NEW.round <> OLD.round + 1
                OR (OLD.status, NEW.status) = ('STILLS', 'REVIEWING') AND OLD.round <> 1 THEN
                {_refuse("the scenes of a version are reviewed and rewritten once")}
            END IF;
            IF OLD.status NOT IN ('QUEUED', 'PLANNING', 'DESIGNING')
                AND ({" OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in content)}) THEN
                {_refuse("the plan of a version is settled before its scenes are written")}
            END IF;
            IF OLD.provider IS NOT NULL AND NEW.provider IS DISTINCT FROM OLD.provider THEN
                {_refuse("a video version keeps its engine")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_video_scene",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("the scenes of a version are never removed")}
            END IF;
            IF TG_OP = 'INSERT' AND superuser THEN
                RETURN NEW;
            END IF;
            SELECT status INTO version_status FROM app.video_versions WHERE id = NEW.version_id;
            IF TG_OP = 'INSERT' THEN
                IF version_status IS DISTINCT FROM 'PLANNING' THEN
                    {_refuse("scenes are named by the plan of a version")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside("data", "data_sha256", "updated_at")} THEN
                {_refuse("a scene keeps its place in the plan")}
            END IF;
            IF version_status IS DISTINCT FROM 'WRITING' THEN
                {_refuse("scenes are written while their version is WRITING")}
            END IF;
            RETURN NEW;
        """,
        declare="version_status text;",
    )
    _guard(
        "guard_video_step",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("video steps are never removed")}
            END IF;
            IF OLD.status = 'DONE' THEN
                {_refuse("video step % is done", "OLD.id")}
            END IF;
            IF NOT superuser AND current_user = TG_ARGV[0] AND OLD.status <> 'FAILED' THEN
                {_refuse("the API queues failed steps again and touches no other")}
            END IF;
            IF {
            _changed_outside(
                "status",
                "attempts",
                "feedback",
                "refused_answer",
                "run_after",
                "locked_by",
                "locked_until",
                "lease_token",
                "error_code",
                "updated_at",
                "finished_at",
            )
        } THEN
                {_refuse("a video step keeps its work")}
            END IF;
            IF OLD.status = 'FAILED' AND (NEW.status <> 'PENDING' OR NOT superuser AND current_user <> TG_ARGV[0]) THEN
                {_refuse("a failed step is queued again by a person")}
            END IF;
            RETURN NEW;
        """,
    )
    for name, operations, arguments in (
        ("video_project", "INSERT OR UPDATE OR DELETE", ()),
        ("video_version", "UPDATE OR DELETE", (runtime, agent, media)),
        ("video_scene", "INSERT OR UPDATE OR DELETE", ()),
        ("video_step", "UPDATE OR DELETE", (runtime,)),
    ):
        op.execute(
            f"CREATE TRIGGER trg_{name}_guard BEFORE {operations} ON app.{name}s "
            f"FOR EACH ROW EXECUTE FUNCTION app.guard_{name}({_quoted(arguments)})"
        )
    # media_jobs has no row-level security (documented exemption), so a trigger says which jobs the agent worker, new to
    # this queue, may add.
    _guard(
        "guard_media_job_of_agent",
        f"""
            IF NEW.kind NOT IN ({DRAWING_JOB_KINDS}) AND NOT superuser THEN
                {_refuse("the agent worker queues drawings and no other media job")}
            END IF;
            RETURN NEW;
        """,
    )
    op.execute(
        "CREATE TRIGGER trg_media_job_of_agent_guard BEFORE INSERT ON app.media_jobs "
        f"FOR EACH ROW WHEN (current_user = '{agent}') EXECUTE FUNCTION app.guard_media_job_of_agent()"
    )


def _create_policies(runtime: str, agent: str, media: str) -> None:
    """What a role may put into a new row, which grants cannot say (each ANDed with the unit policy)."""
    unset = " AND ".join(
        f"{column} IS NULL"
        for column in (*AGENT_COLUMNS, *MEDIA_COLUMNS)
        if column not in {"round", "review_positions"}
    )
    fresh = (
        "status = 'PENDING' AND attempts = 0 AND feedback IS NULL AND refused_answer IS NULL "
        "AND error_code IS NULL AND lease_token IS NULL"
    )
    for table, name, role, check in (
        ("video_projects", "api_starts_projects", runtime, "status = 'WORKING'"),
        (
            "video_versions",
            "api_starts_versions",
            runtime,
            f"status = 'QUEUED' AND round = 1 AND review_positions = '{{}}' AND {unset}",
        ),
        ("video_steps", "api_queues_plans", runtime, f"kind IN ('PLAN', 'REVISE') AND {fresh}"),
        ("video_steps", "agent_queues_writing", agent, f"kind IN ('SYMBOLS', 'SCENE') AND {fresh}"),
        ("video_steps", "media_queues_reviews", media, f"kind = 'REVIEW' AND round = 1 AND {fresh}"),
    ):
        op.execute(
            f'CREATE POLICY {table}_{name} ON app.{table} AS RESTRICTIVE FOR INSERT TO "{role}" WITH CHECK ({check})'
        )
    # The API may write this table since Phase 1. The limits of videos count these rows, so for them only the agent
    # worker reserves and settles.
    for name, clause in (("insert", "FOR INSERT TO {} WITH CHECK"), ("update", "FOR UPDATE TO {} USING")):
        op.execute(
            f"CREATE POLICY {USAGE_POLICY}_{name} ON app.model_usage_ledger AS RESTRICTIVE "
            f"{clause.format(f'"{runtime}"')} (video_version_id IS NULL)"
        )


def _runtime_grants(role: str) -> list[str]:
    """The API: what a person asks for. It starts a project and its versions, cancels or resumes one, and shows them."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT, INSERT ON app.video_projects, app.video_versions, app.video_steps TO {r}",
        f"GRANT SELECT ON app.video_scenes, app.video_stills TO {r}",
        f"GRANT UPDATE (status, updated_at, version) ON app.video_projects TO {r}",
        f"GRANT UPDATE ({', '.join(STATE_COLUMNS)}, cancelled_by) ON app.video_versions TO {r}",
        "GRANT UPDATE (status, attempts, feedback, refused_answer, run_after, error_code, finished_at, updated_at) "
        f"ON app.video_steps TO {r}",
        *_usage_functions(
            r, "app.video_usage_total(timestamptz, timestamptz)", "app.video_version_usage(uuid)"
        ),
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker: what the model writes. It never sees a file and never names one."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT ON {', '.join(f'app.{table}' for table in TABLES)} TO {r}",
        f"GRANT UPDATE (title, status, updated_at, version) ON app.video_projects TO {r}",
        f"GRANT UPDATE ({', '.join((*STATE_COLUMNS, *AGENT_COLUMNS))}) ON app.video_versions TO {r}",
        f"GRANT INSERT ON app.video_scenes, app.video_steps, app.media_jobs TO {r}",
        f"GRANT UPDATE (data, data_sha256, updated_at) ON app.video_scenes TO {r}",
        "GRANT UPDATE (status, attempts, feedback, refused_answer, run_after, locked_by, locked_until, lease_token, "
        f"error_code, finished_at, updated_at) ON app.video_steps TO {r}",
        *_usage_functions(
            r, "app.video_usage_total(timestamptz, timestamptz)", "app.video_version_usage(uuid)"
        ),
    ]


def _media_worker_grants(role: str) -> list[str]:
    """The media worker: what is drawn. It reads the data of the scenes and writes stills, the file and its checks."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT ON app.video_projects, app.video_versions, app.video_scenes, app.video_stills TO {r}",
        f"GRANT UPDATE (status, updated_at, version) ON app.video_projects TO {r}",
        f"GRANT UPDATE ({', '.join((*STATE_COLUMNS, *MEDIA_COLUMNS))}) ON app.video_versions TO {r}",
        f"GRANT INSERT ON app.video_steps, app.video_stills TO {r}",
        f"GRANT UPDATE (round, image, findings, created_at) ON app.video_stills TO {r}",
        *_usage_functions(r, "app.video_version_usage(uuid)"),
    ]


def _usage_functions(role: str, *functions: str) -> list[str]:
    return [
        statement
        for function in functions
        for statement in (
            f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC",
            f"GRANT EXECUTE ON FUNCTION {function} TO {role}",
        )
    ]


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_media_job_of_agent_guard ON app.media_jobs")
    op.execute("DROP FUNCTION IF EXISTS app.guard_media_job_of_agent()")
    agent = context.config.attributes["agent_worker_role"]
    op.execute(f'REVOKE INSERT ON app.media_jobs FROM "{agent}"')
    op.execute(f"DELETE FROM app.media_jobs WHERE kind NOT IN ({OLD_MEDIA_JOB_KINDS})")
    _set_kinds("media_jobs", OLD_MEDIA_JOB_KINDS)
    op.execute(f"DELETE FROM app.notifications WHERE kind NOT IN ({OLD_NOTIFICATION_KINDS})")
    _set_kinds("notifications", OLD_NOTIFICATION_KINDS)
    op.execute("DROP FUNCTION IF EXISTS app.video_usage_total(timestamptz, timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS app.video_version_usage(uuid)")
    op.execute(MODEL_USAGE_TOTAL.format(videos=""))
    for name in ("insert", "update"):
        op.execute(f"DROP POLICY IF EXISTS {USAGE_POLICY}_{name} ON app.model_usage_ledger")
    op.execute("DELETE FROM app.model_usage_ledger WHERE video_version_id IS NOT NULL")
    op.execute(
        "ALTER TABLE app.model_usage_ledger DROP CONSTRAINT ck_model_usage_one_source, DROP COLUMN video_version_id, "
        "ADD CONSTRAINT ck_model_usage_one_source CHECK (num_nonnulls(run_id, eval_run_id) = 1)"
    )
    op.execute(f"DROP TABLE IF EXISTS {', '.join(f'app.{table}' for table in TABLES)} CASCADE")
    for name in GUARDS:
        op.execute(f"DROP FUNCTION IF EXISTS app.guard_{name}()")
