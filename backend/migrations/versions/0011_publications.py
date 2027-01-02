"""Publications (docs/phase-7/DESIGN.md sections 5.8, 8 and 9; plan docs/phase-7/IMPLEMENTATION_PLAN_M3.md).

A person asks to publish one file with one text on one account; another person approves exactly that; whoever uploads it
by hand records where it went. No account is connected here and no token is stored.

* ``publications``: what was asked never changes. The state machine is WAITING, APPROVED, PUBLISHED, REMOVED, beside
  DECLINED and WITHDRAWN, and a trigger holds it for every role. In this phase only the Stock Video unit has any.
* ``publication_transitions``: who moved it, when and why, and the address that was recorded. Rows are only added,
  so a corrected address does not hide the first one.
* ``video_captions``: drafts of a caption the agent worker asks of the model. A queue of its own, because a finished
  version takes no more steps. The API asks, only the agent worker answers.
* ``notifications`` learns ``PUBLICATION_UPDATE``.

Revision ID: 0011_publications
Revises: 0010_video_finals
Create Date: 2026-12-31

Rollback plan: ``downgrade`` drops the three tables, so it refuses while a publication was approved: that is the record
of what the business published. Stop the agent worker first. In staging/production do not downgrade; roll forward, or
restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0011_publications"
down_revision: str | None = "0010_video_finals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
SHA256 = "~ '^[0-9a-f]{64}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"
CODE = "~ '^[A-Z][A-Z0-9_]{2,59}$'"
OLD_NOTIFICATION_KINDS = (
    "'APPROVAL_REQUESTED','APPROVAL_DECIDED','RUN_COMPLETED','RUN_FAILED','ASSET_READY','ASSET_REJECTED',"
    "'ASSET_QUARANTINED','RENDER_SUCCEEDED','RENDER_FAILED','AUTOMATION_RESULT','AUTOMATION_SUSPENDED',"
    "'INSIGHTS_DAILY','BUDGET_WARNING','VIDEO_READY','VIDEO_FAILED'"
)
PLATFORMS = "'facebook','tiktok'"
STATUSES = "'WAITING','APPROVED','DECLINED','WITHDRAWN','PUBLISHED','REMOVED'"
MOVES = (
    ("WAITING", "APPROVED"),
    ("WAITING", "DECLINED"),
    ("WAITING", "WITHDRAWN"),
    ("APPROVED", "WITHDRAWN"),
    ("APPROVED", "PUBLISHED"),
    ("PUBLISHED", "PUBLISHED"),  # its address is corrected
    ("PUBLISHED", "REMOVED"),
)
DECISION_COLUMNS = (
    "status",
    "approved_by",
    "approved_at",
    "step_up_at",
    "published_at",
    "post_url",
    "updated_at",
    "version",
)
CAPTION_COLUMNS = (
    "status",
    "caption",
    "hashtags",
    "error_code",
    "attempts",
    "run_after",
    "locked_by",
    "locked_until",
    "lease_token",
    "finished_at",
    "updated_at",
)
TABLES = ("video_captions", "publication_transitions", "publications")


def _refuse(message: str, *arguments: str, code: str = "insufficient_privilege") -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = '{code}';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = ", ".join(f"'{column}'" for column in columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


def _guard(name: str, table: str, operations: str, body: str) -> None:
    op.execute(
        f"""
        CREATE FUNCTION app.{name}() RETURNS trigger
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
    op.execute(
        f"CREATE TRIGGER trg_{table}_guard BEFORE {operations} ON app.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION app.{name}()"
    )


def _set_notification_kinds(kinds: str) -> None:
    op.execute(
        "ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check, "
        f"ADD CONSTRAINT notifications_kind_check CHECK (kind IN ({kinds}))"
    )


def _create_publications() -> None:
    op.execute(
        f"""
        CREATE TABLE app.publications (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            asset_id uuid NOT NULL,
            asset_version_id uuid NOT NULL,
            file_sha256 char(64) NOT NULL CHECK (file_sha256 {SHA256}),
            platform_key varchar(20) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            account_name varchar(100) NOT NULL CHECK (length(btrim(account_name)) > 0),
            caption varchar(2200) NOT NULL,
            hashtags text[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(hashtags) <= 10 AND length(array_to_string(hashtags, '')) <= 1000),
            visibility varchar(10) NOT NULL CHECK (visibility IN ('PUBLIC', 'PRIVATE')),
            ai_label boolean NOT NULL,
            payload_hash char(64) NOT NULL CHECK (payload_hash {SHA256}),
            status varchar(10) NOT NULL CHECK (status IN ({STATUSES})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_at timestamptz,
            step_up_at timestamptz,
            published_at timestamptz,
            -- The host is checked by the application; nothing here ever opens it.
            post_url varchar(500) CHECK (post_url ~ '^https://[!-~]+$'),
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_publications_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_publications_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT fk_publications_asset_same_unit FOREIGN KEY (asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_publications_version_same_unit FOREIGN KEY (asset_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_publications_approval CHECK (
                num_nonnulls(approved_by, approved_at, step_up_at) IN (0, 3)
                AND (status NOT IN ('APPROVED', 'PUBLISHED', 'REMOVED') OR approved_at IS NOT NULL)
                AND (status NOT IN ('WAITING', 'DECLINED') OR approved_at IS NULL)
            ),
            CONSTRAINT ck_publications_published CHECK (
                (status IN ('PUBLISHED', 'REMOVED')) = (published_at IS NOT NULL)
                AND (published_at IS NULL) = (post_url IS NULL)
            )
        )
        """
    )
    # One open request per file, platform and account; the same video may be published there again later.
    op.execute(
        "CREATE UNIQUE INDEX ux_publications_one_open "
        "ON app.publications (asset_version_id, platform_key, lower(ltrim(account_name, '@'))) "
        "WHERE status IN ('WAITING', 'APPROVED')"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_publications_post_url ON app.publications (business_unit_id, post_url) "
        "WHERE status = 'PUBLISHED'"
    )
    op.execute(
        "CREATE INDEX ix_publications_unit_updated ON app.publications "
        "(business_unit_id, updated_at DESC, id DESC)"
    )
    op.execute("CREATE INDEX ix_publications_asset ON app.publications (asset_id, updated_at DESC)")
    op.execute(
        f"""
        CREATE TABLE app.publication_transitions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            publication_id uuid NOT NULL,
            from_status varchar(10) CHECK (from_status IN ({STATUSES})),
            to_status varchar(10) NOT NULL CHECK (to_status IN ({STATUSES})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            note varchar(500),
            post_url varchar(500),
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_publication_transitions_address CHECK ((to_status = 'PUBLISHED') = (post_url IS NOT NULL)),
            CONSTRAINT fk_publication_transitions_same_unit FOREIGN KEY (publication_id, business_unit_id)
                REFERENCES app.publications (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_publication_transitions_publication "
        "ON app.publication_transitions (publication_id, created_at)"
    )


def _create_captions() -> None:
    op.execute(
        f"""
        CREATE TABLE app.video_captions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_id uuid NOT NULL,
            platform_key varchar(20) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            status varchar(10) NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED')),
            caption varchar(2200),
            hashtags text[] CHECK (cardinality(hashtags) <= 10),
            error_code varchar(60) CHECK (error_code {CODE}),
            attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 10),
            run_after timestamptz NOT NULL,
            locked_by varchar(100),
            locked_until timestamptz,
            lease_token uuid,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            finished_at timestamptz,
            CONSTRAINT fk_video_captions_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_video_captions_finish CHECK ((status IN ('DONE', 'FAILED')) = (finished_at IS NOT NULL)),
            CONSTRAINT ck_video_captions_text CHECK (
                (status = 'DONE') = (caption IS NOT NULL) AND (caption IS NULL) = (hashtags IS NULL)
            ),
            CONSTRAINT ck_video_captions_failure CHECK ((status = 'FAILED') = (error_code IS NOT NULL)),
            CONSTRAINT ck_video_captions_lease CHECK (
                num_nonnulls(locked_by, locked_until, lease_token) = CASE status WHEN 'RUNNING' THEN 3 ELSE 0 END
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_video_captions_version ON app.video_captions (version_id, created_at DESC)")
    op.execute(
        "CREATE INDEX ix_video_captions_ready ON app.video_captions (run_after) "
        "WHERE status IN ('PENDING', 'RUNNING')"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_video_captions_one_running ON app.video_captions (version_id) "
        "WHERE status IN ('PENDING', 'RUNNING')"
    )


def _create_guards() -> None:
    """What holds for every role; an INSERT by a superuser (a restore, a test's setup) is left alone."""
    moves = ", ".join(f"('{old}', '{new}')" for old, new in MOVES)
    _guard(
        "guard_publication",
        "publications",
        "INSERT OR UPDATE OR DELETE",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("publications are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id AND code = 'STOCK_VIDEO'
                ) THEN
                    {_refuse("publications belong to the stock unit", code="check_violation")}
                END IF;
                IF NOT superuser AND NEW.status <> 'WAITING' THEN
                    {_refuse("a publication starts WAITING")}
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM app.asset_versions v JOIN app.assets a ON a.id = v.asset_id
                    WHERE v.id = NEW.asset_version_id AND a.id = NEW.asset_id AND a.kind IN ('VIDEO', 'RENDER_OUTPUT')
                        AND v.scan_status = 'CLEAN' AND v.sha256 = NEW.file_sha256
                ) THEN
                    {_refuse("only a clean video of the library is published", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside(*DECISION_COLUMNS)} THEN
                {_refuse("a publication keeps what was asked")}
            END IF;
            IF (OLD.status, NEW.status) NOT IN ({moves}) THEN
                {_refuse("a publication does not move from % to %", "OLD.status", "NEW.status")}
            END IF;
            IF OLD.approved_at IS NOT NULL
                AND (NEW.approved_by, NEW.approved_at, NEW.step_up_at)
                    IS DISTINCT FROM (OLD.approved_by, OLD.approved_at, OLD.step_up_at)
                OR OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at
                OR NEW.status = 'REMOVED' AND NEW.post_url IS DISTINCT FROM OLD.post_url THEN
                {_refuse("what was approved and recorded stays")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_publication_transition",
        "publication_transitions",
        "UPDATE OR DELETE",
        _refuse("the history of a publication is only added to"),
    )
    _guard(
        "guard_video_caption",
        "video_captions",
        "INSERT OR UPDATE OR DELETE",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("caption drafts are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.status <> 'PENDING' THEN
                    {_refuse("a caption draft starts PENDING")}
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM app.video_versions WHERE id = NEW.version_id AND status = 'READY'
                ) THEN
                    {_refuse("a caption is written for a finished video", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside(*CAPTION_COLUMNS)} THEN
                {_refuse("a caption draft keeps what was asked")}
            END IF;
            IF OLD.status IN ('DONE', 'FAILED') THEN
                {_refuse("caption draft % is finished", "OLD.id")}
            END IF;
            RETURN NEW;
        """,
    )


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent = (f'"{attributes[name]}"' for name in ("runtime_role", "agent_worker_role"))
    _create_publications()
    _create_captions()
    _create_guards()
    _set_notification_kinds(f"{OLD_NOTIFICATION_KINDS},'PUBLICATION_UPDATE'")
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} USING ({IN_UNIT}) "
            f"WITH CHECK ({IN_UNIT})"
        )
    for statement in (
        f"GRANT SELECT, INSERT ON app.publications, app.publication_transitions, app.video_captions TO {runtime}",
        f"GRANT UPDATE ({', '.join(DECISION_COLUMNS)}) ON app.publications TO {runtime}",
        f"GRANT SELECT ON app.video_captions TO {agent}",
        f"GRANT UPDATE ({', '.join(CAPTION_COLUMNS)}) ON app.video_captions TO {agent}",
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.publications WHERE approved_at IS NOT NULL) THEN
                RAISE EXCEPTION 'publications were approved: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    op.execute("DROP TABLE app.video_captions, app.publication_transitions, app.publications")
    for name in ("guard_video_caption", "guard_publication_transition", "guard_publication"):
        op.execute(f"DROP FUNCTION app.{name}()")
    op.execute("DELETE FROM app.notifications WHERE kind = 'PUBLICATION_UPDATE'")
    _set_notification_kinds(OLD_NOTIFICATION_KINDS)
