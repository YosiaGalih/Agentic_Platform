"""The Knowledge Base: documents in versions, approved by another person, cut into what is searched
(docs/phase-9/DESIGN.md section 6; plan docs/phase-9/IMPLEMENTATION_PLAN.md, milestone 2).

* ``knowledge_documents``: of a unit, or of all of them (``business_unit_id`` is null, "Semua unit"). Every unit reads
  what is approved for all; only a session that sees every active unit writes it and sees its drafts. A document is
  taken out of use once, and for good.
* ``knowledge_versions``: draft → waiting → approved, or back to a draft with a reason, or put away. The text changes
  only as a draft. ``writers`` is everybody who wrote in it, kept by the guard. Approving is for somebody else than
  them and who sent it in; the Owner's own is said to be so.
  Which version is in force is not stored: the highest approved one whose day has come. ``revision`` counts the
  steps of the document over all of its versions, so that what somebody read is never mistaken for another text.
* ``knowledge_sections``: what is searched and shown to the AI, cut from the text while it waits for the approval. The
  words come from the text itself, and none is added or changed afterwards.
* Only the API reaches them. A run of the agent remembers the passages it was shown.
* ``notifications`` learns ``KNOWLEDGE_UPDATE``.

Revision ID: 0017_knowledge
Revises: 0016_receipt_voids
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while nobody wrote a document, and refuses otherwise. In staging/production do not
downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0017_knowledge"
down_revision: str | None = "0016_receipt_voids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
OF_THE_COMPANY = "(business_unit_id IS NULL AND (SELECT app.sees_every_unit()))"
SOMEBODY = "(SELECT cardinality(app.current_business_unit_ids()) > 0)"
WRITTEN = f"{IN_UNIT} OR {OF_THE_COMPANY}"
READ = f"{IN_UNIT} OR (business_unit_id IS NULL AND {SOMEBODY})"
READ_VERSION = f"{WRITTEN} OR (business_unit_id IS NULL AND status = 'APPROVED' AND {SOMEBODY})"
UNIT = "business_unit_id uuid REFERENCES app.business_units (id) ON DELETE RESTRICT"  # null: every unit
PERSON = "uuid REFERENCES app.users (id) ON DELETE RESTRICT"
KINDS = "'SOP', 'MEREK', 'PRODUK', 'EKSPOR_VIDEO', 'MARKETPLACE', 'LAYANAN'"
TITLE_MAX = 120
BODY_MAX = 20_000
SECTION_MAX = 1_200  # app/domains/knowledge/text.py says the same
VERSION_MOVES = (
    "title",
    "body",
    "source",
    "effective_from",
    "written_by",
    "written_at",
    "status",
    "submitted_by",
    "submitted_at",
    "returned_by",
    "returned_at",
    "returned_reason",
    "decided_by",
    "decided_at",
    "step_up_at",
    "own_request",
    "revision",
)
DOCUMENT_MOVES = ("retired_by", "retired_at", "retired_reason")
OLD_NOTIFICATION_KINDS = (
    "'APPROVAL_REQUESTED','APPROVAL_DECIDED','RUN_COMPLETED','RUN_FAILED','ASSET_READY','ASSET_REJECTED',"
    "'ASSET_QUARANTINED','RENDER_SUCCEEDED','RENDER_FAILED','AUTOMATION_RESULT','AUTOMATION_SUSPENDED',"
    "'INSIGHTS_DAILY','BUDGET_WARNING','VIDEO_READY','VIDEO_FAILED','PUBLICATION_UPDATE'"
)
TABLES = ("knowledge_sections", "knowledge_versions", "knowledge_documents")


def _guard(name: str, table: str, body: str, *, declare: str = "") -> None:
    op.execute(
        f"""
        CREATE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        {declare}BEGIN
            {body}
        END;
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE OR DELETE ON app.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION app.{name}()"
    )


def _refuse(message: str, state: str = "insufficient_privilege") -> str:
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = '{state}';"


def _set_notification_kinds(kinds: str) -> None:
    op.execute(
        "ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check, "
        f"ADD CONSTRAINT notifications_kind_check CHECK (kind IN ({kinds}))"
    )


def _create_tables() -> None:
    op.execute(
        f"""
        CREATE TABLE app.knowledge_documents (
            id uuid PRIMARY KEY,
            {UNIT},
            kind varchar(12) NOT NULL CHECK (kind IN ({KINDS})),
            created_by {PERSON} NOT NULL,
            created_at timestamptz NOT NULL,
            retired_by {PERSON},
            retired_at timestamptz,
            retired_reason varchar(300) CHECK (length(btrim(retired_reason)) > 0),
            CONSTRAINT ck_knowledge_documents_retired
                CHECK (num_nonnulls(retired_by, retired_at, retired_reason) IN (0, 3))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_knowledge_documents_unit ON app.knowledge_documents (business_unit_id, created_at)"
    )
    op.execute(
        f"""
        CREATE TABLE app.knowledge_versions (
            id uuid PRIMARY KEY,
            document_id uuid NOT NULL REFERENCES app.knowledge_documents (id) ON DELETE RESTRICT,
            {UNIT},
            version_number integer NOT NULL CHECK (version_number >= 1),
            status varchar(10) NOT NULL CHECK (status IN ('DRAFT', 'WAITING', 'APPROVED', 'DISCARDED')),
            title varchar({TITLE_MAX}) NOT NULL CHECK (length(btrim(title)) > 0),
            body varchar({BODY_MAX}) NOT NULL CHECK (length(btrim(body)) > 0),
            source varchar(200) CHECK (length(btrim(source)) > 0),
            effective_from date NOT NULL,
            written_by {PERSON} NOT NULL,
            written_at timestamptz NOT NULL,
            writers uuid[] NOT NULL,
            submitted_by {PERSON},
            submitted_at timestamptz,
            returned_by {PERSON},
            returned_at timestamptz,
            returned_reason varchar(300) CHECK (length(btrim(returned_reason)) > 0),
            decided_by {PERSON},
            decided_at timestamptz,
            step_up_at timestamptz,
            own_request boolean,
            revision integer NOT NULL CHECK (revision >= 1),
            created_at timestamptz NOT NULL,
            CONSTRAINT ck_knowledge_versions_submitted CHECK (
                num_nonnulls(submitted_by, submitted_at)
                    = CASE WHEN status IN ('WAITING', 'APPROVED') THEN 2 ELSE 0 END
            ),
            CONSTRAINT ck_knowledge_versions_returned CHECK (
                num_nonnulls(returned_by, returned_at, returned_reason) IN (0, 3)
                AND (returned_by IS NULL OR status IN ('DRAFT', 'DISCARDED'))
            ),
            CONSTRAINT ck_knowledge_versions_decided CHECK (
                num_nonnulls(decided_by, decided_at, step_up_at, own_request)
                    = CASE WHEN status = 'APPROVED' THEN 4 ELSE 0 END
            )
        )
        """
    )
    # A number belongs to one version; what was put away gives its number back. One is open at a time.
    op.execute(
        "CREATE UNIQUE INDEX uq_knowledge_versions_number ON app.knowledge_versions (document_id, version_number) "
        "WHERE status <> 'DISCARDED'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_knowledge_versions_open ON app.knowledge_versions (document_id) "
        "WHERE status IN ('DRAFT', 'WAITING')"
    )
    op.execute(
        f"""
        CREATE TABLE app.knowledge_sections (
            id uuid PRIMARY KEY,
            version_id uuid NOT NULL REFERENCES app.knowledge_versions (id) ON DELETE RESTRICT,
            document_id uuid NOT NULL REFERENCES app.knowledge_documents (id) ON DELETE RESTRICT,
            {UNIT},
            position integer NOT NULL CHECK (position >= 1),
            title varchar({TITLE_MAX}) NOT NULL,
            heading varchar({TITLE_MAX}) NOT NULL,
            text varchar({SECTION_MAX}) NOT NULL CHECK (length(btrim(text)) > 0),
            search tsvector NOT NULL GENERATED ALWAYS AS (
                setweight(to_tsvector('pg_catalog.indonesian'::regconfig, {_words("title")}), 'A')
                || setweight(to_tsvector('pg_catalog.indonesian'::regconfig, {_words("heading")}), 'B')
                || setweight(to_tsvector('pg_catalog.indonesian'::regconfig, {_words("text")}), 'D')
            ) STORED,
            CONSTRAINT uq_knowledge_sections_position UNIQUE (version_id, position)
        )
        """
    )
    op.execute("CREATE INDEX ix_knowledge_sections_search ON app.knowledge_sections USING gin (search)")


def _words(name: str) -> str:
    """The text as the words a person sees in it, cut as ``knowledge/search.py`` cuts what is asked. PostgreSQL
    alone reads "WhatsApp/Instagram" as one path and "25.000" as one number, so neither word would be found."""
    return f"regexp_replace({name}, '[^[:alnum:]]+', ' ', 'g')"


def _create_guards() -> None:
    _guard(
        "guard_knowledge_document",
        "knowledge_documents",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a document stays: take it out of use")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NEW.retired_at IS NOT NULL THEN
                    {_refuse("a new document is in use", "check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.retired_at IS NOT NULL OR NEW.retired_at IS NULL AND NEW.retired_by IS NULL
                OR (NEW.id, NEW.business_unit_id, NEW.kind, NEW.created_by, NEW.created_at) IS DISTINCT FROM
                    (OLD.id, OLD.business_unit_id, OLD.kind, OLD.created_by, OLD.created_at) THEN
                {_refuse("a document is taken out of use once and changes in no other way")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_knowledge_version",
        "knowledge_versions",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a version stays: put the draft away")}
            END IF;
            SELECT * INTO document FROM app.knowledge_documents WHERE id = NEW.document_id;
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'DRAFT' OR NEW.returned_by IS NOT NULL THEN
                    {_refuse("a version starts as a draft", "check_violation")}
                END IF;
                IF EXISTS (SELECT 1 FROM app.knowledge_versions
                    WHERE document_id = NEW.document_id AND revision >= NEW.revision) THEN
                    {_refuse("a revision names one text of a document", "check_violation")}
                END IF;
                IF document.id IS NULL OR document.business_unit_id IS DISTINCT FROM NEW.business_unit_id THEN
                    {_refuse("a version belongs to the unit of its document", "check_violation")}
                END IF;
                NEW.writers := ARRAY[NEW.written_by];
            ELSE
                NEW.writers := OLD.writers;
                IF NOT NEW.written_by = ANY (OLD.writers) THEN
                    NEW.writers := OLD.writers || NEW.written_by;
                END IF;
                IF OLD.status IN ('APPROVED', 'DISCARDED') OR NEW.revision <> OLD.revision + 1
                    OR (NEW.id, NEW.document_id, NEW.business_unit_id, NEW.version_number, NEW.created_at)
                        IS DISTINCT FROM
                        (OLD.id, OLD.document_id, OLD.business_unit_id, OLD.version_number, OLD.created_at) THEN
                    {_refuse("an approved version and what a version is never change")}
                END IF;
                IF (OLD.status, NEW.status) NOT IN (
                    ('DRAFT', 'DRAFT'), ('DRAFT', 'WAITING'), ('DRAFT', 'DISCARDED'),
                    ('WAITING', 'DRAFT'), ('WAITING', 'APPROVED')
                ) THEN
                    {_refuse("a version does not move this way")}
                END IF;
                IF (OLD.status, NEW.status) <> ('DRAFT', 'DRAFT')
                    AND (NEW.title, NEW.body, NEW.source, NEW.effective_from, NEW.written_by, NEW.written_at)
                        IS DISTINCT FROM
                        (OLD.title, OLD.body, OLD.source, OLD.effective_from, OLD.written_by, OLD.written_at) THEN
                    {_refuse("the text of a version changes only as a draft")}
                END IF;
                IF NEW.status = 'APPROVED' AND (NEW.submitted_by, NEW.submitted_at) IS DISTINCT FROM
                    (OLD.submitted_by, OLD.submitted_at) THEN
                    {_refuse("who sent a version in does not change")}
                END IF;
                IF NEW.status = 'APPROVED'
                    AND NEW.own_request <> (NEW.decided_by = ANY (NEW.writers || NEW.submitted_by)) THEN
                    {_refuse("somebody else approves a version, or it is said to be their own", "check_violation")}
                END IF;
                IF OLD.status = 'WAITING' THEN
                    cut := EXISTS (SELECT 1 FROM app.knowledge_sections WHERE version_id = NEW.id);
                    IF NEW.status = 'APPROVED' AND NOT cut THEN
                        {_refuse("an approved version has no section", "check_violation")}
                    END IF;
                    IF NEW.status = 'DRAFT' AND cut THEN
                        {_refuse("the sections of a version are for its approval", "check_violation")}
                    END IF;
                END IF;
            END IF;
            IF NEW.status <> 'DISCARDED' AND document.retired_at IS NOT NULL THEN
                {_refuse("the document is out of use", "check_violation")}
            END IF;
            RETURN NEW;
        """,
        declare="DECLARE document app.knowledge_documents%ROWTYPE; cut boolean; ",
    )
    _guard(
        "guard_knowledge_section",
        "knowledge_sections",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("what is searched stays as it was approved")}
            END IF;
            SELECT * INTO version FROM app.knowledge_versions WHERE id = NEW.version_id;
            IF version.id IS NULL OR version.document_id <> NEW.document_id
                OR version.business_unit_id IS DISTINCT FROM NEW.business_unit_id THEN
                {_refuse("a section belongs to its version", "check_violation")}
            END IF;
            IF version.status = 'APPROVED' THEN
                {_refuse("what is searched stays as it was approved")}
            END IF;
            IF version.status <> 'WAITING' THEN
                {_refuse("a version is cut when it is approved", "check_violation")}
            END IF;
            IF NEW.title <> version.title OR strpos(version.body, NEW.heading) = 0
                OR strpos(version.body, NEW.text) = 0 THEN
                {_refuse("a section is part of the text of its version", "check_violation")}
            END IF;
            RETURN NEW;
        """,
        declare="DECLARE version app.knowledge_versions%ROWTYPE; ",
    )


def upgrade() -> None:
    runtime = f'"{context.config.attributes["runtime_role"]}"'  # a validated identifier (see env.py)
    _create_tables()
    _create_guards()
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        read = READ_VERSION if table == "knowledge_versions" else READ
        op.execute(f"CREATE POLICY {table}_read ON app.{table} FOR SELECT USING ({read})")
        op.execute(f"CREATE POLICY {table}_added ON app.{table} FOR INSERT WITH CHECK ({WRITTEN})")
        op.execute(f"GRANT SELECT, INSERT ON app.{table} TO {runtime}")
    for table, columns in (("knowledge_documents", DOCUMENT_MOVES), ("knowledge_versions", VERSION_MOVES)):
        op.execute(
            f"CREATE POLICY {table}_moved ON app.{table} FOR UPDATE USING ({READ}) WITH CHECK ({WRITTEN})"
        )
        op.execute(f"GRANT UPDATE ({', '.join(columns)}) ON app.{table} TO {runtime}")
    _set_notification_kinds(f"{OLD_NOTIFICATION_KINDS},'KNOWLEDGE_UPDATE'")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.knowledge_documents) THEN
                RAISE EXCEPTION 'documents were written: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    _set_notification_kinds(OLD_NOTIFICATION_KINDS)  # no document, so no notice of one either
    op.execute(f"DROP TABLE {', '.join(f'app.{table}' for table in TABLES)}")
    for name in ("document", "version", "section"):
        op.execute(f"DROP FUNCTION app.guard_knowledge_{name}()")
