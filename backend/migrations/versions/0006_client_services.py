"""Phase 4 client video services: clients, versioned document profiles and rate cards, versioned quotes with
their lines and transitions, client projects with videos, milestones, Owner overrides and watermarked previews,
invoices, payments (with PPh 23 withholding) and their transitions, receipts, refunds and their transitions,
uploaded proofs and generated PDFs, gap-free document counters, agent drafts and task links (+RLS); the Phase 2
columns the gates need; and the least-privilege grants of the API, media worker and agent worker roles
(docs/phase-4/DESIGN.md section 8, docs/phase-4/IMPLEMENTATION_PLAN.md Task 1).

Revision ID: 0006_client_services
Revises: 0005_stock_video
Create Date: 2026-12-21

Money is IDR only: ``numeric(14, 2)`` holding whole rupiah, with ``currency_code = 'IDR'``. Amounts never change
after insert, for every role (superusers included): corrections are a void, a reversal or a new version. The
status history (the three ``*_transitions`` tables) is appended and never changed, by any role either.

Rollback plan: ``downgrade`` drops every Phase 4 table and function, the three Phase 2 columns, and the two media
job kinds (their jobs are deleted first); the privileges granted here go with the tables. Objects written to
storage (client documents, previews) are not removed. Local/test only: invoices, payments, receipts and refunds
are financial records, so in staging/production do not downgrade; roll forward, or restore from backup
(docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0006_client_services"
down_revision: str | None = "0005_stock_video"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
SHA256 = "~ '^[0-9a-f]{64}$'"
IDEMPOTENCY_KEY = "~ '^[A-Za-z0-9._:-]{8,100}$'"
CODE = "~ '^[A-Z][A-Z0-9_]{0,59}$'"
PHONE = "~ '^[0-9+() -]{6,30}$'"
EMAIL = "~ '^[^@[:space:]]+@[^@[:space:]]+$'"
NPWP = "~ '^[0-9]{15,16}$'"
BANK_ACCOUNT = "~ '^[0-9]{6,20}$'"
ITEM_CODE = "~ '^[A-Z0-9_]{2,30}$'"
IDR = "currency_code char(3) NOT NULL DEFAULT 'IDR' CHECK (currency_code = 'IDR')"
# Totals are at most 10 billion rupiah; before a discount a subtotal (and a line) may reach 100 x 1 billion.
MAX_TOTAL = "10000000000"
MAX_SUBTOTAL = "100000000000"

QUOTE_STATUSES = "'DRAFT','PENDING_APPROVAL','APPROVED','SENT','ACCEPTED','DECLINED','REJECTED','WITHDRAWN'"
SETTINGS_STATUSES = "'DRAFT','ACTIVE','RETIRED'"
LINE_UNITS = "'PER_PACKAGE','PER_ITEM','PER_REVISION','PER_10_SECONDS'"
PAYMENT_STATUSES = "'PENDING_VERIFICATION','VERIFIED','REJECTED','REVERSED'"
REFUND_STATUSES = "'REQUESTED','APPROVED','COMPLETED','REJECTED','CANCELLED'"
PROOF_PURPOSES = "'PAYMENT_PROOF','WITHHOLDING_PROOF','ACCEPTANCE_PROOF'"
PDF_PURPOSES = "'QUOTE_PDF','INVOICE_PDF','RECEIPT_PDF'"
PROOF_MAX_BYTES = 5 * 1024 * 1024  # an uploaded proof (section 5.8)
OVERRIDE_KINDS = "'START_PRODUCTION_BEFORE_DP','REVISION_BEYOND_ALLOWANCE','DELIVER_BEFORE_PAYMENT'"
MESSAGE_KINDS = "'QUOTE_COVER','INVOICE_REMINDER','PROJECT_UPDATE','PREVIEW_COVER','CLARIFICATION'"
OLD_MEDIA_JOB_KINDS = "'INGEST', 'RENDER', 'PURGE'"
MEDIA_JOB_KINDS = "'INGEST', 'RENDER', 'PURGE', 'SCAN_DOCUMENT', 'RENDER_PREVIEW'"
OLD_REVOKE_REASONS = "'MANUAL', 'SUPERSEDED'"
REVOKE_REASONS = "'MANUAL', 'SUPERSEDED', 'PROJECT_CANCELLED'"


def _text(column: str, low: int, high: int) -> str:
    """Text the people of a unit write: never blank, bounded (the services clean and validate it first)."""
    return f"length(btrim({column})) BETWEEN {low} AND {high}"


def _optional(column: str, high: int) -> str:
    return f"{column} IS NULL OR {_text(column, 1, high)}"


def _money(column: str, *, positive: bool = False, maximum: str = MAX_TOTAL, null: bool = False) -> str:
    """A whole-rupiah amount column."""
    condition = (
        f"{column} {'>' if positive else '>='} 0 AND {column} <= {maximum} AND {column} = trunc({column})"
    )
    if null:
        return f"{column} numeric(14, 2) CHECK ({column} IS NULL OR ({condition}))"
    return f"{column} numeric(14, 2) NOT NULL CHECK ({condition})"


def _number(prefix: str) -> str:
    return f"~ '^{prefix}/[0-9]{{4}}/[0-9]{{4,6}}$'"


UNIT_TABLES = (
    "clients",
    "client_document_profiles",
    "client_rate_cards",
    "client_rate_card_items",
    "client_document_files",
    "client_document_contents",
    "client_document_uploads",
    "client_quotes",
    "client_quote_versions",
    "client_quote_lines",
    "client_quote_transitions",
    "client_projects",
    "client_project_videos",
    "client_project_milestones",
    "client_overrides",
    "client_video_previews",
    "client_invoices",
    "client_payments",
    "client_payment_transitions",
    "client_receipts",
    "client_refunds",
    "client_refund_transitions",
    "document_counters",
    "client_agent_drafts",
    "client_task_links",
)

GUARD_FUNCTIONS = (
    "client_changed_columns(jsonb, jsonb)",
    "guard_client_settings_update()",
    "guard_client_rate_card_item_change()",
    "guard_client_quote_update()",
    "guard_client_quote_version_update()",
    "guard_client_quote_line_change()",
    "guard_client_project_update()",
    "guard_client_video_update()",
    "guard_client_override_update()",
    "guard_client_preview_update()",
    "guard_client_document_file_update()",
    "guard_client_document_content_change()",
    "guard_client_document_upload_change()",
    "guard_client_invoice_update()",
    "guard_client_payment_update()",
    "guard_client_receipt_update()",
    "guard_client_refund_update()",
    "guard_document_counter_update()",
    "guard_client_history_change()",
)


def upgrade() -> None:
    attributes = context.config.attributes  # validated, distinct identifiers (see env.py)
    runtime, media, agent = (
        attributes["runtime_role"],
        attributes["media_role"],
        attributes["agent_worker_role"],
    )
    _create_settings_tables()
    _create_quote_tables()
    _create_project_tables()
    _create_money_tables()
    _create_agent_tables()
    _alter_phase2_tables()
    _create_guards()

    # --- row-level security on every client table
    for table in UNIT_TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} "
            f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
        )
    _create_insert_policies(runtime, media)

    for statement in _runtime_grants(runtime) + _media_grants(media) + _agent_worker_grants(agent):
        op.execute(statement)


def _create_settings_tables() -> None:
    # Clients (section 5.1). Contacts are personal data: never logged, audited (column names only) or prompted.
    op.execute(
        f"""
        CREATE TABLE app.clients (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            display_name varchar(120) NOT NULL CHECK ({_text("display_name", 1, 120)}),
            contact_name varchar(120) CHECK ({_optional("contact_name", 120)}),
            phone varchar(30) CHECK (phone IS NULL OR phone {PHONE}),
            email varchar(254) CHECK (email IS NULL OR email {EMAIL}),
            billing_address varchar(500) CHECK ({_optional("billing_address", 500)}),
            npwp varchar(16) CHECK (npwp IS NULL OR npwp {NPWP}),
            note varchar(2000) CHECK ({_optional("note", 2000)}),
            status varchar(10) NOT NULL CHECK (status IN ('ACTIVE', 'ARCHIVED')),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            archived_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            archived_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_clients_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_clients_archived CHECK (
                (status = 'ARCHIVED') = (archived_at IS NOT NULL) AND (archived_at IS NULL) = (archived_by IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_clients_unit_name ON app.clients (business_unit_id, display_name, id)")

    # Versioned document profile: business identity and the bank account printed on quotes and invoices
    # (section 7). A version is a draft until the Owner activates it (step-up); one active version per unit.
    op.execute(
        f"""
        CREATE TABLE app.client_document_profiles (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            status varchar(10) NOT NULL CHECK (status IN ({SETTINGS_STATUSES})),
            business_name varchar(120) NOT NULL CHECK ({_text("business_name", 1, 120)}),
            address varchar(500) NOT NULL CHECK ({_text("address", 1, 500)}),
            phone varchar(30) CHECK (phone IS NULL OR phone {PHONE}),
            email varchar(254) CHECK (email IS NULL OR email {EMAIL}),
            npwp varchar(16) CHECK (npwp IS NULL OR npwp {NPWP}),
            bank_name varchar(60) NOT NULL CHECK ({_text("bank_name", 1, 60)}),
            bank_account_number varchar(20) NOT NULL CHECK (bank_account_number {BANK_ACCOUNT}),
            bank_account_holder varchar(120) NOT NULL CHECK ({_text("bank_account_holder", 1, 120)}),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            activated_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            activated_at timestamptz,
            step_up_at timestamptz,
            retired_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_document_profiles_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_document_profiles_version UNIQUE (business_unit_id, version_number),
            CONSTRAINT ck_client_document_profiles_activated CHECK (
                (status <> 'DRAFT') = (activated_at IS NOT NULL)
                AND (activated_at IS NULL) = (activated_by IS NULL)
                AND (activated_at IS NULL) = (step_up_at IS NULL)
            ),
            CONSTRAINT ck_client_document_profiles_retired CHECK ((status = 'RETIRED') = (retired_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_client_document_profiles_one_active ON app.client_document_profiles "
        "(business_unit_id) WHERE status = 'ACTIVE'"
    )

    # Versioned rate card (section 5.2): a draft is edited, then activated by the Owner (step-up); an active or
    # retired version never changes. One active version per unit.
    op.execute(
        f"""
        CREATE TABLE app.client_rate_cards (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_number integer NOT NULL CHECK (version_number BETWEEN 1 AND 10000),
            status varchar(10) NOT NULL CHECK (status IN ({SETTINGS_STATUSES})),
            max_discount_percent smallint NOT NULL DEFAULT 20 CHECK (max_discount_percent BETWEEN 0 AND 50),
            default_dp_percent smallint NOT NULL DEFAULT 50
                CHECK (default_dp_percent BETWEEN 0 AND 100 AND default_dp_percent % 5 = 0),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            activated_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            activated_at timestamptz,
            step_up_at timestamptz,
            retired_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_rate_cards_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_rate_cards_version UNIQUE (business_unit_id, version_number),
            CONSTRAINT ck_client_rate_cards_activated CHECK (
                (status <> 'DRAFT') = (activated_at IS NOT NULL)
                AND (activated_at IS NULL) = (activated_by IS NULL)
                AND (activated_at IS NULL) = (step_up_at IS NULL)
            ),
            CONSTRAINT ck_client_rate_cards_retired CHECK ((status = 'RETIRED') = (retired_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_client_rate_cards_one_active ON app.client_rate_cards (business_unit_id) "
        "WHERE status = 'ACTIVE'"
    )

    # A package makes one video per unit; an add-on makes one only when it creates_video (its own revision
    # allowance) and is priced per item.
    op.execute(
        f"""
        CREATE TABLE app.client_rate_card_items (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            rate_card_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 50),
            code varchar(30) NOT NULL CHECK (code {ITEM_CODE}),
            kind varchar(10) NOT NULL CHECK (kind IN ('PACKAGE', 'ADDON')),
            name varchar(120) NOT NULL CHECK ({_text("name", 1, 120)}),
            description varchar(1000) CHECK ({_optional("description", 1000)}),
            unit_price numeric(14, 2) NOT NULL
                CHECK (unit_price BETWEEN 1 AND 1000000000 AND unit_price = trunc(unit_price)),
            {IDR},
            unit varchar(20) NOT NULL CHECK (unit IN ({LINE_UNITS})),
            base_duration_s integer CHECK (base_duration_s IS NULL OR base_duration_s BETWEEN 1 AND 3600),
            revision_allowance smallint CHECK (revision_allowance IS NULL OR revision_allowance BETWEEN 0 AND 10),
            creates_video boolean NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_client_rate_card_items_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_rate_card_items_code UNIQUE (rate_card_id, code),
            CONSTRAINT uq_client_rate_card_items_position UNIQUE (rate_card_id, position),
            CONSTRAINT fk_client_rate_card_items_card_same_unit FOREIGN KEY (rate_card_id, business_unit_id)
                REFERENCES app.client_rate_cards (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_rate_card_items_kind CHECK (
                CASE WHEN kind = 'PACKAGE' THEN
                    unit = 'PER_PACKAGE' AND creates_video AND base_duration_s IS NOT NULL
                    AND revision_allowance IS NOT NULL
                ELSE
                    unit <> 'PER_PACKAGE' AND base_duration_s IS NULL
                    AND creates_video = (revision_allowance IS NOT NULL)
                    AND (NOT creates_video OR unit = 'PER_ITEM')
                END
            )
        )
        """
    )

    # Uploaded proofs (scanned by the media worker) and the PDFs the API generates (CLEAN from the start).
    # Never rendered, converted or previewed on the server; only their magic bytes were checked. A proof ends
    # CLEAN (moved to kbt-media under storage_key), INFECTED (ClamAV found something) or REJECTED (it could
    # not be scanned to the end: the scan job died, or the file went past clamd's limits); only CLEAN is
    # ever handed out.
    op.execute(
        f"""
        CREATE TABLE app.client_document_files (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            purpose varchar(20) NOT NULL CHECK (purpose IN ({PROOF_PURPOSES}, {PDF_PURPOSES})),
            storage_key varchar(200) CHECK (storage_key IS NULL OR length(storage_key) BETWEEN 1 AND 200),
            mime_type varchar(30) NOT NULL CHECK (mime_type IN ('image/jpeg', 'image/png', 'application/pdf')),
            sha256 char(64) NOT NULL CHECK (sha256 {SHA256}),
            size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 10485760),
            scan_status varchar(10) NOT NULL CHECK (scan_status IN ('SCANNING', 'CLEAN', 'INFECTED', 'REJECTED')),
            scanned_at timestamptz,
            uploaded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            idempotency_key varchar(100) CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_client_document_files_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_document_files_storage_key UNIQUE (storage_key),
            CONSTRAINT uq_client_document_files_idempotency UNIQUE (uploaded_by, idempotency_key),
            CONSTRAINT ck_client_document_files_key CHECK ((idempotency_key IS NULL) = (request_fingerprint IS NULL)),
            CONSTRAINT ck_client_document_files_scanned CHECK ((scan_status = 'SCANNING') = (scanned_at IS NULL)),
            CONSTRAINT ck_client_document_files_purpose CHECK (
                CASE WHEN purpose IN ({PDF_PURPOSES}) THEN mime_type = 'application/pdf'
                     ELSE size_bytes <= {PROOF_MAX_BYTES} END
            ),
            CONSTRAINT ck_client_document_files_stored CHECK ((purpose IN ({PDF_PURPOSES})) = (storage_key IS NULL))
        )
        """
    )
    # The bytes of the PDFs the API makes. They live in the database, not in object storage: the API is not
    # on the storage network and may not write to kbt-media (ADR-012, ADR-013). Written once, with the
    # digest and size of their file row (app.guard_client_document_content_change), never changed.
    op.execute(
        """
        CREATE TABLE app.client_document_contents (
            file_id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            content bytea NOT NULL CHECK (octet_length(content) BETWEEN 1 AND 10485760),
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_client_document_contents_file_same_unit FOREIGN KEY (file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    # The bytes of an uploaded proof between the upload and its scan (Task 12). The API is not on the storage
    # network, so it hands the file to the media worker here, in the transaction that records the file and
    # queues its SCAN_DOCUMENT job; the worker scans the bytes, copies a clean file to kbt-media and deletes
    # the row whatever the verdict. Written once, with the digest and size of its file row
    # (app.guard_client_document_upload_change), never changed.
    op.execute(
        f"""
        CREATE TABLE app.client_document_uploads (
            file_id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            content bytea NOT NULL CHECK (octet_length(content) BETWEEN 1 AND {PROOF_MAX_BYTES}),
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_client_document_uploads_file_same_unit FOREIGN KEY (file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )


def _create_quote_tables() -> None:
    # Quotes (sections 5.3, 5.4): the number is given at the first submission; EXPIRED is computed, not stored.
    # An ADDITIONAL quote belongs to an existing client project (foreign key added with client_projects).
    op.execute(
        f"""
        CREATE TABLE app.client_quotes (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            number varchar(20) CHECK (number IS NULL OR number {_number("PNW")}),
            kind varchar(10) NOT NULL CHECK (kind IN ('BASE', 'ADDITIONAL')),
            client_id uuid NOT NULL,
            client_project_id uuid,
            status varchar(20) NOT NULL CHECK (status IN ({QUOTE_STATUSES})),
            current_version_id uuid,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_quotes_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_quotes_id_client UNIQUE (id, client_id),
            CONSTRAINT uq_client_quotes_number UNIQUE (business_unit_id, number),
            CONSTRAINT uq_client_quotes_idempotency UNIQUE (created_by, idempotency_key),
            CONSTRAINT fk_client_quotes_client_same_unit FOREIGN KEY (client_id, business_unit_id)
                REFERENCES app.clients (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_quotes_kind CHECK ((kind = 'ADDITIONAL') = (client_project_id IS NOT NULL)),
            CONSTRAINT ck_client_quotes_numbered CHECK (status IN ('DRAFT', 'WITHDRAWN') OR number IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_quotes_unit_status ON app.client_quotes (business_unit_id, status, updated_at DESC)"
    )
    op.execute("CREATE INDEX ix_client_quotes_client ON app.client_quotes (client_id, created_at DESC)")

    # Quote versions: a draft is replaced in place until submitted_at is set; a submitted version never changes
    # (app.guard_client_quote_version_update) except being superseded, approved and given its PDF.
    op.execute(
        f"""
        CREATE TABLE app.client_quote_versions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            quote_id uuid NOT NULL,
            version_no smallint NOT NULL CHECK (version_no BETWEEN 1 AND 1000),
            state varchar(12) NOT NULL CHECK (state IN ('CURRENT', 'SUPERSEDED')),
            rate_card_id uuid NOT NULL,
            profile_id uuid,
            title varchar(200) NOT NULL CHECK ({_text("title", 1, 200)}),
            scope varchar(4000) CHECK ({_optional("scope", 4000)}),
            exclusions varchar(2000) CHECK ({_optional("exclusions", 2000)}),
            client_note varchar(1000) CHECK ({_optional("client_note", 1000)}),
            discount_percent smallint NOT NULL CHECK (discount_percent BETWEEN 0 AND 50),
            dp_percent smallint NOT NULL CHECK (dp_percent BETWEEN 0 AND 100 AND dp_percent % 5 = 0),
            delivery_due date NOT NULL,
            valid_until date NOT NULL,
            {_money("subtotal", positive=True, maximum=MAX_SUBTOTAL)},
            {_money("discount_amount", maximum=MAX_SUBTOTAL)},
            {_money("total", positive=True)},
            {_money("dp_amount")},
            {_money("final_amount")},
            tax_mode varchar(10) NOT NULL DEFAULT 'NONE' CHECK (tax_mode = 'NONE'),
            {_money("tax_amount")},
            {IDR},
            payload_hash char(64) CHECK (payload_hash {SHA256}),
            submitted_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            submitted_at timestamptz,
            approved_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            approved_at timestamptz,
            step_up_at timestamptz,
            pdf_file_id uuid,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_client_quote_versions_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_quote_versions_id_quote UNIQUE (id, quote_id),
            CONSTRAINT uq_client_quote_versions_number UNIQUE (quote_id, version_no),
            CONSTRAINT fk_client_quote_versions_quote_same_unit FOREIGN KEY (quote_id, business_unit_id)
                REFERENCES app.client_quotes (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_versions_rate_card_same_unit FOREIGN KEY (rate_card_id, business_unit_id)
                REFERENCES app.client_rate_cards (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_versions_profile_same_unit FOREIGN KEY (profile_id, business_unit_id)
                REFERENCES app.client_document_profiles (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_versions_pdf_same_unit FOREIGN KEY (pdf_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_quote_versions_totals CHECK (
                discount_amount <= subtotal AND total = subtotal - discount_amount
                AND dp_amount + final_amount = total AND tax_amount = 0
            ),
            CONSTRAINT ck_client_quote_versions_submitted CHECK (
                (submitted_at IS NULL) = (submitted_by IS NULL)
                AND (submitted_at IS NULL) = (payload_hash IS NULL)
                AND (submitted_at IS NULL) = (profile_id IS NULL)
            ),
            CONSTRAINT ck_client_quote_versions_approved CHECK (
                (approved_at IS NULL OR submitted_at IS NOT NULL)
                AND (approved_at IS NULL) = (approved_by IS NULL)
                AND (approved_at IS NULL) = (step_up_at IS NULL)
                AND (pdf_file_id IS NULL OR approved_at IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_client_quote_versions_one_current ON app.client_quote_versions (quote_id) "
        "WHERE state = 'CURRENT'"
    )
    op.execute(
        "ALTER TABLE app.client_quotes ADD CONSTRAINT fk_client_quotes_current_version "
        "FOREIGN KEY (current_version_id, id) REFERENCES app.client_quote_versions (id, quote_id) "
        "ON DELETE RESTRICT"
    )

    # Lines copy the rate card item at the time (code, name, unit, price). The target video of an extra
    # revision is added with client_project_videos.
    op.execute(
        f"""
        CREATE TABLE app.client_quote_lines (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 50),
            rate_card_item_id uuid NOT NULL,
            item_code varchar(30) NOT NULL CHECK (item_code {ITEM_CODE}),
            item_kind varchar(10) NOT NULL CHECK (item_kind IN ('PACKAGE', 'ADDON')),
            item_name varchar(120) NOT NULL CHECK ({_text("item_name", 1, 120)}),
            unit varchar(20) NOT NULL CHECK (unit IN ({LINE_UNITS})),
            unit_price numeric(14, 2) NOT NULL
                CHECK (unit_price BETWEEN 1 AND 1000000000 AND unit_price = trunc(unit_price)),
            quantity smallint NOT NULL CHECK (quantity BETWEEN 1 AND 100),
            {_money("line_total", positive=True, maximum=MAX_SUBTOTAL)},
            {IDR},
            creates_video boolean NOT NULL,
            revision_allowance smallint CHECK (revision_allowance IS NULL OR revision_allowance BETWEEN 0 AND 10),
            target_video_id uuid,
            CONSTRAINT uq_client_quote_lines_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_quote_lines_position UNIQUE (version_id, position),
            CONSTRAINT fk_client_quote_lines_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.client_quote_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_lines_item_same_unit FOREIGN KEY (rate_card_item_id, business_unit_id)
                REFERENCES app.client_rate_card_items (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_quote_lines_total CHECK (line_total = unit_price * quantity),
            CONSTRAINT ck_client_quote_lines_video CHECK (creates_video = (revision_allowance IS NOT NULL)),
            CONSTRAINT ck_client_quote_lines_kind CHECK ((item_kind = 'PACKAGE') = (unit = 'PER_PACKAGE')),
            CONSTRAINT ck_client_quote_lines_target CHECK (target_video_id IS NULL OR unit = 'PER_REVISION')
        )
        """
    )

    # Every move of a quote, append-only: the channel and date of sending, the client's answer and its proof.
    op.execute(
        f"""
        CREATE TABLE app.client_quote_transitions (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            quote_id uuid NOT NULL,
            version_id uuid,
            from_status varchar(20) CHECK (from_status IN ({QUOTE_STATUSES})),
            to_status varchar(20) NOT NULL CHECK (to_status IN ({QUOTE_STATUSES})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            channel varchar(10) CHECK (channel IN ('WHATSAPP', 'EMAIL', 'LAINNYA')),
            occurred_on date,
            note varchar(1000) CHECK ({_optional("note", 1000)}),
            proof_file_id uuid,
            idempotency_key varchar(100) CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) CHECK (request_fingerprint {SHA256}),
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_client_quote_transitions_idempotency UNIQUE (actor_id, idempotency_key),
            CONSTRAINT fk_client_quote_transitions_quote_same_unit FOREIGN KEY (quote_id, business_unit_id)
                REFERENCES app.client_quotes (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_transitions_version FOREIGN KEY (version_id, quote_id)
                REFERENCES app.client_quote_versions (id, quote_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_quote_transitions_proof_same_unit FOREIGN KEY (proof_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_quote_transitions_key
                CHECK ((idempotency_key IS NULL) = (request_fingerprint IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_quote_transitions_quote ON app.client_quote_transitions (quote_id, created_at)"
    )


def _create_project_tables() -> None:
    # A client project is made when its base quote is accepted (section 5.5). Its stage is derived; only the
    # lifecycle is stored.
    op.execute(
        f"""
        CREATE TABLE app.client_projects (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            code varchar(20) NOT NULL CHECK (code ~ '^PNW-[0-9]{{4}}-[0-9]{{4,6}}$'),
            client_id uuid NOT NULL,
            base_quote_id uuid NOT NULL,
            title varchar(200) NOT NULL CHECK ({_text("title", 1, 200)}),
            delivery_due date NOT NULL,
            {_money("contract_total", positive=True)},
            {IDR},
            lifecycle varchar(10) NOT NULL CHECK (lifecycle IN ('OPEN', 'COMPLETED', 'CANCELLED')),
            completed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            completed_at timestamptz,
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            cancelled_at timestamptz,
            cancel_reason varchar(500) CHECK ({_optional("cancel_reason", 500)}),
            cancel_step_up_at timestamptz,
            cancel_idempotency_key varchar(100) CHECK (cancel_idempotency_key {IDEMPOTENCY_KEY}),
            cancel_request_fingerprint char(64) CHECK (cancel_request_fingerprint {SHA256}),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_projects_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_projects_id_client UNIQUE (id, client_id),
            CONSTRAINT uq_client_projects_code UNIQUE (business_unit_id, code),
            CONSTRAINT uq_client_projects_base_quote UNIQUE (base_quote_id),
            CONSTRAINT fk_client_projects_client_same_unit FOREIGN KEY (client_id, business_unit_id)
                REFERENCES app.clients (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_projects_base_quote_same_client FOREIGN KEY (base_quote_id, client_id)
                REFERENCES app.client_quotes (id, client_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_projects_completed CHECK (
                (lifecycle = 'COMPLETED') = (completed_at IS NOT NULL) AND (completed_at IS NULL) = (completed_by IS NULL)
            ),
            CONSTRAINT ck_client_projects_cancelled CHECK (
                (lifecycle = 'CANCELLED') = (cancelled_at IS NOT NULL)
                AND (cancelled_at IS NULL) = (cancelled_by IS NULL)
                AND (cancelled_at IS NULL) = (cancel_reason IS NULL)
                AND (cancelled_at IS NULL) = (cancel_step_up_at IS NULL)
            ),
            -- A cancellation through the API keeps its Idempotency-Key, so a retry gets the same answer.
            CONSTRAINT ck_client_projects_cancel_key CHECK (
                (cancel_idempotency_key IS NULL) = (cancel_request_fingerprint IS NULL)
                AND (cancel_idempotency_key IS NULL OR cancelled_at IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_projects_unit_lifecycle ON app.client_projects "
        "(business_unit_id, lifecycle, delivery_due)"
    )
    # An additional quote belongs to a project of the same client (and so of the same unit).
    op.execute(
        "ALTER TABLE app.client_quotes ADD CONSTRAINT fk_client_quotes_project_same_client "
        "FOREIGN KEY (client_project_id, client_id) REFERENCES app.client_projects (id, client_id) "
        "ON DELETE RESTRICT"
    )

    # One video per video-making unit of a quote line; at most one linked Creative Studio project, of the
    # same unit, never re-linked.
    op.execute(
        f"""
        CREATE TABLE app.client_project_videos (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_project_id uuid NOT NULL,
            sequence smallint NOT NULL CHECK (sequence BETWEEN 1 AND 99),
            code varchar(30) NOT NULL CHECK (code ~ '^PNW-[0-9]{{4}}-[0-9]{{4,6}}-V[0-9]{{2}}$'),
            title varchar(120) NOT NULL CHECK ({_text("title", 1, 120)}),
            source_quote_line_id uuid NOT NULL,
            base_revision_allowance smallint NOT NULL CHECK (base_revision_allowance BETWEEN 0 AND 10),
            creative_project_id uuid,
            linked_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            linked_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_project_videos_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_project_videos_id_project UNIQUE (id, client_project_id),
            CONSTRAINT uq_client_project_videos_sequence UNIQUE (client_project_id, sequence),
            CONSTRAINT uq_client_project_videos_code UNIQUE (business_unit_id, code),
            CONSTRAINT uq_client_project_videos_creative_project UNIQUE (creative_project_id),
            CONSTRAINT fk_client_project_videos_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_project_videos_line_same_unit FOREIGN KEY (source_quote_line_id, business_unit_id)
                REFERENCES app.client_quote_lines (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_project_videos_studio_same_unit FOREIGN KEY (creative_project_id, business_unit_id)
                REFERENCES app.creative_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_project_videos_linked CHECK (
                (creative_project_id IS NULL) = (linked_at IS NULL) AND (linked_at IS NULL) = (linked_by IS NULL)
            )
        )
        """
    )
    op.execute(
        "ALTER TABLE app.client_quote_lines ADD CONSTRAINT fk_client_quote_lines_target_video_same_unit "
        "FOREIGN KEY (target_video_id, business_unit_id) "
        "REFERENCES app.client_project_videos (id, business_unit_id) ON DELETE RESTRICT"
    )

    op.execute(
        f"""
        CREATE TABLE app.client_project_milestones (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_project_id uuid NOT NULL,
            title varchar(120) NOT NULL CHECK ({_text("title", 1, 120)}),
            due_on date NOT NULL,
            done_at timestamptz,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT fk_client_project_milestones_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_project_milestones_project ON app.client_project_milestones "
        "(client_project_id, due_on)"
    )

    # Owner overrides (section 5.10): one video, one occurrence (consumed_at is set once).
    op.execute(
        f"""
        CREATE TABLE app.client_overrides (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_project_id uuid NOT NULL,
            client_video_id uuid NOT NULL,
            kind varchar(30) NOT NULL CHECK (kind IN ({OVERRIDE_KINDS})),
            reason varchar(500) NOT NULL CHECK ({_text("reason", 1, 500)}),
            granted_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            granted_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL,
            consumed_at timestamptz,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            CONSTRAINT uq_client_overrides_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_overrides_idempotency UNIQUE (granted_by, idempotency_key),
            CONSTRAINT fk_client_overrides_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_overrides_video_of_project FOREIGN KEY (client_video_id, client_project_id)
                REFERENCES app.client_project_videos (id, client_project_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_overrides_consumed CHECK (consumed_at IS NULL OR consumed_at >= granted_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_overrides_open ON app.client_overrides (client_video_id, kind) "
        "WHERE consumed_at IS NULL"
    )

    # Watermarked 720p previews (section 5.11), one live (queued or ready) per studio version.
    op.execute(
        f"""
        CREATE TABLE app.client_video_previews (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_video_id uuid NOT NULL,
            asset_version_id uuid NOT NULL,
            status varchar(10) NOT NULL CHECK (status IN ('QUEUED', 'READY', 'FAILED')),
            storage_key varchar(200) CHECK (storage_key IS NULL OR length(storage_key) BETWEEN 1 AND 200),
            sha256 char(64) CHECK (sha256 {SHA256}),
            size_bytes bigint CHECK (size_bytes IS NULL OR size_bytes > 0),
            error_code varchar(60) CHECK (error_code IS NULL OR error_code {CODE}),
            requested_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_client_video_previews_storage_key UNIQUE (storage_key),
            CONSTRAINT fk_client_video_previews_video_same_unit FOREIGN KEY (client_video_id, business_unit_id)
                REFERENCES app.client_project_videos (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_video_previews_version_same_unit FOREIGN KEY (asset_version_id, business_unit_id)
                REFERENCES app.asset_versions (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_video_previews_ready CHECK (
                (status = 'READY') = (storage_key IS NOT NULL)
                AND (storage_key IS NULL) = (sha256 IS NULL)
                AND (sha256 IS NULL) = (size_bytes IS NULL)
            ),
            CONSTRAINT ck_client_video_previews_failed CHECK ((status = 'FAILED') = (error_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_client_video_previews_one_live ON app.client_video_previews (asset_version_id) "
        "WHERE status IN ('QUEUED', 'READY')"
    )
    op.execute(
        "CREATE INDEX ix_client_video_previews_video ON app.client_video_previews (client_video_id, created_at DESC)"
    )


def _create_money_tables() -> None:
    # Invoices (section 5.7): amount from the accepted version, never typed; paid/partly paid is derived from
    # verified payments. One invoice of a kind per quote that is not VOID.
    op.execute(
        f"""
        CREATE TABLE app.client_invoices (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            number varchar(20) NOT NULL CHECK (number {_number("INV")}),
            kind varchar(12) NOT NULL CHECK (kind IN ('DP', 'FINAL', 'ADDITIONAL')),
            client_project_id uuid NOT NULL,
            quote_id uuid NOT NULL,
            quote_version_id uuid NOT NULL,
            {_money("amount", positive=True)},
            {IDR},
            issued_on date NOT NULL,
            due_on date NOT NULL,
            state varchar(10) NOT NULL CHECK (state IN ('ISSUED', 'VOID', 'CLOSED')),
            profile_id uuid NOT NULL,
            pdf_file_id uuid NOT NULL,
            issued_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            issued_at timestamptz NOT NULL,
            voided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            voided_at timestamptz,
            void_reason varchar(500) CHECK ({_optional("void_reason", 500)}),
            void_step_up_at timestamptz,
            closed_at timestamptz,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_invoices_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_invoices_number UNIQUE (business_unit_id, number),
            CONSTRAINT uq_client_invoices_idempotency UNIQUE (issued_by, idempotency_key),
            CONSTRAINT fk_client_invoices_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_invoices_quote_same_unit FOREIGN KEY (quote_id, business_unit_id)
                REFERENCES app.client_quotes (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_invoices_version_of_quote FOREIGN KEY (quote_version_id, quote_id)
                REFERENCES app.client_quote_versions (id, quote_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_invoices_profile_same_unit FOREIGN KEY (profile_id, business_unit_id)
                REFERENCES app.client_document_profiles (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_invoices_pdf_same_unit FOREIGN KEY (pdf_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_invoices_due CHECK (due_on BETWEEN issued_on AND issued_on + 30),
            CONSTRAINT ck_client_invoices_voided CHECK (
                (state = 'VOID') = (voided_at IS NOT NULL)
                AND (voided_at IS NULL) = (voided_by IS NULL)
                AND (voided_at IS NULL) = (void_reason IS NULL)
                AND (voided_at IS NULL) = (void_step_up_at IS NULL)
            ),
            CONSTRAINT ck_client_invoices_closed CHECK ((state = 'CLOSED') = (closed_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_client_invoices_one_per_kind ON app.client_invoices (quote_id, kind) "
        "WHERE state <> 'VOID'"
    )
    op.execute(
        "CREATE INDEX ix_client_invoices_project ON app.client_invoices (client_project_id, issued_at)"
    )
    op.execute(
        "CREATE INDEX ix_client_invoices_unit_due ON app.client_invoices (business_unit_id, due_on) "
        "WHERE state = 'ISSUED'"
    )

    # Payments (section 5.8): cash received and PPh 23 withheld by the client, kept apart; recorded by one
    # person, verified (step-up, bank reference) by another; never edited: reversed and recorded again.
    op.execute(
        f"""
        CREATE TABLE app.client_payments (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            invoice_id uuid NOT NULL,
            {_money("cash_amount")},
            {_money("withholding_amount")},
            {IDR},
            received_on date NOT NULL,
            method varchar(15) NOT NULL CHECK (method IN ('BANK_TRANSFER', 'CASH', 'LAINNYA')),
            note varchar(1000) CHECK ({_optional("note", 1000)}),
            payment_proof_file_id uuid,
            withholding_ref varchar(100) CHECK ({_optional("withholding_ref", 100)}),
            withholding_proof_file_id uuid,
            withholding_ref_added_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            withholding_ref_added_at timestamptz,
            status varchar(25) NOT NULL CHECK (status IN ({PAYMENT_STATUSES})),
            recorded_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            recorded_at timestamptz NOT NULL,
            verified_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            verified_at timestamptz,
            verify_step_up_at timestamptz,
            bank_reference varchar(100) CHECK ({_optional("bank_reference", 100)}),
            duplicate_reference_acknowledged boolean NOT NULL DEFAULT false,
            rejected_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            rejected_at timestamptz,
            reject_reason varchar(500) CHECK ({_optional("reject_reason", 500)}),
            reversed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            reversed_at timestamptz,
            reverse_reason varchar(500) CHECK ({_optional("reverse_reason", 500)}),
            reverse_step_up_at timestamptz,
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_payments_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_payments_idempotency UNIQUE (recorded_by, idempotency_key),
            CONSTRAINT fk_client_payments_invoice_same_unit FOREIGN KEY (invoice_id, business_unit_id)
                REFERENCES app.client_invoices (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_payments_proof_same_unit FOREIGN KEY (payment_proof_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_payments_withholding_proof_same_unit
                FOREIGN KEY (withholding_proof_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_payments_applied CHECK (cash_amount + withholding_amount > 0),
            CONSTRAINT ck_client_payments_withholding CHECK (
                withholding_amount > 0 OR (withholding_ref IS NULL AND withholding_proof_file_id IS NULL)
            ),
            CONSTRAINT ck_client_payments_withholding_added CHECK (
                (withholding_ref_added_at IS NULL) = (withholding_ref_added_by IS NULL)
                AND (withholding_ref_added_at IS NULL OR withholding_ref IS NOT NULL)
            ),
            CONSTRAINT ck_client_payments_verified CHECK (
                (status IN ('VERIFIED', 'REVERSED')) = (verified_at IS NOT NULL)
                AND (verified_at IS NULL) = (verified_by IS NULL)
                AND (verified_at IS NULL) = (verify_step_up_at IS NULL)
                AND (verified_at IS NULL) = (bank_reference IS NULL)
            ),
            CONSTRAINT ck_client_payments_rejected CHECK (
                (status = 'REJECTED') = (rejected_at IS NOT NULL)
                AND (rejected_at IS NULL) = (rejected_by IS NULL)
                AND (rejected_at IS NULL) = (reject_reason IS NULL)
            ),
            CONSTRAINT ck_client_payments_reversed CHECK (
                (status = 'REVERSED') = (reversed_at IS NOT NULL)
                AND (reversed_at IS NULL) = (reversed_by IS NULL)
                AND (reversed_at IS NULL) = (reverse_reason IS NULL)
                AND (reversed_at IS NULL) = (reverse_step_up_at IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_client_payments_invoice ON app.client_payments (invoice_id, status)")
    op.execute(
        "CREATE INDEX ix_client_payments_bank_reference ON app.client_payments (business_unit_id, bank_reference) "
        "WHERE status = 'VERIFIED'"
    )
    op.execute(
        "CREATE INDEX ix_client_payments_unit_status ON app.client_payments (business_unit_id, status, recorded_at)"
    )
    _create_transitions("client_payment_transitions", "payment_id", "client_payments", PAYMENT_STATUSES, 25)

    # One receipt per payment with cash (section 5.12); a reversed payment's receipt becomes VOID and keeps its
    # number.
    op.execute(
        f"""
        CREATE TABLE app.client_receipts (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            number varchar(20) NOT NULL CHECK (number {_number("KWT")}),
            payment_id uuid NOT NULL,
            {_money("amount", positive=True)},
            {IDR},
            issued_on date NOT NULL,
            status varchar(10) NOT NULL CHECK (status IN ('ISSUED', 'VOID')),
            pdf_file_id uuid NOT NULL,
            issued_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            issued_at timestamptz NOT NULL,
            voided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            voided_at timestamptz,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_client_receipts_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_receipts_number UNIQUE (business_unit_id, number),
            CONSTRAINT uq_client_receipts_payment UNIQUE (payment_id),
            CONSTRAINT fk_client_receipts_payment_same_unit FOREIGN KEY (payment_id, business_unit_id)
                REFERENCES app.client_payments (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_receipts_pdf_same_unit FOREIGN KEY (pdf_file_id, business_unit_id)
                REFERENCES app.client_document_files (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_receipts_voided CHECK (
                (status = 'VOID') = (voided_at IS NOT NULL) AND (voided_at IS NULL) = (voided_by IS NULL)
            )
        )
        """
    )

    # Refunds of a cancelled project (section 5.13): requested by Finance, approved by the Owner (step-up)
    # before the manual transfer, completed with the bank reference.
    op.execute(
        f"""
        CREATE TABLE app.client_refunds (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_project_id uuid NOT NULL,
            {_money("amount", positive=True)},
            {IDR},
            reason varchar(500) NOT NULL CHECK ({_text("reason", 1, 500)}),
            status varchar(10) NOT NULL CHECK (status IN ({REFUND_STATUSES})),
            requested_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            requested_at timestamptz NOT NULL,
            decided_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            decided_at timestamptz,
            step_up_at timestamptz,
            reject_reason varchar(500) CHECK ({_optional("reject_reason", 500)}),
            completed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            completed_at timestamptz,
            paid_on date,
            bank_reference varchar(100) CHECK ({_optional("bank_reference", 100)}),
            cancelled_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            cancelled_at timestamptz,
            cancel_reason varchar(500) CHECK ({_optional("cancel_reason", 500)}),
            idempotency_key varchar(100) NOT NULL CHECK (idempotency_key {IDEMPOTENCY_KEY}),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint {SHA256}),
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_client_refunds_id_business_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_client_refunds_idempotency UNIQUE (requested_by, idempotency_key),
            CONSTRAINT fk_client_refunds_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_refunds_decided CHECK (
                (status <> 'REQUESTED') = (decided_at IS NOT NULL)
                AND (decided_at IS NULL) = (decided_by IS NULL)
                AND (decided_at IS NULL) = (step_up_at IS NULL)
                AND (status = 'REJECTED') = (reject_reason IS NOT NULL)
            ),
            CONSTRAINT ck_client_refunds_completed CHECK (
                (status = 'COMPLETED') = (completed_at IS NOT NULL)
                AND (completed_at IS NULL) = (completed_by IS NULL)
                AND (completed_at IS NULL) = (paid_on IS NULL)
                AND (completed_at IS NULL) = (bank_reference IS NULL)
            ),
            CONSTRAINT ck_client_refunds_cancelled CHECK (
                (status = 'CANCELLED') = (cancelled_at IS NOT NULL)
                AND (cancelled_at IS NULL) = (cancelled_by IS NULL)
                AND (cancelled_at IS NULL) = (cancel_reason IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_client_refunds_project ON app.client_refunds (client_project_id, status)")
    _create_transitions("client_refund_transitions", "refund_id", "client_refunds", REFUND_STATUSES, 10)

    # Gap-free numbers per unit, kind and Jakarta calendar year: incremented in the document's transaction.
    op.execute(
        """
        CREATE TABLE app.document_counters (
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(3) NOT NULL CHECK (kind IN ('PNW', 'INV', 'KWT')),
            year smallint NOT NULL CHECK (year BETWEEN 2000 AND 9999),
            last_value integer NOT NULL CHECK (last_value BETWEEN 1 AND 999999),
            PRIMARY KEY (business_unit_id, kind, year)
        )
        """
    )


def _create_transitions(table: str, column: str, parent: str, statuses: str, width: int) -> None:
    """An append-only history of a parent's status moves."""
    op.execute(
        f"""
        CREATE TABLE app.{table} (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            {column} uuid NOT NULL,
            from_status varchar({width}) CHECK (from_status IN ({statuses})),
            to_status varchar({width}) NOT NULL CHECK (to_status IN ({statuses})),
            actor_id uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            note varchar(500) CHECK ({_optional("note", 500)}),
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_{table}_parent_same_unit FOREIGN KEY ({column}, business_unit_id)
                REFERENCES app.{parent} (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(f"CREATE INDEX ix_{table}_parent ON app.{table} ({column}, created_at)")


def _create_agent_tables() -> None:
    # Agent drafts (section 10): an intake draft or a client message draft, by one run, for the client or
    # client project its task is linked to. Never an amount: the services refuse them before the insert.
    op.execute(
        f"""
        CREATE TABLE app.client_agent_drafts (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(10) NOT NULL CHECK (kind IN ('INTAKE', 'MESSAGE')),
            message_kind varchar(20) CHECK (message_kind IN ({MESSAGE_KINDS})),
            client_id uuid,
            client_project_id uuid,
            task_id uuid NOT NULL,
            created_by_run_id uuid NOT NULL,
            content jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object' AND length(content::text) <= 20000),
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_client_agent_drafts_client_same_unit FOREIGN KEY (client_id, business_unit_id)
                REFERENCES app.clients (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_agent_drafts_project_same_unit FOREIGN KEY (client_project_id, business_unit_id)
                REFERENCES app.client_projects (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_agent_drafts_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_agent_drafts_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id)
                REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_client_agent_drafts_subject CHECK (client_id IS NOT NULL OR client_project_id IS NOT NULL),
            CONSTRAINT ck_client_agent_drafts_message CHECK ((kind = 'MESSAGE') = (message_kind IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_client_agent_drafts_task ON app.client_agent_drafts (task_id, created_at DESC)"
    )

    # A task is linked to at most one client, and optionally one of that client's projects.
    op.execute(
        """
        CREATE TABLE app.client_task_links (
            task_id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            client_id uuid NOT NULL,
            client_project_id uuid,
            linked_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            linked_at timestamptz NOT NULL,
            CONSTRAINT fk_client_task_links_task_same_unit FOREIGN KEY (task_id, business_unit_id)
                REFERENCES app.tasks (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_task_links_client_same_unit FOREIGN KEY (client_id, business_unit_id)
                REFERENCES app.clients (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_client_task_links_project_same_client FOREIGN KEY (client_project_id, client_id)
                REFERENCES app.client_projects (id, client_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute("CREATE INDEX ix_client_task_links_client ON app.client_task_links (client_id)")
    op.execute(
        "CREATE INDEX ix_client_task_links_project ON app.client_task_links (client_project_id) "
        "WHERE client_project_id IS NOT NULL"
    )


def _alter_phase2_tables() -> None:
    # Only client-requested review rounds count against a linked video's allowance (section 5.6); NULL for
    # rows written before Phase 4 and for studio projects not linked to a client video.
    op.execute("ALTER TABLE app.review_decisions ADD COLUMN client_requested boolean")
    op.execute("ALTER TABLE app.project_reopenings ADD COLUMN client_requested boolean")
    # A delivery link made under an Owner override (section 5.9): its redeem skips the payment gate.
    op.execute("ALTER TABLE app.delivery_links ADD COLUMN client_override_id uuid")
    op.execute(
        "ALTER TABLE app.delivery_links ADD CONSTRAINT uq_delivery_links_client_override UNIQUE (client_override_id)"
    )
    op.execute(
        "ALTER TABLE app.delivery_links ADD CONSTRAINT fk_delivery_links_client_override_same_unit "
        "FOREIGN KEY (client_override_id, business_unit_id) "
        "REFERENCES app.client_overrides (id, business_unit_id) ON DELETE RESTRICT"
    )
    # Cancelling a client project revokes the active links of its videos (section 5.13), with its own reason.
    op.execute("ALTER TABLE app.delivery_links DROP CONSTRAINT delivery_links_revoke_reason_check")
    op.execute(
        "ALTER TABLE app.delivery_links ADD CONSTRAINT delivery_links_revoke_reason_check "
        f"CHECK (revoke_reason IN ({REVOKE_REASONS}))"
    )
    # Two media jobs: scan an uploaded proof, render a watermarked preview. Both name a target and a unit.
    op.execute("ALTER TABLE app.media_jobs DROP CONSTRAINT media_jobs_kind_check")
    op.execute(
        f"ALTER TABLE app.media_jobs ADD CONSTRAINT media_jobs_kind_check CHECK (kind IN ({MEDIA_JOB_KINDS}))"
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


def _create_guards() -> None:
    """Who may change what is the grants' job; these triggers hold which changes are legal. Superusers
    (operators) are held on amounts and on submitted quote content, and not on status moves."""
    op.execute(
        """
        CREATE FUNCTION app.client_changed_columns(old_row jsonb, new_row jsonb) RETURNS text[]
            LANGUAGE sql IMMUTABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT coalesce(array_agg(n.key ORDER BY n.key), '{}'::text[])
            FROM jsonb_each(new_row) AS n(key, value)
            WHERE n.value IS DISTINCT FROM old_row -> n.key
        $$
        """
    )
    changed = "app.client_changed_columns(to_jsonb(OLD), to_jsonb(NEW))"

    # Rate cards and document profiles: a draft changes and may be activated; an active version only retires.
    _guard(
        "guard_client_settings_update",
        f"""
            IF superuser OR OLD.status = 'DRAFT' AND NEW.status IN ('DRAFT', 'ACTIVE') THEN
                RETURN NEW;
            END IF;
            IF OLD.status = 'ACTIVE' AND NEW.status = 'RETIRED'
                AND {changed} <@ ARRAY['status', 'retired_at', 'updated_at', 'version'] THEN
                RETURN NEW;
            END IF;
            {_refuse("an activated version does not change")}
        """,
    )
    _guard(
        "guard_client_rate_card_item_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                card := OLD.rate_card_id;
            ELSE
                card := NEW.rate_card_id;
            END IF;
            IF NOT superuser AND ((SELECT status FROM app.client_rate_cards WHERE id = card) IS DISTINCT FROM 'DRAFT'
                OR (TG_OP = 'UPDATE' AND NEW.rate_card_id IS DISTINCT FROM OLD.rate_card_id)) THEN
                {_refuse("only the items of a draft rate card change")}
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        """,
        declare="card uuid;",
    )
    _guard(
        "guard_client_quote_update",
        f"""
            IF OLD.number IS NOT NULL AND NEW.number IS DISTINCT FROM OLD.number THEN
                {_refuse("a quote number is given once")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status, NEW.status) IN (
                ('DRAFT', 'PENDING_APPROVAL'), ('DRAFT', 'WITHDRAWN'),
                ('PENDING_APPROVAL', 'APPROVED'), ('PENDING_APPROVAL', 'REJECTED'),
                ('PENDING_APPROVAL', 'WITHDRAWN'), ('PENDING_APPROVAL', 'DRAFT'),
                ('APPROVED', 'SENT'), ('APPROVED', 'WITHDRAWN'), ('APPROVED', 'DRAFT'),
                ('SENT', 'ACCEPTED'), ('SENT', 'DECLINED'), ('SENT', 'DRAFT'),
                ('REJECTED', 'DRAFT'), ('DECLINED', 'DRAFT')
            ) THEN
                RETURN NEW;
            END IF;
            {_refuse("a quote does not move from % to %", "OLD.status", "NEW.status")}
        """,
    )
    # A submitted version is what was approved and sent: only its state, approval and PDF are written once.
    _guard(
        "guard_client_quote_version_update",
        f"""
            IF OLD.submitted_at IS NULL THEN
                IF OLD.state = 'SUPERSEDED' AND NEW.state = 'CURRENT' THEN
                    {_refuse("a superseded version does not come back")}
                END IF;
                RETURN NEW;
            END IF;
            IF NOT {changed} <@ ARRAY['state', 'approved_by', 'approved_at', 'step_up_at', 'pdf_file_id',
                                      'updated_at']
                OR (OLD.state = 'SUPERSEDED' AND NEW.state = 'CURRENT')
                OR (OLD.approved_at IS NOT NULL AND (NEW.approved_by, NEW.approved_at, NEW.step_up_at)
                    IS DISTINCT FROM (OLD.approved_by, OLD.approved_at, OLD.step_up_at))
                OR (OLD.pdf_file_id IS NOT NULL AND NEW.pdf_file_id IS DISTINCT FROM OLD.pdf_file_id) THEN
                {_refuse("a submitted quote version does not change")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_client_quote_line_change",
        f"""
            IF TG_OP <> 'INSERT' AND (SELECT submitted_at FROM app.client_quote_versions WHERE id = OLD.version_id)
                IS NOT NULL THEN
                {_refuse("the lines of a submitted quote version do not change")}
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            IF (SELECT submitted_at FROM app.client_quote_versions WHERE id = NEW.version_id) IS NOT NULL THEN
                {_refuse("the lines of a submitted quote version do not change")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_client_project_update",
        f"""
            IF NEW.contract_total IS DISTINCT FROM OLD.contract_total THEN
                {_refuse("a contract total does not change")}
            END IF;
            IF superuser OR NEW.lifecycle = OLD.lifecycle
                OR (OLD.lifecycle = 'OPEN' AND NEW.lifecycle IN ('COMPLETED', 'CANCELLED')) THEN
                RETURN NEW;
            END IF;
            {_refuse("a client project is completed or cancelled once")}
        """,
    )
    _guard(
        "guard_client_video_update",
        f"""
            IF superuser OR OLD.creative_project_id IS NULL
                OR (NEW.creative_project_id, NEW.linked_by, NEW.linked_at)
                    IS NOT DISTINCT FROM (OLD.creative_project_id, OLD.linked_by, OLD.linked_at) THEN
                RETURN NEW;
            END IF;
            {_refuse("a linked video stays linked to its studio project")}
        """,
    )
    _guard(
        "guard_client_override_update",
        f"""
            IF superuser OR OLD.consumed_at IS NULL OR NEW.consumed_at IS NOT DISTINCT FROM OLD.consumed_at THEN
                RETURN NEW;
            END IF;
            {_refuse("an override is consumed once")}
        """,
    )
    _guard(
        "guard_client_preview_update",
        f"""
            IF superuser OR (OLD.status = 'QUEUED' AND NEW.status IN ('QUEUED', 'READY', 'FAILED')) THEN
                RETURN NEW;
            END IF;
            {_refuse("a finished preview does not change")}
        """,
    )
    _guard(
        "guard_client_document_file_update",
        f"""
            IF superuser OR (OLD.scan_status = 'SCANNING'
                AND {changed} <@ ARRAY['scan_status', 'scanned_at', 'updated_at']) THEN
                RETURN NEW;
            END IF;
            {_refuse("a scanned document does not change")}
        """,
    )
    # A generated PDF is stored once, exactly as its file row describes it, and never rewritten.
    _guard(
        "guard_client_document_content_change",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a stored document does not change")}
            END IF;
            SELECT purpose, sha256, size_bytes INTO described FROM app.client_document_files WHERE id = NEW.file_id;
            IF NOT FOUND OR described.purpose NOT IN ({PDF_PURPOSES})
                OR described.size_bytes <> octet_length(NEW.content)
                OR described.sha256 <> encode(sha256(NEW.content), 'hex') THEN
                {_refuse("the content does not match its document file")}
            END IF;
            RETURN NEW;
        """,
        declare="described record;",
    )
    # A proof's bytes are staged once, exactly as its file row describes them, while the file is SCANNING;
    # the media worker deletes them after the scan (DELETE is its grant alone).
    _guard(
        "guard_client_document_upload_change",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a staged upload does not change")}
            END IF;
            SELECT purpose, sha256, size_bytes, scan_status INTO described
                FROM app.client_document_files WHERE id = NEW.file_id;
            IF NOT FOUND OR described.purpose NOT IN ({PROOF_PURPOSES}) OR described.scan_status <> 'SCANNING'
                OR described.size_bytes <> octet_length(NEW.content)
                OR described.sha256 <> encode(sha256(NEW.content), 'hex') THEN
                {_refuse("the content does not match its document file")}
            END IF;
            RETURN NEW;
        """,
        declare="described record;",
    )
    # Money: amounts never change, for anyone; status moves only along the legal transitions.
    _guard(
        "guard_client_invoice_update",
        f"""
            IF {changed} && ARRAY['number', 'kind', 'client_project_id', 'quote_id', 'quote_version_id', 'amount',
                                  'currency_code', 'issued_on', 'due_on', 'profile_id', 'pdf_file_id'] THEN
                {_refuse("an issued invoice keeps its number, amount and dates")}
            END IF;
            IF superuser OR NEW.state = OLD.state OR (OLD.state = 'ISSUED' AND NEW.state IN ('VOID', 'CLOSED')) THEN
                RETURN NEW;
            END IF;
            {_refuse("an invoice is voided or closed once")}
        """,
    )
    _guard(
        "guard_client_payment_update",
        f"""
            IF {changed} && ARRAY['invoice_id', 'cash_amount', 'withholding_amount', 'currency_code'] THEN
                {_refuse("a recorded payment keeps its invoice and amounts")}
            END IF;
            IF superuser THEN
                RETURN NEW;
            END IF;
            IF (OLD.withholding_ref IS NOT NULL AND NEW.withholding_ref IS DISTINCT FROM OLD.withholding_ref)
                OR (OLD.withholding_proof_file_id IS NOT NULL
                    AND NEW.withholding_proof_file_id IS DISTINCT FROM OLD.withholding_proof_file_id) THEN
                {_refuse("a withholding reference is added once")}
            END IF;
            IF NEW.status = OLD.status OR (OLD.status, NEW.status) IN (
                ('PENDING_VERIFICATION', 'VERIFIED'), ('PENDING_VERIFICATION', 'REJECTED'), ('VERIFIED', 'REVERSED')
            ) THEN
                RETURN NEW;
            END IF;
            {_refuse("a payment is verified, rejected or reversed once")}
        """,
    )
    _guard(
        "guard_client_receipt_update",
        f"""
            IF {changed} && ARRAY['number', 'payment_id', 'amount', 'currency_code', 'issued_on', 'pdf_file_id'] THEN
                {_refuse("an issued receipt keeps its number and amount")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status = 'ISSUED' AND NEW.status = 'VOID') THEN
                RETURN NEW;
            END IF;
            {_refuse("a receipt is voided once")}
        """,
    )
    _guard(
        "guard_client_refund_update",
        f"""
            IF {changed} && ARRAY['client_project_id', 'amount', 'currency_code'] THEN
                {_refuse("a requested refund keeps its amount")}
            END IF;
            IF superuser OR NEW.status = OLD.status OR (OLD.status, NEW.status) IN (
                ('REQUESTED', 'APPROVED'), ('REQUESTED', 'REJECTED'), ('APPROVED', 'COMPLETED'), ('APPROVED', 'CANCELLED')
            ) THEN
                RETURN NEW;
            END IF;
            {_refuse("a refund does not move from % to %", "OLD.status", "NEW.status")}
        """,
    )
    _guard(
        "guard_document_counter_update",
        f"""
            IF NEW.last_value > OLD.last_value
                AND (NEW.business_unit_id, NEW.kind, NEW.year) = (OLD.business_unit_id, OLD.kind, OLD.year) THEN
                RETURN NEW;
            END IF;
            {_refuse("a document number is never used twice")}
        """,
    )

    # The transition tables record who moved what when: appended, never changed, by any role.
    _guard("guard_client_history_change", _refuse("status history is appended, never changed"))

    triggers = [
        ("client_rate_cards", "BEFORE UPDATE", "guard_client_settings_update"),
        ("client_document_profiles", "BEFORE UPDATE", "guard_client_settings_update"),
        ("client_rate_card_items", "BEFORE INSERT OR UPDATE OR DELETE", "guard_client_rate_card_item_change"),
        ("client_quotes", "BEFORE UPDATE", "guard_client_quote_update"),
        ("client_quote_versions", "BEFORE UPDATE", "guard_client_quote_version_update"),
        ("client_quote_lines", "BEFORE INSERT OR UPDATE OR DELETE", "guard_client_quote_line_change"),
        ("client_projects", "BEFORE UPDATE", "guard_client_project_update"),
        ("client_project_videos", "BEFORE UPDATE", "guard_client_video_update"),
        ("client_overrides", "BEFORE UPDATE", "guard_client_override_update"),
        ("client_video_previews", "BEFORE UPDATE", "guard_client_preview_update"),
        ("client_document_files", "BEFORE UPDATE", "guard_client_document_file_update"),
        (
            "client_document_contents",
            "BEFORE INSERT OR UPDATE OR DELETE",
            "guard_client_document_content_change",
        ),
        ("client_document_uploads", "BEFORE INSERT OR UPDATE", "guard_client_document_upload_change"),
        ("client_invoices", "BEFORE UPDATE", "guard_client_invoice_update"),
        ("client_payments", "BEFORE UPDATE", "guard_client_payment_update"),
        ("client_receipts", "BEFORE UPDATE", "guard_client_receipt_update"),
        ("client_refunds", "BEFORE UPDATE", "guard_client_refund_update"),
        ("document_counters", "BEFORE UPDATE", "guard_document_counter_update"),
        ("client_quote_transitions", "BEFORE UPDATE OR DELETE", "guard_client_history_change"),
        ("client_payment_transitions", "BEFORE UPDATE OR DELETE", "guard_client_history_change"),
        ("client_refund_transitions", "BEFORE UPDATE OR DELETE", "guard_client_history_change"),
    ]
    for table, timing, function in triggers:
        op.execute(
            f"CREATE TRIGGER trg_{table}_guard {timing} ON app.{table} FOR EACH ROW EXECUTE FUNCTION app.{function}()"
        )


def _create_insert_policies(runtime: str, media: str) -> None:
    """Grants cannot say which values an INSERT writes: these restrictive policies (ANDed with the unit policy)
    hold each role to the rows its commands start with. Decisions (activation, submission, approval, issue,
    verification, scanning, rendering) are later updates through their commands."""
    starts = {
        "client_rate_cards": "status = 'DRAFT' AND activated_at IS NULL",
        "client_document_profiles": "status = 'DRAFT' AND activated_at IS NULL",
        "client_quotes": "status = 'DRAFT' AND number IS NULL",
        "client_quote_versions": (
            "state = 'CURRENT' AND submitted_at IS NULL AND approved_at IS NULL AND pdf_file_id IS NULL"
        ),
        "client_projects": "lifecycle = 'OPEN'",
        "client_project_videos": "creative_project_id IS NULL",
        "client_overrides": "consumed_at IS NULL",
        "client_invoices": "state = 'ISSUED'",
        "client_payments": "status = 'PENDING_VERIFICATION'",
        "client_receipts": "status = 'ISSUED'",
        "client_refunds": "status = 'REQUESTED'",
        "client_document_files": (
            f"(purpose IN ({PROOF_PURPOSES}) AND scan_status = 'SCANNING') "
            f"OR (purpose IN ({PDF_PURPOSES}) AND scan_status = 'CLEAN')"
        ),
    }
    for table, condition in starts.items():
        op.execute(
            f'CREATE POLICY {table}_api_inserts_new ON app.{table} AS RESTRICTIVE FOR INSERT TO "{runtime}" '
            f"WITH CHECK ({condition})"
        )
    queued = "status = 'QUEUED' AND storage_key IS NULL AND error_code IS NULL"
    op.execute(
        "CREATE POLICY client_video_previews_inserts_queued ON app.client_video_previews AS RESTRICTIVE "
        f'FOR INSERT TO "{runtime}", "{media}" WITH CHECK ({queued})'
    )


def _runtime_grants(role: str) -> list[str]:
    """The API: what people do through it. History (versions once submitted, lines, transitions) is insert-only;
    nothing financial is deleted; amounts are never updated (and the guards refuse it even with a grant)."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT, INSERT ON app.clients TO {r}",
        "GRANT UPDATE (display_name, contact_name, phone, email, billing_address, npwp, note, status, archived_by, "
        f"archived_at, updated_at, version) ON app.clients TO {r}",
        f"GRANT SELECT, INSERT ON app.client_document_profiles TO {r}",
        "GRANT UPDATE (status, activated_by, activated_at, step_up_at, retired_at, updated_at, version) "
        f"ON app.client_document_profiles TO {r}",
        f"GRANT SELECT, INSERT ON app.client_rate_cards TO {r}",
        "GRANT UPDATE (max_discount_percent, default_dp_percent, status, activated_by, activated_at, step_up_at, "
        f"retired_at, updated_at, version) ON app.client_rate_cards TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.client_rate_card_items TO {r}",
        f"GRANT SELECT, INSERT ON app.client_document_files TO {r}",
        f"GRANT SELECT, INSERT ON app.client_document_contents TO {r}",
        f"GRANT INSERT ON app.client_document_uploads TO {r}",
        f"GRANT SELECT, INSERT ON app.client_quotes TO {r}",
        f"GRANT UPDATE (number, status, current_version_id, updated_at, version) ON app.client_quotes TO {r}",
        f"GRANT SELECT, INSERT ON app.client_quote_versions TO {r}",
        "GRANT UPDATE (state, rate_card_id, profile_id, title, scope, exclusions, client_note, discount_percent, "
        "dp_percent, delivery_due, valid_until, subtotal, discount_amount, total, dp_amount, final_amount, "
        "tax_amount, payload_hash, submitted_by, submitted_at, approved_by, approved_at, step_up_at, pdf_file_id, "
        f"updated_at) ON app.client_quote_versions TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.client_quote_lines TO {r}",
        f"GRANT SELECT, INSERT ON app.client_quote_transitions TO {r}",
        f"GRANT SELECT, INSERT ON app.client_projects TO {r}",
        "GRANT UPDATE (lifecycle, completed_by, completed_at, cancelled_by, cancelled_at, cancel_reason, "
        "cancel_step_up_at, cancel_idempotency_key, cancel_request_fingerprint, updated_at, version) "
        f"ON app.client_projects TO {r}",
        f"GRANT SELECT, INSERT ON app.client_project_videos TO {r}",
        "GRANT UPDATE (title, creative_project_id, linked_by, linked_at, updated_at, version) "
        f"ON app.client_project_videos TO {r}",
        f"GRANT SELECT, INSERT ON app.client_project_milestones TO {r}",
        f"GRANT UPDATE (title, due_on, done_at, updated_at, version) ON app.client_project_milestones TO {r}",
        f"GRANT SELECT, INSERT ON app.client_overrides TO {r}",
        f"GRANT UPDATE (consumed_at) ON app.client_overrides TO {r}",
        f"GRANT SELECT, INSERT ON app.client_video_previews TO {r}",
        f"GRANT SELECT, INSERT ON app.client_invoices TO {r}",
        "GRANT UPDATE (state, voided_by, voided_at, void_reason, void_step_up_at, closed_at, updated_at, version) "
        f"ON app.client_invoices TO {r}",
        f"GRANT SELECT, INSERT ON app.client_payments TO {r}",
        "GRANT UPDATE (status, withholding_ref, withholding_proof_file_id, withholding_ref_added_by, "
        "withholding_ref_added_at, verified_by, verified_at, verify_step_up_at, bank_reference, "
        "duplicate_reference_acknowledged, rejected_by, rejected_at, reject_reason, reversed_by, reversed_at, "
        f"reverse_reason, reverse_step_up_at, updated_at, version) ON app.client_payments TO {r}",
        f"GRANT SELECT, INSERT ON app.client_payment_transitions TO {r}",
        f"GRANT SELECT, INSERT ON app.client_receipts TO {r}",
        f"GRANT UPDATE (status, voided_by, voided_at, updated_at) ON app.client_receipts TO {r}",
        f"GRANT SELECT, INSERT ON app.client_refunds TO {r}",
        "GRANT UPDATE (status, decided_by, decided_at, step_up_at, reject_reason, completed_by, completed_at, "
        f"paid_on, bank_reference, cancelled_by, cancelled_at, cancel_reason, updated_at, version) "
        f"ON app.client_refunds TO {r}",
        f"GRANT SELECT, INSERT ON app.client_refund_transitions TO {r}",
        f"GRANT SELECT, INSERT ON app.document_counters TO {r}",
        f"GRANT UPDATE (last_value) ON app.document_counters TO {r}",
        f"GRANT SELECT ON app.client_agent_drafts TO {r}",
        f"GRANT SELECT, INSERT, DELETE ON app.client_task_links TO {r}",
    ]


def _media_grants(role: str) -> list[str]:
    """The media worker: scan uploaded proofs (read and delete their staged bytes, record the verdict); queue
    (on a new render of a linked studio project) and render previews. No client, contact, quote or money
    table."""
    r = f'"{role}"'
    return [
        "GRANT SELECT (id, business_unit_id, purpose, storage_key, mime_type, sha256, size_bytes, scan_status, "
        f"created_at) ON app.client_document_files TO {r}",
        f"GRANT UPDATE (scan_status, scanned_at, updated_at) ON app.client_document_files TO {r}",
        f"GRANT SELECT, DELETE ON app.client_document_uploads TO {r}",
        f"GRANT SELECT (id, business_unit_id, client_project_id, code, creative_project_id) "
        f"ON app.client_project_videos TO {r}",
        f"GRANT SELECT, INSERT ON app.client_video_previews TO {r}",
        "GRANT UPDATE (status, storage_key, sha256, size_bytes, error_code, updated_at) "
        f"ON app.client_video_previews TO {r}",
    ]


def _agent_worker_grants(role: str) -> list[str]:
    """The agent worker's client drafting tools (section 10): the run snapshot (client display name, project and
    quote titles, scope, deadline, videos, rate card codes and names) and inserting drafts of its run. No
    contact, bank account, proof or amount."""
    r = f'"{role}"'
    return [
        f"GRANT SELECT (id, business_unit_id, display_name, status) ON app.clients TO {r}",
        "GRANT SELECT (id, business_unit_id, code, client_id, base_quote_id, title, delivery_due, lifecycle) "
        f"ON app.client_projects TO {r}",
        "GRANT SELECT (id, business_unit_id, kind, client_id, client_project_id, status, current_version_id) "
        f"ON app.client_quotes TO {r}",
        "GRANT SELECT (id, business_unit_id, quote_id, version_no, state, title, scope, delivery_due) "
        f"ON app.client_quote_versions TO {r}",
        "GRANT SELECT (id, business_unit_id, client_project_id, sequence, code, title, base_revision_allowance, "
        f"creative_project_id) ON app.client_project_videos TO {r}",
        f"GRANT SELECT (id, business_unit_id, status) ON app.client_rate_cards TO {r}",
        "GRANT SELECT (id, business_unit_id, rate_card_id, position, code, kind, name, creates_video) "
        f"ON app.client_rate_card_items TO {r}",
        f"GRANT SELECT ON app.client_task_links TO {r}",
        f"GRANT INSERT ON app.client_agent_drafts TO {r}",
    ]


def downgrade() -> None:
    op.execute("DELETE FROM app.media_jobs WHERE kind NOT IN (" + OLD_MEDIA_JOB_KINDS + ")")
    op.execute("ALTER TABLE app.media_jobs DROP CONSTRAINT media_jobs_kind_check")
    op.execute(
        f"ALTER TABLE app.media_jobs ADD CONSTRAINT media_jobs_kind_check CHECK (kind IN ({OLD_MEDIA_JOB_KINDS}))"
    )
    op.execute(
        "UPDATE app.delivery_links SET revoke_reason = 'MANUAL' WHERE revoke_reason = 'PROJECT_CANCELLED'"
    )
    op.execute("ALTER TABLE app.delivery_links DROP CONSTRAINT delivery_links_revoke_reason_check")
    op.execute(
        "ALTER TABLE app.delivery_links ADD CONSTRAINT delivery_links_revoke_reason_check "
        f"CHECK (revoke_reason IN ({OLD_REVOKE_REASONS}))"
    )
    op.execute(
        "ALTER TABLE app.delivery_links DROP CONSTRAINT IF EXISTS fk_delivery_links_client_override_same_unit"
    )
    op.execute("ALTER TABLE app.delivery_links DROP CONSTRAINT IF EXISTS uq_delivery_links_client_override")
    op.execute("ALTER TABLE app.delivery_links DROP COLUMN IF EXISTS client_override_id")
    op.execute("ALTER TABLE app.project_reopenings DROP COLUMN IF EXISTS client_requested")
    op.execute("ALTER TABLE app.review_decisions DROP COLUMN IF EXISTS client_requested")
    op.execute(
        "DROP TABLE IF EXISTS " + ", ".join(f"app.{table}" for table in reversed(UNIT_TABLES)) + " CASCADE"
    )
    for function in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS app.{function}")
