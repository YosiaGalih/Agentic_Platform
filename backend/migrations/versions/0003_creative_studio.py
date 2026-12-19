"""Phase 2 creative studio and asset library: upload intents, assets and versions, creative projects, briefs,
storyboards, media and render jobs, review, delivery links (+RLS), and the media worker and agent worker
database roles' least-privilege grants.

Revision ID: 0003_creative_studio
Revises: 0002_agents
Create Date: 2026-12-12

Rollback plan: ``downgrade`` drops every Phase 2 table and function and revokes every privilege of the media
worker and agent worker roles (the roles themselves stay: ``infra/postgres/roles.sh`` creates them and the
migrator has no CREATEROLE). Objects in object storage are not touched (docs/runbooks/MEDIA_OPERATIONS.md).
Local/test only: in staging/production do not downgrade; stop the media worker and roll forward, or restore
from backup.
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0003_creative_studio"
down_revision: str | None = "0002_agents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
PROFILES = "'landscape_1080p','vertical_1080p','square_1080'"
PROJECT_STATUSES = (
    "'DRAFT','BRIEF_APPROVED','PLANNED','GENERATING','EDITING','QA','REVIEW','APPROVED','DELIVERED'"
)
# Where the agent worker may draft (docs/phase-2/DESIGN.md section 11): not while generating, not once final;
# a storyboard only once a brief is approved.
DRAFTABLE_STATUSES = "'DRAFT','BRIEF_APPROVED','PLANNED','EDITING','QA','REVIEW'"
PLANNABLE_STATUSES = "'BRIEF_APPROVED','PLANNED','EDITING','QA','REVIEW'"
UPLOAD_SOURCES = "'OWN','CLIENT_PROVIDED','LICENSED','AI_GENERATED'"
ASSET_SOURCES = UPLOAD_SOURCES + ",'RENDERED'"
UPLOAD_KINDS = "'VIDEO','IMAGE','AUDIO'"
SCAN_STATUSES = "'PENDING','SCANNING','CLEAN','QUARANTINED','REJECTED'"
RENDER_STATUSES = "'QUEUED','RENDERING','QA','SUCCEEDED','QA_FAILED','FAILED'"
ACTIVE_RENDER_STATUSES = "'QUEUED','RENDERING','QA'"
CODE = "~ '^[A-Z][A-Z0-9_]{0,59}$'"
SHA256 = "~ '^[0-9a-f]{64}$'"
# Storage keys are built by the server from UUIDs (docs/phase-2/DESIGN.md section 6.1), never from input:
# "/"-separated segments of [a-z0-9-] and at most one final extension (so never "..", "//" or a leading "/").
KEY = r"~ '^[a-z0-9-]+(/[a-z0-9-]+)*(\.[a-z0-9]{2,5})?$'"
UNIT_TABLES = (
    "creative_projects",
    "assets",
    "upload_intents",
    "asset_versions",
    "project_assets",
    "creative_briefs",
    "storyboards",
    "render_jobs",
    "version_inputs",
    "review_comments",
    "review_decisions",
    "project_reopenings",
    "delivery_links",
    "delivery_downloads",
)
# What the media worker alone finds out about a version: the API inserts versions with all of it empty.
WORKER_VERSION_COLUMNS = (
    "reason_code",
    "probe",
    "duration_seconds",
    "display_width",
    "display_height",
    "has_audio",
    "hdr",
    "storage_key",
    "thumbnail_key",
    "preview_key",
    "quarantine_key",
    "scanner_engine",
    "scanner_signatures",
    "scanner_signature_date",
    "ffmpeg_version",
    "processed_at",
)
OLD_NOTIFICATION_KINDS = "'APPROVAL_REQUESTED', 'APPROVAL_DECIDED', 'RUN_COMPLETED', 'RUN_FAILED'"
NOTIFICATION_KINDS = (
    OLD_NOTIFICATION_KINDS
    + ", 'ASSET_READY', 'ASSET_REJECTED', 'ASSET_QUARANTINED', 'RENDER_SUCCEEDED', 'RENDER_FAILED'"
)


def upgrade() -> None:
    attributes = context.config.attributes  # validated, distinct identifiers (see env.py)
    runtime, media, agent = (
        attributes["runtime_role"],
        attributes["media_role"],
        attributes["agent_worker_role"],
    )

    op.execute(
        f"""
        CREATE TABLE app.creative_projects (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            title varchar(200) NOT NULL CHECK (length(btrim(title)) > 0),
            description text CHECK (description IS NULL OR length(description) <= 4000),
            status varchar(20) NOT NULL CHECK (status IN ({PROJECT_STATUSES})),
            task_id uuid,
            revision_round smallint NOT NULL DEFAULT 0 CHECK (revision_round BETWEEN 0 AND 1000),
            output_asset_id uuid,
            approved_brief_id uuid,
            approved_version_id uuid,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_creative_projects_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_creative_projects_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_creative_projects_approved CHECK (
                status NOT IN ('APPROVED', 'DELIVERED') OR approved_version_id IS NOT NULL
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_creative_projects_task ON app.creative_projects (task_id) WHERE task_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_creative_projects_unit_updated "
        "ON app.creative_projects (business_unit_id, updated_at DESC, id DESC)"
    )

    op.execute(
        f"""
        CREATE TABLE app.assets (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(20) NOT NULL CHECK (kind IN ({UPLOAD_KINDS}, 'RENDER_OUTPUT')),
            title varchar(200) NOT NULL CHECK (length(btrim(title)) > 0),
            description text CHECK (description IS NULL OR length(description) <= 2000),
            tags text[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(tags) <= 10 AND length(array_to_string(tags, '')) <= 400),
            status varchar(20) NOT NULL CHECK (status IN ('PROCESSING', 'READY', 'QUARANTINED', 'REJECTED')),
            current_version_id uuid,
            source varchar(20) NOT NULL CHECK (source IN ({ASSET_SOURCES})),
            license_note varchar(1000),
            rights_status varchar(20) NOT NULL DEFAULT 'UNCONFIRMED'
                CHECK (rights_status IN ('UNCONFIRMED', 'CONFIRMED', 'REVOKED')),
            rights_decided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            rights_decided_at timestamptz,
            rights_note varchar(500),
            bound_project_id uuid,
            original_filename varchar(255),
            created_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            archived_at timestamptz,
            archived_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            archive_reason varchar(300),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_assets_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_assets_bound_project_same_unit FOREIGN KEY (bound_project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            -- Client material belongs to the project it was uploaded for (docs/phase-2/DESIGN.md s5.5).
            CONSTRAINT ck_assets_client_provided_bound CHECK (
                (source = 'CLIENT_PROVIDED') = (bound_project_id IS NOT NULL)
            ),
            CONSTRAINT ck_assets_render_output CHECK ((kind = 'RENDER_OUTPUT') = (source = 'RENDERED')),
            CONSTRAINT ck_assets_uploaded_by CHECK (kind = 'RENDER_OUTPUT' OR created_by IS NOT NULL),
            CONSTRAINT ck_assets_rights_decision CHECK (
                rights_status = 'UNCONFIRMED' OR (rights_decided_by IS NOT NULL AND rights_decided_at IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_assets_unit_updated ON app.assets (business_unit_id, updated_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_assets_bound_project ON app.assets (bound_project_id) WHERE bound_project_id IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE app.creative_projects ADD CONSTRAINT fk_creative_projects_output_same_unit "
        "FOREIGN KEY (output_asset_id, business_unit_id) REFERENCES app.assets (id, business_unit_id) "
        "ON DELETE RESTRICT"
    )

    op.execute(
        f"""
        CREATE TABLE app.upload_intents (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(20) NOT NULL CHECK (kind IN ({UPLOAD_KINDS})),
            status varchar(20) NOT NULL CHECK (status IN ('PENDING', 'COMPLETED', 'EXPIRED')),
            filename varchar(255) NOT NULL CHECK (length(filename) > 0),
            extension varchar(5) NOT NULL CHECK (extension ~ '^[a-z0-9]{{2,5}}$'),
            mime_type varchar(100) NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            sha256 char(64) NOT NULL CHECK (sha256 {SHA256}),
            title varchar(200) NOT NULL CHECK (length(btrim(title)) > 0),
            source varchar(20) NOT NULL CHECK (source IN ({UPLOAD_SOURCES})),
            license_note varchar(1000),
            project_id uuid,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{{8,100}}$'),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            asset_id uuid,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            completed_at timestamptz,
            -- Set by the media worker once the object in kbt-incoming is gone (ingest or retention purge).
            incoming_purged_at timestamptz,
            CONSTRAINT uq_upload_intents_idempotency UNIQUE (created_by, idempotency_key),
            CONSTRAINT uq_upload_intents_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_upload_intents_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_upload_intents_asset_same_unit FOREIGN KEY (asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_upload_intents_client_project CHECK (source <> 'CLIENT_PROVIDED' OR project_id IS NOT NULL),
            CONSTRAINT ck_upload_intents_completed CHECK (
                (status = 'COMPLETED') = (asset_id IS NOT NULL AND completed_at IS NOT NULL)
            ),
            CONSTRAINT ck_upload_intents_expiry CHECK (expires_at > created_at),
            CONSTRAINT ck_upload_intents_incoming_purged CHECK (
                incoming_purged_at IS NULL OR incoming_purged_at >= created_at
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_upload_intents_pending_expiry ON app.upload_intents (expires_at) WHERE status = 'PENDING'"
    )
    op.execute(
        "CREATE INDEX ix_upload_intents_incoming_unpurged ON app.upload_intents (created_at) "
        "WHERE incoming_purged_at IS NULL"
    )

    op.execute(
        f"""
        CREATE TABLE app.asset_versions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            provenance varchar(20) NOT NULL CHECK (provenance IN ('UPLOAD', 'RENDER')),
            upload_intent_id uuid,
            render_job_id uuid,
            sha256 char(64) NOT NULL CHECK (sha256 {SHA256}),
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            mime_type varchar(100) NOT NULL,
            extension varchar(5) NOT NULL CHECK (extension ~ '^[a-z0-9]{{2,5}}$'),
            scan_status varchar(20) NOT NULL CHECK (scan_status IN ({SCAN_STATUSES})),
            reason_code varchar(60) CHECK (reason_code IS NULL OR reason_code {CODE}),
            probe jsonb CHECK (probe IS NULL OR (jsonb_typeof(probe) = 'object' AND octet_length(probe::text) <= 32768)),
            duration_seconds numeric(9, 3) CHECK (duration_seconds IS NULL OR duration_seconds >= 0),
            display_width integer CHECK (display_width IS NULL OR display_width BETWEEN 1 AND 16384),
            display_height integer CHECK (display_height IS NULL OR display_height BETWEEN 1 AND 16384),
            has_audio boolean,
            hdr boolean,
            storage_key varchar(300) CHECK (storage_key IS NULL OR storage_key {KEY}),
            thumbnail_key varchar(300) CHECK (thumbnail_key IS NULL OR thumbnail_key {KEY}),
            preview_key varchar(300) CHECK (preview_key IS NULL OR preview_key {KEY}),
            quarantine_key varchar(300) CHECK (quarantine_key IS NULL OR quarantine_key {KEY}),
            scanner_engine varchar(60),
            scanner_signatures varchar(60),
            scanner_signature_date timestamptz,
            ffmpeg_version varchar(60),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            processed_at timestamptz,
            CONSTRAINT uq_asset_versions_number UNIQUE (asset_id, version_number),
            CONSTRAINT uq_asset_versions_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_asset_versions_asset_same_unit FOREIGN KEY (asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_asset_versions_intent_same_unit FOREIGN KEY (upload_intent_id, business_unit_id)
                REFERENCES app.upload_intents (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_asset_versions_provenance CHECK (
                (provenance = 'UPLOAD' AND upload_intent_id IS NOT NULL AND render_job_id IS NULL)
                OR (provenance = 'RENDER' AND render_job_id IS NOT NULL AND upload_intent_id IS NULL)
            ),
            CONSTRAINT ck_asset_versions_clean CHECK (
                scan_status <> 'CLEAN' OR (storage_key IS NOT NULL AND probe IS NOT NULL AND processed_at IS NOT NULL)
            ),
            CONSTRAINT ck_asset_versions_failed CHECK (
                scan_status NOT IN ('QUARANTINED', 'REJECTED') OR reason_code IS NOT NULL
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_asset_versions_upload_intent ON app.asset_versions (upload_intent_id) "
        "WHERE upload_intent_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_asset_versions_quarantined ON app.asset_versions (processed_at) "
        "WHERE scan_status = 'QUARANTINED' AND quarantine_key IS NOT NULL"
    )
    # The media worker's sweep for versions no job will finish (IngestProcessor.stranded), every minute.
    op.execute(
        "CREATE INDEX ix_asset_versions_scanning ON app.asset_versions (created_at) "
        "WHERE scan_status = 'SCANNING'"
    )
    op.execute(
        "ALTER TABLE app.assets ADD CONSTRAINT fk_assets_current_version_same_unit "
        "FOREIGN KEY (current_version_id, business_unit_id) "
        "REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT"
    )
    op.execute(
        "ALTER TABLE app.creative_projects ADD CONSTRAINT fk_creative_projects_approved_version_same_unit "
        "FOREIGN KEY (approved_version_id, business_unit_id) "
        "REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT"
    )

    op.execute(
        """
        CREATE TABLE app.project_assets (
            project_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            business_unit_id uuid NOT NULL,
            added_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            added_at timestamptz NOT NULL,
            PRIMARY KEY (project_id, asset_id),
            CONSTRAINT fk_project_assets_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE CASCADE,
            CONSTRAINT fk_project_assets_asset_same_unit FOREIGN KEY (asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_project_assets_asset ON app.project_assets (asset_id)")

    # Briefs and storyboards are immutable versions: only a brief's approval columns may change.
    op.execute(
        f"""
        CREATE TABLE app.creative_briefs (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            objective text NOT NULL CHECK (length(btrim(objective)) BETWEEN 1 AND 1000),
            audience text NOT NULL CHECK (length(btrim(audience)) BETWEEN 1 AND 200),
            -- 1 to 5 messages of at most 200 characters each (the API checks each one).
            key_messages text[] NOT NULL CHECK (
                cardinality(key_messages) BETWEEN 1 AND 5 AND length(array_to_string(key_messages, '')) <= 1000
            ),
            target_duration_seconds smallint NOT NULL CHECK (target_duration_seconds BETWEEN 5 AND 180),
            profile varchar(30) NOT NULL CHECK (profile IN ({PROFILES})),
            style_notes text CHECK (style_notes IS NULL OR length(style_notes) <= 1000),
            status varchar(20) NOT NULL CHECK (status IN ('DRAFT', 'APPROVED')),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_by_run_id uuid,
            created_at timestamptz NOT NULL,
            approved_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_at timestamptz,
            CONSTRAINT uq_creative_briefs_number UNIQUE (project_id, version_number),
            CONSTRAINT uq_creative_briefs_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_creative_briefs_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_creative_briefs_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_creative_briefs_approval CHECK (
                (status = 'APPROVED') = (approved_by IS NOT NULL AND approved_at IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "ALTER TABLE app.creative_projects ADD CONSTRAINT fk_creative_projects_approved_brief_same_unit "
        "FOREIGN KEY (approved_brief_id, business_unit_id) "
        "REFERENCES app.creative_briefs (id, business_unit_id) ON DELETE RESTRICT"
    )
    op.execute(
        f"""
        CREATE TABLE app.storyboards (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object' AND octet_length(spec::text) <= 65536),
            spec_hash char(64) NOT NULL CHECK (spec_hash {SHA256}),
            profile varchar(30) NOT NULL CHECK (profile IN ({PROFILES})),
            total_duration_seconds numeric(6, 2) NOT NULL CHECK (total_duration_seconds > 0 AND total_duration_seconds <= 180),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_by_run_id uuid,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_storyboards_number UNIQUE (project_id, version_number),
            CONSTRAINT uq_storyboards_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_storyboards_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_storyboards_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        f"""
        CREATE TABLE app.render_jobs (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            storyboard_id uuid NOT NULL,
            profile varchar(30) NOT NULL CHECK (profile IN ({PROFILES})),
            status varchar(20) NOT NULL CHECK (status IN ({RENDER_STATUSES})),
            output_version_id uuid,
            qa_report jsonb CHECK (
                qa_report IS NULL OR (jsonb_typeof(qa_report) = 'object' AND octet_length(qa_report::text) <= 32768)
            ),
            tool_versions jsonb CHECK (
                tool_versions IS NULL OR (jsonb_typeof(tool_versions) = 'object' AND octet_length(tool_versions::text) <= 2048)
            ),
            failure_code varchar(60) CHECK (failure_code IS NULL OR failure_code {CODE}),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{{8,100}}$'),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            started_at timestamptz,
            finished_at timestamptz,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_render_jobs_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT uq_render_jobs_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_render_jobs_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_render_jobs_storyboard_same_unit FOREIGN KEY (storyboard_id, business_unit_id)
                REFERENCES app.storyboards (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_render_jobs_output_same_unit FOREIGN KEY (output_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_render_jobs_output CHECK ((status = 'SUCCEEDED') = (output_version_id IS NOT NULL)),
            CONSTRAINT ck_render_jobs_failure CHECK (status NOT IN ('QA_FAILED', 'FAILED') OR failure_code IS NOT NULL)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX ux_render_jobs_one_active_per_project ON app.render_jobs (project_id) "
        f"WHERE status IN ({ACTIVE_RENDER_STATUSES})"
    )
    op.execute("CREATE INDEX ix_render_jobs_project ON app.render_jobs (project_id, created_at DESC)")
    op.execute(
        "ALTER TABLE app.asset_versions ADD CONSTRAINT fk_asset_versions_render_same_unit "
        "FOREIGN KEY (render_job_id, business_unit_id) "
        "REFERENCES app.render_jobs (id, business_unit_id) ON DELETE RESTRICT"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_asset_versions_render_job ON app.asset_versions (render_job_id) "
        "WHERE render_job_id IS NOT NULL"
    )

    # The inputs of a rendered version, with the source and licence note copied at render time (history);
    # rights are always read from the asset itself (docs/phase-2/DESIGN.md s5.5).
    op.execute(
        f"""
        CREATE TABLE app.version_inputs (
            output_version_id uuid NOT NULL,
            input_version_id uuid NOT NULL,
            business_unit_id uuid NOT NULL,
            input_asset_id uuid NOT NULL,
            input_kind varchar(20) NOT NULL CHECK (input_kind IN ({UPLOAD_KINDS})),
            source_at_render varchar(20) NOT NULL CHECK (source_at_render IN ({UPLOAD_SOURCES})),
            license_note_at_render varchar(1000),
            PRIMARY KEY (output_version_id, input_version_id),
            CONSTRAINT fk_version_inputs_output_same_unit FOREIGN KEY (output_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_version_inputs_input_same_unit FOREIGN KEY (input_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_version_inputs_asset_same_unit FOREIGN KEY (input_asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_version_inputs_input_asset ON app.version_inputs (input_asset_id)")

    op.execute(
        """
        CREATE TABLE app.review_comments (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version_id uuid NOT NULL,
            at_seconds numeric(7, 2) CHECK (at_seconds IS NULL OR at_seconds BETWEEN 0 AND 600),
            body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 2000),
            author_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_review_comments_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_review_comments_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_review_comments_version ON app.review_comments (version_id, created_at)")
    # One decision per version: two concurrent decisions cannot both win (docs/phase-2/IMPLEMENTATION_PLAN.md).
    op.execute(
        """
        CREATE TABLE app.review_decisions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version_id uuid NOT NULL,
            decision varchar(20) NOT NULL CHECK (decision IN ('APPROVE', 'REQUEST_CHANGES')),
            reason varchar(1000),
            revision_round smallint NOT NULL CHECK (revision_round BETWEEN 0 AND 1000),
            decided_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            decision_session_id uuid,
            decision_mfa_at timestamptz,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_review_decisions_version UNIQUE (version_id),
            CONSTRAINT fk_review_decisions_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_review_decisions_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_review_decisions_step_up CHECK (decision <> 'APPROVE' OR decision_mfa_at IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_review_decisions_project ON app.review_decisions (project_id, created_at DESC)"
    )
    # Every reopening of an approved or delivered project, with its reason: audit metadata never holds what
    # people write, and the reason of an earlier reopening is still history after the next one.
    op.execute(
        """
        CREATE TABLE app.project_reopenings (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            from_status varchar(20) NOT NULL CHECK (from_status IN ('APPROVED', 'DELIVERED')),
            approved_version_id uuid NOT NULL,
            revision_round smallint NOT NULL CHECK (revision_round BETWEEN 1 AND 1000),
            reason varchar(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
            reopened_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_project_reopenings_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_project_reopenings_version_same_unit FOREIGN KEY (approved_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_project_reopenings_project ON app.project_reopenings (project_id, created_at DESC)"
    )

    # Delivery links: only the SHA-256 of the secret is stored (docs/phase-2/DESIGN.md s5.4).
    op.execute(
        """
        CREATE TABLE app.delivery_links (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version_id uuid NOT NULL,
            secret_hash bytea NOT NULL CHECK (octet_length(secret_hash) = 32),
            label varchar(120),
            expires_at timestamptz NOT NULL,
            max_downloads smallint NOT NULL CHECK (max_downloads BETWEEN 1 AND 20),
            download_count smallint NOT NULL DEFAULT 0 CHECK (download_count BETWEEN 0 AND max_downloads),
            failed_attempts smallint NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
            locked_at timestamptz,
            revoked_at timestamptz,
            revoked_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            revoke_reason varchar(20) CHECK (revoke_reason IN ('MANUAL', 'SUPERSEDED')),
            last_redeemed_at timestamptz,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_delivery_links_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_delivery_links_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_delivery_links_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_delivery_links_revocation CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
            CONSTRAINT ck_delivery_links_expiry CHECK (
                expires_at > created_at AND expires_at <= created_at + interval '720 hours'
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_delivery_links_project ON app.delivery_links (project_id, created_at DESC)")
    # Truncated client network only (/24 IPv4, /48 IPv6): no other personal data (docs/phase-2/DESIGN.md s9).
    op.execute(
        """
        CREATE TABLE app.delivery_downloads (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL,
            link_id uuid NOT NULL,
            downloaded_at timestamptz NOT NULL,
            client_network cidr CHECK (
                client_network IS NULL
                OR (family(client_network) = 4 AND masklen(client_network) = 24)
                OR (family(client_network) = 6 AND masklen(client_network) = 48)
            ),
            CONSTRAINT fk_delivery_downloads_link_same_unit FOREIGN KEY (link_id, business_unit_id)
                REFERENCES app.delivery_links (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_delivery_downloads_link ON app.delivery_downloads (link_id, downloaded_at DESC)"
    )
    op.execute("CREATE INDEX ix_delivery_downloads_time ON app.delivery_downloads (downloaded_at)")

    # Media worker routing table: no business content, no RLS (same documented exemption as agent_jobs).
    op.execute(
        f"""
        CREATE TABLE app.media_jobs (
            id uuid PRIMARY KEY,
            kind varchar(20) NOT NULL CHECK (kind IN ('INGEST', 'RENDER', 'PURGE')),
            business_unit_id uuid REFERENCES app.business_units (id) ON DELETE RESTRICT,
            target_id uuid,
            status varchar(20) NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'DEAD')),
            run_after timestamptz NOT NULL,
            attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            max_attempts smallint NOT NULL CHECK (max_attempts BETWEEN 1 AND 10),
            locked_by varchar(100),
            locked_until timestamptz,
            lease_token uuid,
            last_error_code varchar(60) CHECK (last_error_code IS NULL OR last_error_code {CODE}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            -- A purge spans every unit and has no target; every other job names both (the worker needs the
            -- unit for its row-level security context).
            CONSTRAINT ck_media_jobs_target CHECK (
                CASE WHEN kind = 'PURGE' THEN target_id IS NULL AND business_unit_id IS NULL
                     ELSE target_id IS NOT NULL AND business_unit_id IS NOT NULL END
            ),
            CONSTRAINT ck_media_jobs_lease CHECK (
                status <> 'RUNNING' OR (locked_by IS NOT NULL AND locked_until IS NOT NULL AND lease_token IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_media_jobs_one_active_per_target ON app.media_jobs (kind, target_id) "
        "WHERE status IN ('QUEUED', 'RUNNING') AND target_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_media_jobs_one_active_purge ON app.media_jobs (kind) "
        "WHERE kind = 'PURGE' AND status IN ('QUEUED', 'RUNNING')"
    )
    op.execute("CREATE INDEX ix_media_jobs_ready ON app.media_jobs (run_after) WHERE status = 'QUEUED'")
    op.execute("CREATE INDEX ix_media_jobs_lease ON app.media_jobs (locked_until) WHERE status = 'RUNNING'")

    # The anonymous redeem request learns which unit a link belongs to, so that every later statement in its
    # transaction runs under that unit's row-level security. SECURITY DEFINER: owned by the schema owner.
    op.execute(
        """
        CREATE FUNCTION app.delivery_link_unit(p_link_id uuid) RETURNS uuid
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT business_unit_id FROM app.delivery_links WHERE id = p_link_id
        $$
        """
    )

    # New notification kinds for uploads and renders.
    op.execute("ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check")
    op.execute(
        f"ALTER TABLE app.notifications ADD CONSTRAINT notifications_kind_check "
        f"CHECK (kind IN ({NOTIFICATION_KINDS}))"
    )

    # --- row-level security on every business-unit table (media_jobs is the documented exemption)
    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )

    # The API starts uploads; only the media worker decides what a version is and what an asset shows.
    # Grants cannot say which values an INSERT writes, so these restrictive policies (ANDed with the unit
    # policy) hold the API role to the rows an upload starts with: a PROCESSING upload asset with no current
    # version and undecided rights, and a SCANNING upload version with nothing the worker finds filled in.
    # The worker roles are not affected; the API role has no UPDATE on any of these columns.
    op.execute(
        f'CREATE POLICY assets_api_inserts_new_uploads ON app.assets AS RESTRICTIVE FOR INSERT TO "{runtime}" '
        "WITH CHECK (kind <> 'RENDER_OUTPUT' AND status = 'PROCESSING' AND current_version_id IS NULL "
        "AND rights_status = 'UNCONFIRMED' AND rights_decided_by IS NULL AND rights_decided_at IS NULL)"
    )
    unset = " AND ".join(f"{column} IS NULL" for column in WORKER_VERSION_COLUMNS)
    op.execute(
        "CREATE POLICY asset_versions_api_inserts_new_uploads ON app.asset_versions AS RESTRICTIVE FOR INSERT "
        f"TO \"{runtime}\" WITH CHECK (provenance = 'UPLOAD' AND scan_status = 'SCANNING' AND {unset})"
    )
    # The API requests renders; only the media worker says how one went. Same reason: the API role inserts
    # a QUEUED render with nothing the worker finds out, and has no UPDATE on render_jobs at all.
    op.execute(
        f'CREATE POLICY render_jobs_api_inserts_queued ON app.render_jobs AS RESTRICTIVE FOR INSERT TO "{runtime}" '
        "WITH CHECK (status = 'QUEUED' AND output_version_id IS NULL AND qa_report IS NULL "
        "AND tool_versions IS NULL AND failure_code IS NULL AND started_at IS NULL AND finished_at IS NULL)"
    )

    # The agent worker's drafting tools lock the project row and move it from BRIEF_APPROVED to PLANNED, nothing
    # else (section 11). This restrictive policy keeps its role off the rows of projects it may not draft in: it
    # can neither lock nor change a generating or finalized project (row locks apply UPDATE policies). Which
    # status changes it makes is app.guard_project_update's to hold (below).
    op.execute(
        "CREATE POLICY creative_projects_agent_drafts_only ON app.creative_projects AS RESTRICTIVE FOR UPDATE "
        f'TO "{agent}" USING (status IN ({DRAFTABLE_STATUSES})) WITH CHECK (status IN ({DRAFTABLE_STATUSES}))'
    )

    # A brief is approved by an update, through the API's approval (permission checked, audited): no role
    # inserts one approved, or naming an approver. What an agent run drafts records the run, and nothing else
    # claims one, so a person's version and an agent's are never confused. The agent worker drafts only into a
    # project open to that draft: a brief while it is DRAFTABLE, a storyboard while it is PLANNABLE.
    unapproved = "status = 'DRAFT' AND approved_by IS NULL AND approved_at IS NULL"
    op.execute(
        "CREATE POLICY creative_briefs_api_inserts_drafts ON app.creative_briefs AS RESTRICTIVE FOR INSERT "
        f'TO "{runtime}" WITH CHECK ({unapproved} AND created_by_run_id IS NULL)'
    )
    op.execute(
        "CREATE POLICY storyboards_api_inserts_drafts ON app.storyboards AS RESTRICTIVE FOR INSERT "
        f'TO "{runtime}" WITH CHECK (created_by_run_id IS NULL)'
    )
    op.execute(
        "CREATE POLICY creative_briefs_agent_inserts_run_drafts ON app.creative_briefs AS RESTRICTIVE FOR INSERT "
        f'TO "{agent}" WITH CHECK ({unapproved} AND created_by_run_id IS NOT NULL AND EXISTS ('
        "SELECT 1 FROM app.creative_projects p WHERE p.id = creative_briefs.project_id "
        f"AND p.status IN ({DRAFTABLE_STATUSES})))"
    )
    op.execute(
        "CREATE POLICY storyboards_agent_inserts_run_drafts ON app.storyboards AS RESTRICTIVE FOR INSERT "
        f'TO "{agent}" WITH CHECK (created_by_run_id IS NOT NULL AND EXISTS ('
        "SELECT 1 FROM app.creative_projects p WHERE p.id = storyboards.project_id "
        f"AND p.status IN ({PLANNABLE_STATUSES})))"
    )

    # The workers' column grants on creative_projects cannot say which values they write either. This trigger
    # holds each worker role to the only status changes it makes (sections 5.2 and 9): the agent worker's first
    # storyboard plans a project whose brief was approved; the media worker starts QA, then passes or fails it.
    # So no bug in a worker approves, delivers or reopens a project, requests a render or skips QA; a reopened
    # project still names its approved version, so the approval check constraint alone would not stop that.
    # A project also names its render output once, and only a render output asset. The API changes statuses for
    # people (state machine checked, audited) and is not held; neither are superusers (operators). A login
    # role that inherits a worker role is held like it. TG_ARGV: the agent worker role, the media worker role.
    op.execute(
        """
        CREATE FUNCTION app.guard_project_update() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            worker text;
            allowed boolean;
        BEGIN
            IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
                RETURN NEW;
            END IF;
            IF NEW.output_asset_id IS DISTINCT FROM OLD.output_asset_id AND (
                OLD.output_asset_id IS NOT NULL
                OR NOT EXISTS (
                    SELECT 1 FROM app.assets a WHERE a.id = NEW.output_asset_id AND a.kind = 'RENDER_OUTPUT'
                )
            ) THEN
                RAISE EXCEPTION 'a project names its render output once, and only a render output asset'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
                RETURN NEW;
            END IF;
            IF pg_has_role(current_user, TG_ARGV[0], 'USAGE') THEN
                worker := 'agent worker';
                allowed := OLD.status = 'BRIEF_APPROVED' AND NEW.status = 'PLANNED';
            ELSIF pg_has_role(current_user, TG_ARGV[1], 'USAGE') THEN
                worker := 'media worker';
                allowed := (OLD.status, NEW.status) IN (('EDITING', 'QA'), ('QA', 'REVIEW'), ('QA', 'EDITING'));
            ELSE
                RETURN NEW;
            END IF;
            IF NOT allowed THEN
                RAISE EXCEPTION 'the % may not move a project from % to %', worker, OLD.status, NEW.status
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_creative_projects_guard BEFORE UPDATE ON app.creative_projects "
        f"FOR EACH ROW EXECUTE FUNCTION app.guard_project_update('{agent}', '{media}')"
    )

    for statement in _runtime_grants(runtime) + _media_grants(media) + _agent_worker_grants(agent):
        op.execute(statement)


def _runtime_grants(role: str) -> list[str]:
    """The API: everything a person does through the API, nothing the media pipeline alone may change."""
    r = f'"{role}"'
    return [
        "REVOKE ALL ON FUNCTION app.delivery_link_unit(uuid) FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION app.delivery_link_unit(uuid) TO {r}",
        f"GRANT SELECT, INSERT ON app.creative_projects TO {r}",
        "GRANT UPDATE (title, description, status, revision_round, approved_brief_id, approved_version_id, "
        f"updated_at, version) ON app.creative_projects TO {r}",
        f"GRANT SELECT, INSERT ON app.assets TO {r}",
        "GRANT UPDATE (title, description, tags, license_note, rights_status, rights_decided_by, rights_decided_at, "
        f"rights_note, archived_at, archived_by, archive_reason, updated_at, version) ON app.assets TO {r}",
        f"GRANT SELECT, INSERT ON app.upload_intents TO {r}",
        f"GRANT UPDATE (status, asset_id, completed_at) ON app.upload_intents TO {r}",
        f"GRANT SELECT, INSERT ON app.asset_versions TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.project_assets TO {r}",
        f"GRANT SELECT, INSERT ON app.creative_briefs TO {r}",
        f"GRANT UPDATE (status, approved_by, approved_at) ON app.creative_briefs TO {r}",
        f"GRANT SELECT, INSERT ON app.storyboards TO {r}",
        f"GRANT SELECT, INSERT ON app.render_jobs TO {r}",
        f"GRANT SELECT ON app.version_inputs TO {r}",
        f"GRANT SELECT, INSERT ON app.review_comments, app.review_decisions, app.project_reopenings TO {r}",
        f"GRANT SELECT, INSERT ON app.delivery_links TO {r}",
        "GRANT UPDATE (download_count, failed_attempts, locked_at, revoked_at, revoked_by, revoke_reason, "
        f"last_redeemed_at, version) ON app.delivery_links TO {r}",
        f"GRANT SELECT, INSERT ON app.delivery_downloads TO {r}",
        f"GRANT INSERT ON app.media_jobs TO {r}",
    ]


def _media_grants(role: str) -> list[str]:
    """The media worker (dispatcher): ingest, render, purge. No users, sessions, deliveries or decisions."""
    r = f'"{role}"'
    return [
        f"GRANT USAGE ON SCHEMA app TO {r}",
        f"GRANT EXECUTE ON FUNCTION app.current_user_id() TO {r}",
        f"GRANT SELECT ON app.business_units TO {r}",
        # The audit writer reads only the last entry hash of the chain.
        f"GRANT SELECT (seq, entry_hash), INSERT ON app.audit_logs TO {r}",
        f"GRANT INSERT ON app.notifications TO {r}",
        f"GRANT SELECT ON app.upload_intents TO {r}",
        f"GRANT UPDATE (status, incoming_purged_at) ON app.upload_intents TO {r}",
        f"GRANT SELECT, INSERT ON app.assets TO {r}",
        f"GRANT UPDATE (status, current_version_id, updated_at, version) ON app.assets TO {r}",
        f"GRANT SELECT, INSERT ON app.asset_versions TO {r}",
        f"GRANT UPDATE (scan_status, {', '.join(WORKER_VERSION_COLUMNS)}, updated_at) ON app.asset_versions TO {r}",
        f"GRANT SELECT, INSERT ON app.version_inputs TO {r}",
        f"GRANT SELECT ON app.creative_projects TO {r}",
        # QA starts, passes or fails; the first render names the output (held by app.guard_project_update).
        f"GRANT UPDATE (status, output_asset_id, updated_at, version) ON app.creative_projects TO {r}",
        f"GRANT SELECT ON app.project_assets, app.storyboards TO {r}",
        f"GRANT SELECT ON app.render_jobs TO {r}",
        "GRANT UPDATE (status, output_version_id, qa_report, tool_versions, failure_code, started_at, finished_at, "
        f"updated_at) ON app.render_jobs TO {r}",
        f"GRANT SELECT (id, business_unit_id, downloaded_at), DELETE ON app.delivery_downloads TO {r}",
        f"GRANT SELECT, INSERT ON app.media_jobs TO {r}",
        "GRANT UPDATE (status, run_after, attempts, locked_by, locked_until, lease_token, last_error_code, "
        f"updated_at) ON app.media_jobs TO {r}",
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker: agent runtime tables, the requester's grants, and drafting briefs and storyboards.

    Closes docs/phase-1 THREAT_MODEL s6 (the worker used the API's role): no sessions, no user e-mail
    addresses, no user or role changes, no agent configuration changes, no approval decisions, no storage keys.
    """
    r = f'"{role}"'
    return [
        f"GRANT USAGE ON SCHEMA app TO {r}",
        f"GRANT EXECUTE ON FUNCTION app.current_user_id() TO {r}",
        f"GRANT EXECUTE ON FUNCTION app.model_usage_total(timestamptz, timestamptz) TO {r}",
        f"GRANT SELECT ON app.business_units, app.user_roles TO {r}",
        f"GRANT SELECT (id, display_name, status) ON app.users TO {r}",
        f"GRANT SELECT (seq, entry_hash), INSERT ON app.audit_logs TO {r}",
        f"GRANT SELECT, INSERT ON app.tasks TO {r}",
        f"GRANT SELECT ON app.agent_definitions, app.agent_controls TO {r}",
        f"GRANT SELECT ON app.agent_runs TO {r}",
        "GRANT UPDATE (status, model_id, plan_summary, result_summary, model_calls, tool_call_count, "
        "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, failure_code, "
        f"cancelled_by, cancel_reason, deadline_at, started_at, finished_at, updated_at, version) ON app.agent_runs TO {r}",
        f"GRANT SELECT, INSERT ON app.tool_executions TO {r}",
        f"GRANT UPDATE (status, output, error_code, started_at, finished_at) ON app.tool_executions TO {r}",
        f"GRANT SELECT, INSERT ON app.approvals TO {r}",
        f"GRANT UPDATE (status, consumed_at, version) ON app.approvals TO {r}",
        f"GRANT INSERT ON app.agent_events, app.notifications TO {r}",
        f"GRANT SELECT, INSERT ON app.model_usage_ledger TO {r}",
        "GRANT UPDATE (status, model_id, cost_usd, input_tokens, output_tokens, cache_read_tokens, "
        f"cache_write_tokens, provider_request_id, stop_reason, outcome, settled_at) ON app.model_usage_ledger TO {r}",
        f"GRANT SELECT, INSERT ON app.agent_jobs TO {r}",
        "GRANT UPDATE (status, run_after, attempts, locked_by, locked_until, last_error_code, updated_at) "
        f"ON app.agent_jobs TO {r}",
        f"GRANT SELECT, INSERT ON app.worker_heartbeats TO {r}",
        f"GRANT UPDATE (provider, version, started_at, last_seen_at) ON app.worker_heartbeats TO {r}",
        # Phase 2 drafting tools (docs/phase-2/DESIGN.md s11): read the project and its catalog, add drafts.
        f"GRANT SELECT ON app.creative_projects, app.project_assets TO {r}",
        # Lock the project row, record changes, BRIEF_APPROVED -> PLANNED (held by creative_projects_agent_drafts_only
        # and app.guard_project_update); drafts as their run's (creative_briefs/storyboards_agent_inserts_run_drafts).
        f"GRANT UPDATE (status, updated_at, version) ON app.creative_projects TO {r}",
        "GRANT SELECT (id, business_unit_id, kind, title, status, current_version_id, source, bound_project_id, "
        f"archived_at) ON app.assets TO {r}",
        "GRANT SELECT (id, business_unit_id, asset_id, version_number, provenance, scan_status, mime_type, "
        f"size_bytes, duration_seconds, display_width, display_height, has_audio) ON app.asset_versions TO {r}",
        f"GRANT SELECT, INSERT ON app.creative_briefs, app.storyboards TO {r}",
    ]


def downgrade() -> None:
    attributes = context.config.attributes
    op.execute(
        "DROP TABLE IF EXISTS app.media_jobs, app.delivery_downloads, app.delivery_links, app.project_reopenings, "
        "app.review_decisions, app.review_comments, app.version_inputs, app.render_jobs, app.storyboards, app.creative_briefs, "
        "app.project_assets, app.asset_versions, app.upload_intents, app.assets, app.creative_projects CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS app.delivery_link_unit(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.guard_project_update()")
    op.execute("DELETE FROM app.notifications WHERE kind NOT IN (" + OLD_NOTIFICATION_KINDS + ")")
    op.execute("ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check")
    op.execute(
        f"ALTER TABLE app.notifications ADD CONSTRAINT notifications_kind_check "
        f"CHECK (kind IN ({OLD_NOTIFICATION_KINDS}))"
    )
    # The worker roles outlive the schema objects (created by infra/postgres/roles.sh): leave them inert.
    for attribute in ("media_role", "agent_worker_role"):
        role = f'"{attributes[attribute]}"'
        op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA app FROM {role}")
        op.execute(f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA app FROM {role}")
        op.execute(f"REVOKE ALL ON SCHEMA app FROM {role}")
