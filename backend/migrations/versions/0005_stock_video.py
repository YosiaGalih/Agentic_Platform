"""Phase 3 stock video business: marketplaces per unit, ideas, stock items, versioned metadata, marketplace
submissions with their transitions, royalty mappings, imports and lines (+RLS), and the least-privilege grants
of the API and agent worker roles (docs/phase-3/DESIGN.md section 8). The media worker gets nothing.

Revision ID: 0005_stock_video
Revises: 0004_review_after_failed_render
Create Date: 2026-12-20

Rollback plan: ``downgrade`` drops every Phase 3 table and function; the privileges granted here go with the
tables. No Phase 2 table is changed and nothing is written to object storage. Local/test only: royalty imports
are financial records, so in staging/production do not downgrade; roll forward, or restore from backup
(docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0005_stock_video"
down_revision: str | None = "0004_review_after_failed_render"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
PLATFORMS = "'adobe_stock','shutterstock'"
CURRENCIES = "'USD','EUR','GBP','IDR','AUD','CAD','JPY','SGD'"
IDEA_STATUSES = "'PROPOSED','ACCEPTED','IN_PRODUCTION','DONE','DISCARDED'"
SUBMISSION_STATUSES = (
    "'READY_FOR_APPROVAL','APPROVED_TO_SUBMIT','DECLINED','WITHDRAWN','SUBMITTED','UNDER_REVIEW','ACCEPTED',"
    "'REJECTED','REMOVED'"
)
# One open submission per item and marketplace (section 5.6): a closed one (DECLINED, WITHDRAWN, REJECTED,
# REMOVED) lets a revision start.
OPEN_SUBMISSION_STATUSES = "'READY_FOR_APPROVAL','APPROVED_TO_SUBMIT','SUBMITTED','UNDER_REVIEW','ACCEPTED'"
APPROVED_SUBMISSION_STATUSES = (
    "'APPROVED_TO_SUBMIT','SUBMITTED','UNDER_REVIEW','ACCEPTED','REJECTED','REMOVED'"
)
REJECTION_CODES = (
    "'TECHNICAL_QUALITY','METADATA','SIMILAR_CONTENT','RELEASE_MISSING','IP_TRADEMARK','AI_POLICY','OTHER'"
)
IMPORT_STATUSES = "'PREVIEW','PENDING_APPROVAL','POSTED','VOIDED','DISCARDED'"
LIVE_IMPORT_STATUSES = "'PREVIEW','PENDING_APPROVAL','POSTED'"
SHA256 = "~ '^[0-9a-f]{64}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"


# Text the people of a unit write: never blank, bounded (the services normalise and validate it first).
def _text(column: str, low: int, high: int) -> str:
    return f"length(btrim({column})) BETWEEN {low} AND {high}"


UNIT_TABLES = (
    "stock_platforms",
    "stock_ideas",
    "stock_items",
    "stock_metadata_versions",
    "stock_submissions",
    "stock_submission_transitions",
    "royalty_mappings",
    "royalty_imports",
    "royalty_lines",
)


def upgrade() -> None:
    attributes = context.config.attributes  # validated, distinct identifiers (see env.py)
    runtime, agent = attributes["runtime_role"], attributes["agent_worker_role"]

    # Marketplaces are off until Owner or Administrator turns one on for a unit (no row = off).
    op.execute(
        f"""
        CREATE TABLE app.stock_platforms (
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            platform_key varchar(30) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            is_enabled boolean NOT NULL DEFAULT false,
            updated_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (business_unit_id, platform_key)
        )
        """
    )

    # A person's idea starts ACCEPTED; an agent's starts PROPOSED (section 5.1). Exactly one author.
    op.execute(
        f"""
        CREATE TABLE app.stock_ideas (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            title varchar(120) NOT NULL CHECK ({_text("title", 1, 120)}),
            concept text NOT NULL CHECK ({_text("concept", 1, 2000)}),
            shot_notes text CHECK (shot_notes IS NULL OR length(shot_notes) <= 2000),
            keywords_seed text[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(keywords_seed) <= 20 AND length(array_to_string(keywords_seed, '')) <= 1000),
            target_platforms text[] NOT NULL DEFAULT '{{}}'
                CHECK (target_platforms <@ ARRAY[{PLATFORMS}]::text[]),
            priority varchar(10) NOT NULL CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),
            status varchar(20) NOT NULL CHECK (status IN ({IDEA_STATUSES})),
            source varchar(10) NOT NULL CHECK (source IN ('HUMAN', 'AGENT')),
            rationale text CHECK (rationale IS NULL OR length(rationale) <= 1000),
            task_id uuid,
            created_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_by_run_id uuid,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_stock_ideas_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT fk_stock_ideas_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_ideas_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_stock_ideas_one_author CHECK ((created_by IS NULL) <> (created_by_run_id IS NULL)),
            CONSTRAINT ck_stock_ideas_source CHECK ((source = 'AGENT') = (created_by_run_id IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_stock_ideas_unit_updated ON app.stock_ideas (business_unit_id, updated_at DESC, id DESC)"
    )

    # An item pins one asset version (section 5.2). Content facts are NULL until a person attests them
    # (facts_updated_at); once attested, an AI clip names its generator. The derived AI flag stays on.
    op.execute(
        """
        CREATE TABLE app.stock_items (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            asset_id uuid NOT NULL,
            asset_version_id uuid NOT NULL,
            origin varchar(10) NOT NULL CHECK (origin IN ('UPLOAD', 'RENDER')),
            project_id uuid,
            idea_id uuid,
            task_id uuid,
            has_identifiable_people boolean,
            has_identifiable_property boolean,
            release_names text[] NOT NULL DEFAULT '{}'
                CHECK (cardinality(release_names) <= 10 AND length(array_to_string(release_names, '')) <= 1000),
            content_note text CHECK (content_note IS NULL OR length(content_note) <= 1000),
            ai_generated boolean NOT NULL DEFAULT false,
            ai_generated_derived boolean NOT NULL DEFAULT false,
            ai_tool varchar(60) CHECK (ai_tool IS NULL OR length(btrim(ai_tool)) BETWEEN 1 AND 60),
            facts_updated_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            facts_updated_at timestamptz,
            status varchar(10) NOT NULL CHECK (status IN ('ACTIVE', 'ARCHIVED')),
            archived_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            archived_at timestamptz,
            current_metadata_version_id uuid,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_stock_items_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_stock_items_asset_version UNIQUE (business_unit_id, asset_version_id),
            CONSTRAINT fk_stock_items_asset_same_unit FOREIGN KEY (asset_id, business_unit_id)
                REFERENCES app.assets (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_items_version_same_unit FOREIGN KEY (asset_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_items_project_same_unit FOREIGN KEY (project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_items_idea_same_unit FOREIGN KEY (idea_id, business_unit_id)
                REFERENCES app.stock_ideas (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_items_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_stock_items_render_project CHECK ((origin = 'RENDER') = (project_id IS NOT NULL)),
            CONSTRAINT ck_stock_items_derived_ai CHECK (NOT ai_generated_derived OR ai_generated),
            CONSTRAINT ck_stock_items_attested_facts CHECK (
                facts_updated_at IS NULL OR (
                    facts_updated_by IS NOT NULL
                    AND has_identifiable_people IS NOT NULL
                    AND has_identifiable_property IS NOT NULL
                    AND (NOT ai_generated OR ai_tool IS NOT NULL)
                )
            ),
            CONSTRAINT ck_stock_items_archived CHECK (
                (status = 'ARCHIVED') = (archived_at IS NOT NULL) AND (archived_at IS NULL) = (archived_by IS NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_stock_items_unit_updated ON app.stock_items (business_unit_id, updated_at DESC, id DESC)"
    )
    op.execute("CREATE INDEX ix_stock_items_task ON app.stock_items (task_id) WHERE task_id IS NOT NULL")
    op.execute("CREATE INDEX ix_stock_items_idea ON app.stock_items (idea_id) WHERE idea_id IS NOT NULL")

    # Immutable metadata versions (section 5.3): exactly one author, a person or an agent run.
    op.execute(
        f"""
        CREATE TABLE app.stock_metadata_versions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            item_id uuid NOT NULL,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            title varchar(200) NOT NULL CHECK ({_text("title", 1, 200)}),
            description varchar(200) NOT NULL CHECK ({_text("description", 1, 200)}),
            keywords text[] NOT NULL
                CHECK (cardinality(keywords) BETWEEN 1 AND 50 AND length(array_to_string(keywords, '')) <= 2500),
            categories jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(categories) = 'object'),
            content_hash char(64) NOT NULL CHECK (content_hash {SHA256}),
            adopted_from_id uuid,
            created_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_by_run_id uuid,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_stock_metadata_versions_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_stock_metadata_versions_id_item UNIQUE (id, item_id, business_unit_id),
            CONSTRAINT uq_stock_metadata_versions_number UNIQUE (item_id, version_number),
            CONSTRAINT fk_stock_metadata_versions_item_same_unit FOREIGN KEY (item_id, business_unit_id)
                REFERENCES app.stock_items (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_metadata_versions_adopted_same_item
                FOREIGN KEY (adopted_from_id, item_id, business_unit_id)
                REFERENCES app.stock_metadata_versions (id, item_id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_metadata_versions_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_stock_metadata_versions_one_author
                CHECK ((created_by IS NULL) <> (created_by_run_id IS NULL)),
            CONSTRAINT ck_stock_metadata_versions_adopted_by_person
                CHECK (adopted_from_id IS NULL OR created_by IS NOT NULL)
        )
        """
    )
    # An item's current metadata is one of its own versions (the service keeps it a person's).
    op.execute(
        "ALTER TABLE app.stock_items ADD CONSTRAINT fk_stock_items_current_metadata_same_item "
        "FOREIGN KEY (current_metadata_version_id, id, business_unit_id) "
        "REFERENCES app.stock_metadata_versions (id, item_id, business_unit_id) ON DELETE RESTRICT"
    )

    # Submissions and their state machine (section 5.6). The payload hash binds what was approved; the
    # partial unique indexes keep one open submission per item and marketplace, and one marketplace id each.
    op.execute(
        f"""
        CREATE TABLE app.stock_submissions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            item_id uuid NOT NULL,
            platform_key varchar(30) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            metadata_version_id uuid NOT NULL,
            rule_set_version varchar(60) NOT NULL
                CHECK (rule_set_version ~ '^[a-z_]{{3,30}}\\.video\\.[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'),
            checklist jsonb NOT NULL CHECK (jsonb_typeof(checklist) = 'object'),
            attestations jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(attestations) = 'object'),
            package_filename varchar(30) NOT NULL CHECK (package_filename ~ '^kbt_[a-z2-7]{{12}}\\.(mp4|mov)$'),
            release_names text[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(release_names) <= 10 AND length(array_to_string(release_names, '')) <= 1000),
            file_sha256 char(64) NOT NULL CHECK (file_sha256 {SHA256}),
            payload_hash char(64) NOT NULL CHECK (payload_hash {SHA256}),
            status varchar(30) NOT NULL CHECK (status IN ({SUBMISSION_STATUSES})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_at timestamptz NOT NULL,
            approved_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_at timestamptz,
            step_up_at timestamptz,
            decline_reason varchar(500),
            submitted_at timestamptz,
            external_asset_id varchar(64) CHECK (external_asset_id ~ '^[A-Za-z0-9_-]{{1,64}}$'),
            rejection_code varchar(30) CHECK (rejection_code IN ({REJECTION_CODES})),
            status_note varchar(1000),
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_stock_submissions_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_stock_submissions_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT fk_stock_submissions_item_same_unit FOREIGN KEY (item_id, business_unit_id)
                REFERENCES app.stock_items (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_stock_submissions_metadata_same_item
                FOREIGN KEY (metadata_version_id, item_id, business_unit_id)
                REFERENCES app.stock_metadata_versions (id, item_id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_stock_submissions_approval CHECK (
                (approved_by IS NULL) = (approved_at IS NULL)
                AND (approved_at IS NULL) = (step_up_at IS NULL)
                AND (status NOT IN ({APPROVED_SUBMISSION_STATUSES}) OR approved_at IS NOT NULL)
                AND (status NOT IN ('READY_FOR_APPROVAL', 'DECLINED') OR approved_at IS NULL)
            ),
            CONSTRAINT ck_stock_submissions_declined CHECK ((status = 'DECLINED') = (decline_reason IS NOT NULL)),
            CONSTRAINT ck_stock_submissions_submitted CHECK (
                (status NOT IN ('SUBMITTED', 'UNDER_REVIEW', 'ACCEPTED', 'REJECTED', 'REMOVED')
                    OR submitted_at IS NOT NULL)
                AND (submitted_at IS NULL OR submitted_at >= approved_at)
            ),
            CONSTRAINT ck_stock_submissions_accepted CHECK (
                status NOT IN ('ACCEPTED', 'REMOVED') OR external_asset_id IS NOT NULL
            ),
            CONSTRAINT ck_stock_submissions_rejected CHECK ((status = 'REJECTED') = (rejection_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_stock_submissions_one_open ON app.stock_submissions (item_id, platform_key) "
        f"WHERE status IN ({OPEN_SUBMISSION_STATUSES})"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_stock_submissions_external_asset "
        "ON app.stock_submissions (business_unit_id, platform_key, external_asset_id) "
        "WHERE external_asset_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_stock_submissions_unit_updated "
        "ON app.stock_submissions (business_unit_id, updated_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_stock_submissions_package_filename "
        "ON app.stock_submissions (business_unit_id, platform_key, package_filename)"
    )

    # Every move of a submission, append-only. A recorded marketplace status carries the idempotency key
    # of the command that recorded it.
    op.execute(
        f"""
        CREATE TABLE app.stock_submission_transitions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            submission_id uuid NOT NULL,
            from_status varchar(30) CHECK (from_status IN ({SUBMISSION_STATUSES})),
            to_status varchar(30) NOT NULL CHECK (to_status IN ({SUBMISSION_STATUSES})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            note varchar(1000),
            idempotency_key varchar(100) CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_stock_submission_transitions_idempotency UNIQUE (actor_id, idempotency_key),
            CONSTRAINT fk_stock_submission_transitions_same_unit FOREIGN KEY (submission_id, business_unit_id)
                REFERENCES app.stock_submissions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_stock_submission_transitions_key
                CHECK ((idempotency_key IS NULL) = (request_fingerprint IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_stock_submission_transitions_submission "
        "ON app.stock_submission_transitions (submission_id, created_at)"
    )

    # Royalty column mappings: one immutable row per version (section 5.8).
    op.execute(
        f"""
        CREATE TABLE app.royalty_mappings (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            platform_key varchar(30) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            name varchar(100) NOT NULL CHECK ({_text("name", 1, 100)}),
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            columns jsonb NOT NULL CHECK (jsonb_typeof(columns) = 'object'),
            fixed_currency char(3) CHECK (fixed_currency IN ({CURRENCIES})),
            date_format varchar(10) NOT NULL
                CHECK (date_format IN ('YYYY-MM-DD', 'MM/DD/YYYY', 'DD/MM/YYYY', 'YYYY-MM')),
            decimal_separator char(1) NOT NULL CHECK (decimal_separator IN ('.', ',')),
            delimiter char(1) NOT NULL CHECK (delimiter IN (',', ';', E'\\t')),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_royalty_mappings_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_royalty_mappings_version UNIQUE (business_unit_id, platform_key, name, version_number)
        )
        """
    )

    # Royalty imports: preview, posting approved by someone else with step-up, void. The raw file is kept with
    # its import, never served back, and dropped when the import is discarded (its SHA-256 stays).
    op.execute(
        f"""
        CREATE TABLE app.royalty_imports (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            platform_key varchar(30) NOT NULL CHECK (platform_key IN ({PLATFORMS})),
            kind varchar(10) NOT NULL CHECK (kind IN ('CSV', 'MANUAL')),
            mapping_id uuid,
            file_sha256 char(64) CHECK (file_sha256 {SHA256}),
            file_bytes bytea CHECK (file_bytes IS NULL OR octet_length(file_bytes) <= 1000000),
            original_filename varchar(100),
            status varchar(20) NOT NULL CHECK (status IN ({IMPORT_STATUSES})),
            line_counts jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(line_counts) = 'object'),
            totals jsonb CHECK (totals IS NULL OR jsonb_typeof(totals) = 'object'),
            approval_hash char(64) CHECK (approval_hash {SHA256}),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_at timestamptz,
            approved_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_at timestamptz,
            step_up_at timestamptz,
            rejected_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            rejected_at timestamptz,
            rejection_note varchar(1000),
            voided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            voided_at timestamptz,
            void_step_up_at timestamptz,
            void_reason varchar(500),
            discarded_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            discarded_at timestamptz,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_royalty_imports_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_royalty_imports_idempotency UNIQUE (created_by, idempotency_key),
            CONSTRAINT fk_royalty_imports_mapping_same_unit FOREIGN KEY (mapping_id, business_unit_id)
                REFERENCES app.royalty_mappings (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_royalty_imports_kind CHECK (
                (kind = 'CSV' AND mapping_id IS NOT NULL AND file_sha256 IS NOT NULL)
                OR (kind = 'MANUAL' AND mapping_id IS NULL AND file_sha256 IS NULL AND file_bytes IS NULL)
            ),
            CONSTRAINT ck_royalty_imports_file_kept CHECK (
                kind = 'MANUAL' OR (status = 'DISCARDED') = (file_bytes IS NULL)
            ),
            CONSTRAINT ck_royalty_imports_requested CHECK (
                status NOT IN ('PENDING_APPROVAL', 'POSTED', 'VOIDED') OR (
                    requested_by IS NOT NULL AND requested_at IS NOT NULL AND approval_hash IS NOT NULL
                    AND totals IS NOT NULL
                )
            ),
            CONSTRAINT ck_royalty_imports_posted CHECK (
                (status IN ('POSTED', 'VOIDED')) = (approved_at IS NOT NULL)
                AND (approved_at IS NULL) = (approved_by IS NULL)
                AND (approved_at IS NULL) = (step_up_at IS NULL)
            ),
            CONSTRAINT ck_royalty_imports_voided CHECK (
                (status = 'VOIDED') = (voided_at IS NOT NULL)
                AND (voided_at IS NULL) = (voided_by IS NULL)
                AND (voided_at IS NULL) = (void_step_up_at IS NULL)
                AND (voided_at IS NULL) = (void_reason IS NULL)
            ),
            CONSTRAINT ck_royalty_imports_discarded CHECK (
                (status = 'DISCARDED') = (discarded_at IS NOT NULL) AND (discarded_at IS NULL) = (discarded_by IS NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_royalty_imports_live_file "
        "ON app.royalty_imports (business_unit_id, platform_key, file_sha256) "
        f"WHERE file_sha256 IS NOT NULL AND status IN ({LIVE_IMPORT_STATUSES})"
    )
    op.execute(
        "CREATE INDEX ix_royalty_imports_unit_created ON app.royalty_imports (business_unit_id, created_at DESC, id DESC)"
    )

    # Parsed royalty lines (section 5.8): gross, withholding and net are separate columns, never summed into
    # each other; money is NUMERIC with an allowlisted currency. Only the match changes once posted.
    op.execute(
        f"""
        CREATE TABLE app.royalty_lines (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            import_id uuid NOT NULL,
            row_number integer NOT NULL CHECK (row_number BETWEEN 1 AND 20001),
            period_date date,
            external_asset_id varchar(200),
            filename varchar(255),
            gross_amount numeric(14, 4) CHECK (abs(gross_amount) <= 1000000),
            withholding_amount numeric(14, 4) CHECK (abs(withholding_amount) <= 1000000),
            net_amount numeric(14, 4) CHECK (abs(net_amount) <= 1000000),
            currency char(3) CHECK (currency IN ({CURRENCIES})),
            units integer CHECK (units BETWEEN -1000000 AND 1000000),
            transaction_ref varchar(200),
            license_type varchar(200),
            title_text varchar(2000),
            parse_status varchar(10) NOT NULL CHECK (parse_status IN ('OK', 'ERROR', 'DUPLICATE', 'SKIPPED')),
            error_code varchar(40) CHECK (error_code ~ '^[A-Z][A-Z0-9_]{{0,39}}$'),
            line_hash char(64) CHECK (line_hash {SHA256}),
            submission_id uuid,
            match_status varchar(10) CHECK (match_status IN ('MATCHED', 'UNMATCHED', 'MANUAL')),
            CONSTRAINT uq_royalty_lines_row UNIQUE (import_id, row_number),
            CONSTRAINT fk_royalty_lines_import_same_unit FOREIGN KEY (import_id, business_unit_id)
                REFERENCES app.royalty_imports (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_royalty_lines_submission_same_unit FOREIGN KEY (submission_id, business_unit_id)
                REFERENCES app.stock_submissions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_royalty_lines_error CHECK ((parse_status = 'ERROR') = (error_code IS NOT NULL)),
            CONSTRAINT ck_royalty_lines_ok CHECK (
                parse_status NOT IN ('OK', 'DUPLICATE') OR (
                    period_date IS NOT NULL AND currency IS NOT NULL AND line_hash IS NOT NULL
                    AND (gross_amount IS NOT NULL OR net_amount IS NOT NULL)
                    AND (external_asset_id IS NOT NULL OR filename IS NOT NULL)
                )
            ),
            CONSTRAINT ck_royalty_lines_match CHECK (
                (submission_id IS NOT NULL) = (match_status IS NOT NULL AND match_status <> 'UNMATCHED')
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_royalty_lines_line_hash ON app.royalty_lines (business_unit_id, line_hash)")
    op.execute(
        "CREATE INDEX ix_royalty_lines_transaction_ref ON app.royalty_lines (business_unit_id, transaction_ref) "
        "WHERE transaction_ref IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_royalty_lines_submission ON app.royalty_lines (submission_id) WHERE submission_id IS NOT NULL"
    )

    # A royalty line's parse result may change (OK <-> DUPLICATE) only while its import is in preview, and its
    # match only once the import is posted: a posted figure is never re-parsed, a preview is never matched.
    # Superusers (operators) are not held.
    op.execute(
        """
        CREATE FUNCTION app.guard_royalty_line_update() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            import_status text;
        BEGIN
            IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
                RETURN NEW;
            END IF;
            SELECT status INTO import_status FROM app.royalty_imports WHERE id = NEW.import_id;
            IF NEW.parse_status IS DISTINCT FROM OLD.parse_status AND NOT (
                import_status = 'PREVIEW'
                AND OLD.parse_status IN ('OK', 'DUPLICATE') AND NEW.parse_status IN ('OK', 'DUPLICATE')
            ) THEN
                RAISE EXCEPTION 'a royalty line is re-checked for duplicates only while its import is in preview'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF (NEW.match_status IS DISTINCT FROM OLD.match_status
                    OR NEW.submission_id IS DISTINCT FROM OLD.submission_id)
                AND (import_status <> 'POSTED' OR OLD.parse_status <> 'OK') THEN
                RAISE EXCEPTION 'only the OK lines of a posted royalty import are matched'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_royalty_lines_guard BEFORE UPDATE ON app.royalty_lines "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_royalty_line_update()"
    )

    # --- row-level security on every stock table
    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )

    # Grants cannot say which values an INSERT writes: these restrictive policies (ANDed with the unit policy)
    # hold each role to the rows its commands start with. A person's idea is ACCEPTED and theirs; a person's
    # metadata version is theirs; a submission starts awaiting approval; an import starts in preview. An agent
    # run inserts only PROPOSED ideas and metadata drafts that name the run (section 10).
    op.execute(
        f'CREATE POLICY stock_ideas_api_inserts_accepted ON app.stock_ideas AS RESTRICTIVE FOR INSERT TO "{runtime}" '
        "WITH CHECK (status = 'ACCEPTED' AND source = 'HUMAN' AND created_by_run_id IS NULL)"
    )
    op.execute(
        "CREATE POLICY stock_metadata_versions_api_inserts_people ON app.stock_metadata_versions AS RESTRICTIVE "
        f'FOR INSERT TO "{runtime}" WITH CHECK (created_by_run_id IS NULL)'
    )
    op.execute(
        "CREATE POLICY stock_submissions_api_inserts_requests ON app.stock_submissions AS RESTRICTIVE FOR INSERT "
        f"TO \"{runtime}\" WITH CHECK (status = 'READY_FOR_APPROVAL' AND approved_by IS NULL)"
    )
    op.execute(
        "CREATE POLICY royalty_imports_api_inserts_previews ON app.royalty_imports AS RESTRICTIVE FOR INSERT "
        f"TO \"{runtime}\" WITH CHECK (status = 'PREVIEW' AND requested_by IS NULL AND approved_by IS NULL)"
    )
    op.execute(
        f'CREATE POLICY stock_ideas_agent_inserts_proposals ON app.stock_ideas AS RESTRICTIVE FOR INSERT TO "{agent}" '
        "WITH CHECK (status = 'PROPOSED' AND source = 'AGENT' AND created_by IS NULL AND created_by_run_id IS NOT NULL)"
    )
    op.execute(
        "CREATE POLICY stock_metadata_versions_agent_inserts_drafts ON app.stock_metadata_versions AS RESTRICTIVE "
        f'FOR INSERT TO "{agent}" WITH CHECK (created_by IS NULL AND created_by_run_id IS NOT NULL '
        "AND adopted_from_id IS NULL)"
    )

    for statement in _runtime_grants(runtime) + _agent_worker_grants(agent):
        op.execute(statement)


def _runtime_grants(role: str) -> list[str]:
    """The API: what people do through it. History (metadata versions, transitions, mappings) is insert-only;
    nothing is deleted; posted royalty lines change only their match (app.guard_royalty_line_update)."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT, INSERT ON app.stock_platforms TO {r}",
        f"GRANT UPDATE (is_enabled, updated_by, updated_at) ON app.stock_platforms TO {r}",
        f"GRANT SELECT, INSERT ON app.stock_ideas TO {r}",
        "GRANT UPDATE (title, concept, shot_notes, keywords_seed, target_platforms, priority, status, task_id, "
        f"updated_at, version) ON app.stock_ideas TO {r}",
        f"GRANT SELECT, INSERT ON app.stock_items TO {r}",
        "GRANT UPDATE (has_identifiable_people, has_identifiable_property, release_names, content_note, "
        "ai_generated, ai_tool, facts_updated_by, facts_updated_at, status, archived_by, archived_at, "
        f"current_metadata_version_id, task_id, updated_at, version) ON app.stock_items TO {r}",
        f"GRANT SELECT, INSERT ON app.stock_metadata_versions TO {r}",
        f"GRANT SELECT, INSERT ON app.stock_submissions TO {r}",
        "GRANT UPDATE (status, approved_by, approved_at, step_up_at, decline_reason, submitted_at, "
        f"external_asset_id, rejection_code, status_note, updated_at, version) ON app.stock_submissions TO {r}",
        f"GRANT SELECT, INSERT ON app.stock_submission_transitions TO {r}",
        f"GRANT SELECT, INSERT ON app.royalty_mappings TO {r}",
        f"GRANT SELECT, INSERT ON app.royalty_imports TO {r}",
        "GRANT UPDATE (status, file_bytes, line_counts, totals, approval_hash, requested_by, requested_at, "
        "approved_by, approved_at, step_up_at, rejected_by, rejected_at, rejection_note, voided_by, voided_at, "
        f"void_step_up_at, void_reason, discarded_by, discarded_at, updated_at, version) ON app.royalty_imports TO {r}",
        f"GRANT SELECT, INSERT ON app.royalty_lines TO {r}",
        f"GRANT UPDATE (parse_status, submission_id, match_status) ON app.royalty_lines TO {r}",
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker's stock drafting tools (section 10): read the item of the task, its idea and the latest
    metadata; insert PROPOSED ideas and metadata drafts of its run. No update, no submissions, no royalties."""
    r = f'"{role}"'
    return [
        "GRANT SELECT (id, business_unit_id, title, concept, shot_notes, keywords_seed, target_platforms, "
        f"priority, status, source, task_id, created_at) ON app.stock_ideas TO {r}",
        f"GRANT INSERT ON app.stock_ideas TO {r}",
        "GRANT SELECT (id, business_unit_id, asset_id, asset_version_id, origin, idea_id, task_id, "
        "has_identifiable_people, has_identifiable_property, release_names, content_note, ai_generated, ai_tool, "
        f"status, current_metadata_version_id) ON app.stock_items TO {r}",
        "GRANT SELECT (id, business_unit_id, item_id, version_number, title, description, keywords, categories, "
        f"created_by_run_id, created_at) ON app.stock_metadata_versions TO {r}",
        f"GRANT INSERT ON app.stock_metadata_versions TO {r}",
    ]


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS app.royalty_lines, app.royalty_imports, app.royalty_mappings, "
        "app.stock_submission_transitions, app.stock_submissions, app.stock_metadata_versions, app.stock_items, "
        "app.stock_ideas, app.stock_platforms CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS app.guard_royalty_line_update()")
