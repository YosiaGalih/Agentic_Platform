"""Final videos (docs/phase-7/DESIGN.md sections 5.6, 5.7, 8 and 14; plan docs/phase-7/IMPLEMENTATION_PLAN_M2.md).

A person says that a version is final. That is a row of its own, ``video_finals``: who said it, what they confirmed and
which music it gets. The version itself stays as it is, so "a finished version never changes" holds for every role, and
one version can be made final twice (with other music) without losing the first. The media worker makes the file: a new
asset in the library with a version whose provenance is ``GENERATED``, and only then is the project ``FINAL``.

* ``video_projects`` moves WORKING, REVIEW, FINALIZING, FINAL, and a trigger says which process makes which move. It is
  FINAL only when a final of it was made.
* ``video_versions.files_removed_at``: the file of an old version is removed by the retention sweep of the media worker
  and may be drawn again by a person, without any AI. Nothing else of a finished version ever changes.
* ``asset_versions.provenance`` and ``stock_items.origin`` accept ``GENERATED``; such a version names its final.
* The picture in ``video_stills`` goes with such a file, never while its version is being made. What the program found
  in it stays: whoever makes the version final later has to be able to read it.
* ``media_jobs`` learns ``FINALIZE_VIDEO``; the agent worker still queues drawings only.

Revision ID: 0010_video_finals
Revises: 0009_video_generation
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while no video was made final and no file was removed (0009 cannot say either), and
refuses otherwise. It puts the guards, the kinds and the constraints of 0009 back. Stop the media worker first: a worker
of this release would fail to record a final. In staging/production do not downgrade; roll forward, or restore from
backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0010_video_finals"
down_revision: str | None = "0009_video_generation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
CODE = "~ '^[A-Z][A-Z0-9_]{2,59}$'"
OLD_MEDIA_JOB_KINDS = "'INGEST','RENDER','PURGE','SCAN_DOCUMENT','RENDER_PREVIEW','DRAW_STILLS','DRAW_VIDEO'"

PROJECT_MOVES = {
    "runtime": (("WORKING", "REVIEW"), ("REVIEW", "WORKING"), ("REVIEW", "FINALIZING"), ("FINAL", "REVIEW")),
    "agent": (("WORKING", "REVIEW"),),
    "media": (("WORKING", "REVIEW"), ("FINALIZING", "REVIEW"), ("FINALIZING", "FINAL")),
}
# As 0009 wrote them.
AGENT_MOVES = {
    "QUEUED": ("PLANNING", "FAILED"),
    "PLANNING": ("DESIGNING", "WRITING", "STILLS", "FAILED"),
    "DESIGNING": ("WRITING", "STILLS", "FAILED"),
    "WRITING": ("STILLS", "FAILED"),
    "REVIEWING": ("WRITING", "DRAWING", "FAILED"),
}
MEDIA_MOVES = {"STILLS": ("REVIEWING", "DRAWING", "FAILED"), "DRAWING": ("READY", "FAILED")}
STATE_COLUMNS = ("status", "resume_status", "failure_code", "finished_at", "updated_at", "version")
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


def _refuse(message: str, *arguments: str, code: str = "insufficient_privilege") -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = '{code}';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = ", ".join(f"'{column}'" for column in columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


def _moves(moves: Sequence[tuple[str, str]]) -> str:
    """SQL: whether OLD.status -> NEW.status is one of ``moves``."""
    pairs = ", ".join(f"('{old}', '{new}')" for old, new in moves)
    return f"(OLD.status, NEW.status) IN ({pairs})"


def _flat(moves: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    return [(old, new) for old, targets in moves.items() for new in targets]


def _guard(name: str, body: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            superuser boolean := (SELECT rolsuper FROM pg_roles WHERE rolname = current_user);

        BEGIN
            {body}
        END;
        $$
        """
    )


def _guard_projects(*, with_finals: bool) -> None:
    moves = ""
    if with_finals:
        allowed = " OR ".join(
            f"((superuser OR current_user = TG_ARGV[{n}]) AND {_moves(PROJECT_MOVES[role])})"
            for n, role in enumerate(("runtime", "agent", "media"))
        )
        moves = f"""
            IF NEW.status <> OLD.status AND NOT ({allowed}) THEN
                {_refuse("a video project does not move from % to % here", "OLD.status", "NEW.status")}
            END IF;
            IF NEW.status = 'FINAL' AND OLD.status <> 'FINAL' AND NOT EXISTS (
                SELECT 1 FROM app.video_finals WHERE project_id = NEW.id AND status = 'DONE'
            ) THEN
                {_refuse("a video project is final when a final of it was made")}
            END IF;
        """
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
            {moves}
            RETURN NEW;
        """,
    )


def _guard_versions(*, with_finals: bool) -> None:
    """What 0009 holds, and with finals: the file of a finished version may go (retention) and be drawn again."""
    files = stopped = ""
    media = MEDIA_COLUMNS
    if with_finals:
        media = (*MEDIA_COLUMNS, "files_removed_at")
        files = f"""
            IF OLD.status = 'READY' AND NEW.status = 'READY' AND OLD.storage_key IS NOT NULL
                AND NEW.storage_key IS NULL AND (superuser OR current_user = TG_ARGV[2])
                AND NOT ({_changed_outside("storage_key", "files_removed_at", "updated_at", "version")}) THEN
                IF EXISTS (SELECT 1 FROM app.video_finals WHERE version_id = OLD.id AND status <> 'FAILED') THEN
                    {_refuse("the file behind a final video is kept")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.status = 'READY' AND NEW.status = 'DRAWING' AND OLD.files_removed_at IS NOT NULL
                AND (superuser OR current_user = TG_ARGV[0]) AND NOT ({_changed_outside(*STATE_COLUMNS)}) THEN
                RETURN NEW;
            END IF;
        """
        stopped = """
                    OR (OLD.status = 'DRAWING' AND NEW.status = 'READY' AND NEW.files_removed_at IS NOT NULL)
        """
    _guard(
        "guard_video_version",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("video versions are never removed")}
            END IF;
            IF {_changed_outside(*STATE_COLUMNS, "cancelled_by", *AGENT_COLUMNS, *media)} THEN
                {_refuse("a video version keeps its request")}
            END IF;
            {files}
            IF OLD.status IN ('READY', 'CANCELLED') OR OLD.status = 'FAILED' AND NEW.status = 'FAILED' THEN
                {_refuse("video version % is finished", "OLD.id")}
            END IF;
            IF NEW.status <> OLD.status AND NOT (
                ((superuser OR current_user = TG_ARGV[0]) AND (
                    (OLD.status <> 'FAILED' AND NEW.status = 'CANCELLED')
                    OR (OLD.status = 'FAILED' AND NEW.status = OLD.resume_status)
                    {stopped}
                ))
                OR ((superuser OR current_user = TG_ARGV[1]) AND {_moves(_flat(AGENT_MOVES))})
                OR ((superuser OR current_user = TG_ARGV[2]) AND {_moves(_flat(MEDIA_MOVES))})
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
                AND (NEW.plan IS DISTINCT FROM OLD.plan OR NEW.symbols IS DISTINCT FROM OLD.symbols) THEN
                {_refuse("the plan of a version is settled before its scenes are written")}
            END IF;
            IF OLD.provider IS NOT NULL AND NEW.provider IS DISTINCT FROM OLD.provider THEN
                {_refuse("a video version keeps its engine")}
            END IF;
            RETURN NEW;
        """,
    )


def _guard_finals() -> None:
    _guard(
        "guard_video_final",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("final videos are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF superuser THEN
                    RETURN NEW;
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM app.video_versions v JOIN app.video_projects p ON p.id = v.project_id
                    WHERE v.id = NEW.version_id AND v.status = 'READY' AND v.storage_key IS NOT NULL
                        AND p.status = 'FINALIZING'
                        AND (p.purpose <> 'STOCK' OR NEW.no_writing IS TRUE AND NEW.music_version_id IS NULL)
                ) THEN
                    {_refuse("only a finished version that a person looked at becomes final")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.status <> 'WORKING' THEN
                {_refuse("final video % is settled", "OLD.id")}
            END IF;
            IF {_changed_outside("status", "failure_code", "finished_at", "updated_at")} THEN
                {_refuse("a final video keeps what was asked")}
            END IF;
            IF NEW.status = 'DONE' AND NOT EXISTS (
                SELECT 1 FROM app.asset_versions WHERE video_final_id = NEW.id AND scan_status = 'CLEAN'
            ) THEN
                {_refuse("a final video is done when its file is in the library")}
            END IF;
            RETURN NEW;
        """,
    )


def _guard_stills() -> None:
    """The sheet of pictures goes with the file of a version, never while the version is being made. What was found in
    it stays."""
    _guard(
        "guard_video_still",
        f"""
            IF NEW.image IS NULL AND EXISTS (
                SELECT 1 FROM app.video_versions
                WHERE id = OLD.version_id AND status NOT IN ('READY', 'FAILED', 'CANCELLED')
            ) THEN
                {_refuse("the stills of a version stay while it is being made")}
            END IF;
            RETURN NEW;
        """,
    )


def _trigger(name: str, operations: str, *arguments: str) -> None:
    values = ", ".join(f"'{argument}'" for argument in arguments)
    op.execute(f"DROP TRIGGER IF EXISTS trg_{name}_guard ON app.{name}s")
    op.execute(
        f"CREATE TRIGGER trg_{name}_guard BEFORE {operations} ON app.{name}s "
        f"FOR EACH ROW EXECUTE FUNCTION app.guard_{name}({values})"
    )


def _swap_check(table: str, name: str, check: str) -> None:
    op.execute(f"ALTER TABLE app.{table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({check})")


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent, media = (attributes[name] for name in ("runtime_role", "agent_worker_role", "media_role"))
    _create_finals()
    _extend_projects_and_versions()
    _extend_the_library_and_the_catalogue()
    _swap_check("media_jobs", "media_jobs_kind_check", f"kind IN ({OLD_MEDIA_JOB_KINDS},'FINALIZE_VIDEO')")
    _guard_projects(with_finals=True)
    _guard_versions(with_finals=True)
    _guard_finals()
    op.execute("ALTER TABLE app.video_stills ALTER COLUMN image DROP NOT NULL")
    _guard_stills()
    _trigger("video_project", "INSERT OR UPDATE OR DELETE", runtime, agent, media)
    _trigger("video_still", "UPDATE")
    _trigger("video_final", "INSERT OR UPDATE OR DELETE")
    op.execute("ALTER TABLE app.video_finals ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY video_finals_business_unit_isolation ON app.video_finals USING ({IN_UNIT}) "
        f"WITH CHECK ({IN_UNIT})"
    )
    # A person asks; only the media worker says how it went (it has no INSERT here, the API no UPDATE).
    op.execute(
        "CREATE POLICY video_finals_api_asks ON app.video_finals AS RESTRICTIVE FOR INSERT "
        f"TO \"{runtime}\" WITH CHECK (status = 'WORKING' AND failure_code IS NULL AND finished_at IS NULL)"
    )
    for statement in (
        f'GRANT SELECT, INSERT ON app.video_finals TO "{runtime}"',
        f'GRANT SELECT ON app.video_finals TO "{media}"',
        f'GRANT UPDATE (status, failure_code, finished_at, updated_at) ON app.video_finals TO "{media}"',
        f'GRANT UPDATE (files_removed_at) ON app.video_versions TO "{media}"',
    ):
        op.execute(statement)


def _create_finals() -> None:
    op.execute(
        f"""
        CREATE TABLE app.video_finals (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            project_id uuid NOT NULL,
            version_id uuid NOT NULL,
            music_version_id uuid,
            status varchar(10) NOT NULL CHECK (status IN ('WORKING', 'DONE', 'FAILED')),
            failure_code varchar(60) CHECK (failure_code {CODE}),
            -- What the person confirmed: watched to the end; nobody else's brand, character or face; AI content.
            watched boolean NOT NULL CHECK (watched),
            nobody_elses boolean NOT NULL CHECK (nobody_elses),
            knows_ai boolean NOT NULL CHECK (knows_ai),
            no_writing boolean,
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            finished_at timestamptz,
            CONSTRAINT uq_video_finals_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_video_finals_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.video_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_video_finals_version_same_project FOREIGN KEY (version_id, project_id)
                REFERENCES app.video_versions (id, project_id) ON DELETE RESTRICT,
            CONSTRAINT fk_video_finals_music_same_unit FOREIGN KEY (music_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_video_finals_finish CHECK ((status = 'WORKING') = (finished_at IS NULL)),
            CONSTRAINT ck_video_finals_failure CHECK ((status = 'FAILED') = (failure_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_video_finals_project ON app.video_finals (project_id, created_at DESC, id DESC)"
    )
    op.execute("CREATE INDEX ix_video_finals_version ON app.video_finals (version_id)")
    op.execute(
        "CREATE UNIQUE INDEX ux_video_finals_one_working ON app.video_finals (project_id) WHERE status = 'WORKING'"
    )


def _extend_projects_and_versions() -> None:
    _swap_check(
        "video_projects",
        "video_projects_status_check",
        "status IN ('WORKING', 'REVIEW', 'FINALIZING', 'FINAL')",
    )
    op.execute("ALTER TABLE app.video_versions ADD COLUMN files_removed_at timestamptz")
    _swap_check(
        "video_versions",
        "ck_video_versions_file",
        "(status <> 'READY' OR num_nonnulls(sha256, size_bytes, duration_seconds) = 3"
        " AND num_nonnulls(storage_key, files_removed_at) = 1)"
        " AND num_nonnulls(storage_key, files_removed_at) < 2",
    )


def _extend_the_library_and_the_catalogue() -> None:
    op.execute(
        """
        ALTER TABLE app.asset_versions
            ADD COLUMN video_final_id uuid,
            ADD CONSTRAINT fk_asset_versions_video_final_same_unit FOREIGN KEY (video_final_id, business_unit_id)
                REFERENCES app.video_finals (id, business_unit_id) ON DELETE RESTRICT
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_asset_versions_video_final ON app.asset_versions (video_final_id) "
        "WHERE video_final_id IS NOT NULL"
    )
    _swap_check(
        "asset_versions",
        "asset_versions_provenance_check",
        "provenance IN ('UPLOAD', 'RENDER', 'GENERATED')",
    )
    _swap_check(
        "asset_versions",
        "ck_asset_versions_provenance",
        "num_nonnulls(upload_intent_id, render_job_id, video_final_id) = 1 AND CASE provenance "
        "WHEN 'UPLOAD' THEN upload_intent_id IS NOT NULL WHEN 'RENDER' THEN render_job_id IS NOT NULL "
        "ELSE video_final_id IS NOT NULL END",
    )
    _swap_check("stock_items", "stock_items_origin_check", "origin IN ('UPLOAD', 'RENDER', 'GENERATED')")


def downgrade() -> None:
    # RLS holds the owner of a table to nothing unless it is forced, so this counts every unit.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.asset_versions WHERE provenance = 'GENERATED')
                OR EXISTS (SELECT 1 FROM app.video_versions WHERE files_removed_at IS NOT NULL) THEN
                RAISE EXCEPTION 'videos were made final or their files removed: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    _swap_check("stock_items", "stock_items_origin_check", "origin IN ('UPLOAD', 'RENDER')")
    _swap_check(
        "asset_versions",
        "ck_asset_versions_provenance",
        "(provenance = 'UPLOAD' AND upload_intent_id IS NOT NULL AND render_job_id IS NULL) "
        "OR (provenance = 'RENDER' AND render_job_id IS NOT NULL AND upload_intent_id IS NULL)",
    )
    _swap_check("asset_versions", "asset_versions_provenance_check", "provenance IN ('UPLOAD', 'RENDER')")
    op.execute("ALTER TABLE app.asset_versions DROP COLUMN video_final_id")
    _guard_projects(with_finals=False)
    _guard_versions(with_finals=False)
    _trigger("video_project", "INSERT OR UPDATE OR DELETE")
    op.execute("DROP TRIGGER trg_video_still_guard ON app.video_stills")
    op.execute("DROP FUNCTION app.guard_video_still()")
    op.execute("DELETE FROM app.video_stills WHERE image IS NULL")  # of versions a person stopped
    op.execute("ALTER TABLE app.video_stills ALTER COLUMN image SET NOT NULL")
    op.execute("DROP TABLE app.video_finals")
    op.execute("DROP FUNCTION app.guard_video_final()")
    op.execute("UPDATE app.video_projects SET status = 'REVIEW' WHERE status IN ('FINALIZING', 'FINAL')")
    _swap_check("video_projects", "video_projects_status_check", "status IN ('WORKING', 'REVIEW')")
    op.execute(
        "ALTER TABLE app.video_versions DROP CONSTRAINT ck_video_versions_file, DROP COLUMN files_removed_at"
    )
    op.execute(
        "ALTER TABLE app.video_versions ADD CONSTRAINT ck_video_versions_file CHECK ("
        "status <> 'READY' OR num_nonnulls(storage_key, sha256, size_bytes, duration_seconds) = 4)"
    )
    op.execute("DELETE FROM app.media_jobs WHERE kind = 'FINALIZE_VIDEO'")
    _swap_check("media_jobs", "media_jobs_kind_check", f"kind IN ({OLD_MEDIA_JOB_KINDS})")
