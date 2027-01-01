"""Personal data of customers (docs/phase-10/DESIGN.md section 4; IMPLEMENTATION_PLAN.md, decisions 1 to 5).

* ``privacy_requests``: what a person asked about their data, when, how and until when it must be answered. It
  holds no free text, so what is erased cannot be written down again beside its erasure. A closed request never
  changes.
* ``clients`` and ``kopi_customers`` remember that, when and by whom they were erased. An erased row has no
  contact left and never changes again, for any role. A coffee shop customer's name and telephone can now be
  corrected.
* The note on an order of an erased customer may be emptied, on a closed day too, and nothing else of the order.
  ``app.erase_client_traces`` removes what the system itself copied of an erased client: the drafts of the agent,
  what its runs were shown, and the audience of a studio brief made from the client's name.
* Proofs nobody ever used: ``app.retire_unused_proofs`` marks them ``PURGED`` (it sees what refers to them; the
  media worker, which calls it, does not), the worker deletes the file and records ``removed_at``.

Revision ID: 0018_privacy
Revises: 0017_knowledge
Create Date: 2027-01-01

Rollback plan: ``downgrade`` works while nobody asked anything and nothing was erased or purged, and refuses
otherwise. In staging/production do not downgrade; roll forward, or restore from backup
(docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0018_privacy"
down_revision: str | None = "0017_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
ERASED_NAME = "^(Pelanggan|Klien) dihapus [0-9A-F]{4}$"
PROOFS = "'PAYMENT_PROOF','WITHHOLDING_PROOF','ACCEPTANCE_PROOF','EXPENSE_PROOF'"
# What decides a request; who asked what, when and how is written once.
DECISIONS = "identity_checked_by, identity_checked_at, copied_at, step_up_at, status, refusal, closed_by, closed_at, updated_at, version"
UNUSED = """NOT EXISTS (SELECT 1 FROM app.client_quote_transitions t WHERE t.proof_file_id = f.id)
                    AND NOT EXISTS (
                        SELECT 1 FROM app.client_payments p
                        WHERE f.id IN (p.payment_proof_file_id, p.withholding_proof_file_id)
                    )
                    AND NOT EXISTS (SELECT 1 FROM app.expense_files e WHERE e.file_id = f.id)"""
ORDER_GUARDS = ("guard_kopi_order_update()", "guard_kopi_day_open()")
NOTE_EMPTIED = "IF app.only_empties_erased_note(TG_TABLE_NAME::text, TG_OP, to_jsonb(OLD), to_jsonb(NEW)) THEN RETURN NEW; END IF;"


def _refuse(message: str) -> str:
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = 'insufficient_privilege';"


def _guard(name: str, body: str, declare: str = "") -> None:
    op.execute(
        f"""
        CREATE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            {declare}
        BEGIN
            {body}
        END;
        $$
        """
    )


def _replace_in(function: str, was: str, now: str) -> None:
    """The function stays as it was written but for one piece of its text, which must be there."""
    op.execute(
        f"""
        DO $change$
        DECLARE
            before text := pg_get_functiondef('app.{function}'::regprocedure);
            after text := replace(before, $piece${was}$piece$, $piece${now}$piece$);
        BEGIN
            IF after = before THEN
                RAISE EXCEPTION 'app.{function} does not hold the expected text';
            END IF;
            EXECUTE after;
        END;
        $change$
        """
    )


def _create_requests() -> None:
    op.execute(
        """
        CREATE TABLE app.privacy_requests (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            kind varchar(10) NOT NULL CHECK (kind IN ('SALINAN', 'PERBAIKAN', 'HAPUS')),
            kopi_customer_id uuid,
            client_id uuid,
            received_at timestamptz NOT NULL,
            received_via varchar(10) NOT NULL
                CHECK (received_via IN ('WHATSAPP', 'TELEPON', 'EMAIL', 'DATANG', 'LAINNYA', 'RETENSI')),
            due_at timestamptz NOT NULL,
            identity_checked_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            identity_checked_at timestamptz,
            copied_at timestamptz,
            step_up_at timestamptz,
            status varchar(7) NOT NULL CHECK (status IN ('OPEN', 'DONE', 'REFUSED')),
            refusal varchar(20) CHECK (refusal IN ('NOT_IDENTIFIED', 'WITHDRAWN', 'STILL_OPEN', 'KEPT_BY_LAW')),
            closed_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            closed_at timestamptz,
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT fk_privacy_requests_customer_same_unit FOREIGN KEY (kopi_customer_id, business_unit_id)
                REFERENCES app.kopi_customers (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT fk_privacy_requests_client_same_unit FOREIGN KEY (client_id, business_unit_id)
                REFERENCES app.clients (id, business_unit_id) ON DELETE RESTRICT,
            CONSTRAINT ck_privacy_requests_subject CHECK (num_nonnulls(kopi_customer_id, client_id) = 1),
            CONSTRAINT ck_privacy_requests_due CHECK (due_at = received_at + interval '72 hours'),
            CONSTRAINT ck_privacy_requests_received CHECK (received_at <= created_at),
            CONSTRAINT ck_privacy_requests_identity
                CHECK ((identity_checked_at IS NULL) = (identity_checked_by IS NULL)),
            CONSTRAINT ck_privacy_requests_closed CHECK (
                (status = 'OPEN') = (closed_at IS NULL) AND (closed_at IS NULL) = (closed_by IS NULL)
            ),
            CONSTRAINT ck_privacy_requests_refusal CHECK ((status = 'REFUSED') = (refusal IS NOT NULL)),
            -- Nobody's data is handed out, changed or erased on the word of somebody nobody recognised.
            CONSTRAINT ck_privacy_requests_known CHECK (
                identity_checked_at IS NOT NULL OR received_via = 'RETENSI'
                OR (status <> 'DONE' AND copied_at IS NULL)
            ),
            -- Nobody asked: a customer without an order for two years (docs/phase-10/DESIGN.md section 4).
            CONSTRAINT ck_privacy_requests_retention CHECK (
                received_via <> 'RETENSI'
                OR (kind = 'HAPUS' AND kopi_customer_id IS NOT NULL AND identity_checked_at IS NULL)
            ),
            CONSTRAINT ck_privacy_requests_done CHECK (
                status <> 'DONE' OR (kind = 'SALINAN' AND copied_at IS NOT NULL)
                OR (kind = 'HAPUS' AND step_up_at IS NOT NULL) OR kind = 'PERBAIKAN'
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_privacy_requests_one_open ON app.privacy_requests "
        "(coalesce(kopi_customer_id, client_id), kind) WHERE status = 'OPEN'"
    )
    op.execute("CREATE INDEX ix_privacy_requests_due ON app.privacy_requests (status, due_at)")
    _guard(
        "guard_privacy_request_change",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a request about personal data is never removed")}
            END IF;
            IF OLD.status <> 'OPEN' THEN
                {_refuse("a closed request about personal data does not change")}
            END IF;
            IF (to_jsonb(OLD) - decided) IS DISTINCT FROM (to_jsonb(NEW) - decided) THEN
                {_refuse("what was asked, when and how does not change")}
            END IF;
            RETURN NEW;
        """,
        declare="decided text[] := string_to_array('" + DECISIONS + "', ', ');",
    )
    op.execute(
        "CREATE TRIGGER trg_privacy_requests_guard BEFORE UPDATE OR DELETE ON app.privacy_requests "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_privacy_request_change()"
    )


def _erasable(table: str, contacts: Sequence[str], name: str) -> None:
    empty = " AND ".join(f"{column} IS NULL" for column in contacts)
    op.execute(
        f"""
        ALTER TABLE app.{table}
            ADD COLUMN erased_by uuid REFERENCES app.users (id) ON DELETE RESTRICT,
            ADD COLUMN erased_at timestamptz,
            ADD CONSTRAINT ck_{table}_erased CHECK (
                (erased_at IS NULL) = (erased_by IS NULL)
                AND (erased_at IS NULL OR (status = 'ARCHIVED' AND {name} ~ '{ERASED_NAME}' AND {empty}))
            )
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{table}_erased BEFORE UPDATE OR DELETE ON app.{table} "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_erased_person()"
    )


def _let_an_erasure_empty_notes() -> None:
    # SECURITY DEFINER: whether the customer was erased does not depend on the unit context of the caller.
    op.execute(
        """
        CREATE FUNCTION app.only_empties_erased_note(p_table text, p_operation text, p_old jsonb, p_new jsonb)
            RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT p_table = 'kopi_orders' AND p_operation = 'UPDATE'
                AND p_new ->> 'note' IS NULL AND p_old ->> 'note' IS NOT NULL
                AND (p_old - ARRAY['note', 'updated_at', 'version']) = (p_new - ARRAY['note', 'updated_at', 'version'])
                AND EXISTS (
                    SELECT 1 FROM app.kopi_customers c
                    WHERE c.id = (p_new ->> 'customer_id')::uuid AND c.erased_at IS NOT NULL
                )
        $$
        """
    )
    for function in ORDER_GUARDS:
        _replace_in(
            function, "BEGIN", f"BEGIN /* 0018 */ IF TG_OP = 'UPDATE' THEN {NOTE_EMPTIED} END IF; /* 0018 */"
        )


def _let_an_erasure_reach_the_agent(runtime: str) -> None:
    """What the system itself copied of a client: into the runs of their tasks and of their studio projects, into the
    notices about them, into the drafts, into the brief of a studio project; and the titles nobody can change once the
    work is closed. The API may change none of it alone, so this function does, for an erased client only."""
    op.execute(
        """
        CREATE FUNCTION app.erase_client_traces(p_client uuid, p_name text) RETURNS void
            LANGUAGE plpgsql SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            erased app.clients%ROWTYPE;
            projects uuid[];
            studios uuid[];
            runs uuid[];
        BEGIN
            SELECT * INTO erased FROM app.clients c WHERE c.id = p_client AND c.erased_at IS NOT NULL;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'the client was not erased' USING ERRCODE = 'insufficient_privilege';
            END IF;
            projects := ARRAY(SELECT p.id FROM app.client_projects p WHERE p.client_id = p_client);
            studios := ARRAY(
                SELECT v.creative_project_id FROM app.client_project_videos v
                WHERE v.client_project_id = ANY (projects) AND v.creative_project_id IS NOT NULL
            );
            runs := ARRAY(SELECT app.client_run_ids(p_client));

            DELETE FROM app.client_agent_drafts WHERE client_id = p_client OR client_project_id = ANY (projects);
            -- Ids and the passages of our own documents stay; what the run was told of the work goes as a whole.
            UPDATE app.agent_runs SET plan_summary = NULL, result_summary = NULL, input_snapshot = (
                SELECT coalesce(jsonb_object_agg(k.key, k.value), '{}'::jsonb) || '{"erased": true}'::jsonb
                FROM jsonb_each(input_snapshot) k WHERE k.key IN ('client_link', 'company_documents', 'automation')
            ) WHERE id = ANY (runs);
            UPDATE app.tool_executions SET input = '{"erased": true}'::jsonb WHERE run_id = ANY (runs);
            UPDATE app.agent_events SET payload = payload - 'result_summary'
                WHERE run_id = ANY (runs) AND payload ? 'result_summary';
            UPDATE app.notifications SET title = split_part(title, ':', 1), body = NULL
                WHERE run_id = ANY (runs) OR link_path IN (SELECT '/studio/' || s FROM unnest(studios) s);

            UPDATE app.assets a SET title = v.code
                FROM app.client_project_videos v JOIN app.creative_projects c ON c.id = v.creative_project_id
                WHERE v.client_project_id = ANY (projects) AND a.id = c.output_asset_id;
            UPDATE app.creative_projects c
                SET title = v.code, description = NULL, updated_at = erased.erased_at, version = c.version + 1
                FROM app.client_project_videos v
                WHERE v.client_project_id = ANY (projects) AND c.id = v.creative_project_id;
            UPDATE app.client_project_videos SET title = code, updated_at = erased.erased_at, version = version + 1
                WHERE client_project_id = ANY (projects);
            UPDATE app.client_projects SET title = code, updated_at = erased.erased_at, version = version + 1
                WHERE id = ANY (projects);
            -- The first brief was written by the system with the name of that day; the next ones were copied from it.
            UPDATE app.creative_briefs b SET audience = erased.display_name
                WHERE b.project_id = ANY (studios) AND (b.audience = btrim(left(p_name, 200)) OR b.audience = (
                    SELECT f.audience FROM app.creative_briefs f
                    WHERE f.project_id = b.project_id AND f.version_number = 1
                ));
        END;
        $$
        """
    )
    # Every run that was shown something of the client: through the task, also when it was linked later, and
    # through the studio project of one of their videos.
    op.execute(
        """
        CREATE FUNCTION app.client_run_ids(p_client uuid) RETURNS SETOF uuid
            LANGUAGE sql STABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            WITH studios AS (
                SELECT c.id, c.task_id FROM app.client_projects p
                JOIN app.client_project_videos v ON v.client_project_id = p.id
                JOIN app.creative_projects c ON c.id = v.creative_project_id
                WHERE p.client_id = p_client
            )
            SELECT r.id FROM app.agent_runs r
            WHERE r.task_id IN (
                    SELECT l.task_id FROM app.client_task_links l WHERE l.client_id = p_client
                    UNION SELECT s.task_id FROM studios s WHERE s.task_id IS NOT NULL
                )
                OR r.input_snapshot #>> '{client_link,client_id}' = p_client::text
                OR r.input_snapshot #>> '{creative_project,id}' IN (SELECT s.id::text FROM studios s)
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.client_run_ids(uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.client_run_ids(uuid) TO {runtime}")
    op.execute("REVOKE ALL ON FUNCTION app.erase_client_traces(uuid, text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.erase_client_traces(uuid, text) TO {runtime}")


def _purge_unused_proofs(media: str) -> None:
    op.execute(
        """
        ALTER TABLE app.client_document_files
            ADD COLUMN removed_at timestamptz,
            DROP CONSTRAINT client_document_files_scan_status_check,
            ADD CONSTRAINT client_document_files_scan_status_check
                CHECK (scan_status IN ('SCANNING', 'CLEAN', 'INFECTED', 'REJECTED', 'PURGED')),
            ADD CONSTRAINT ck_client_document_files_removed CHECK (removed_at IS NULL OR scan_status = 'PURGED')
        """
    )
    # Only the function below, which looks for what refers to the file, runs as the owner of the table.
    _replace_in(
        "guard_client_document_file_update()",
        "BEGIN",
        """BEGIN /* 0018 */
            IF OLD.scan_status IN ('CLEAN', 'INFECTED', 'REJECTED') AND NEW.scan_status = 'PURGED'
                AND (to_jsonb(OLD) - ARRAY['scan_status', 'updated_at'])
                    = (to_jsonb(NEW) - ARRAY['scan_status', 'updated_at'])
                AND current_user = (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = TG_RELID) THEN
                RETURN NEW;
            END IF;
            IF OLD.scan_status = 'PURGED' AND NEW.scan_status = 'PURGED' AND OLD.removed_at IS NULL
                AND (to_jsonb(OLD) - ARRAY['removed_at', 'updated_at'])
                    = (to_jsonb(NEW) - ARRAY['removed_at', 'updated_at']) THEN
                RETURN NEW;
            END IF; /* 0018 */""",
    )
    op.execute(
        f"""
        CREATE FUNCTION app.retire_unused_proofs(p_before timestamptz, p_now timestamptz, p_limit integer)
            RETURNS TABLE (file_id uuid, unit_id uuid, key varchar)
            LANGUAGE plpgsql SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            held uuid[];
        BEGIN
            held := ARRAY(
                SELECT f.id FROM app.client_document_files f
                WHERE f.purpose IN ({PROOFS}) AND f.scan_status IN ('CLEAN', 'INFECTED', 'REJECTED')
                    AND f.created_at < least(p_before, p_now - interval '7 days') AND {UNUSED}
                ORDER BY f.created_at, f.id
                LIMIT p_limit
                FOR UPDATE OF f SKIP LOCKED
            );
            -- Looked at again under the lock: a payment may have named the file while the lock was being taken.
            RETURN QUERY WITH retired AS (
                UPDATE app.client_document_files f SET scan_status = 'PURGED', updated_at = p_now
                WHERE f.id = ANY (held) AND {UNUSED}
                RETURNING f.id, f.business_unit_id, f.storage_key
            )
            SELECT r.id, r.business_unit_id, r.storage_key FROM retired r
            UNION ALL
            (SELECT f.id, f.business_unit_id, f.storage_key FROM app.client_document_files f
             WHERE f.scan_status = 'PURGED' AND f.removed_at IS NULL ORDER BY f.updated_at, f.id LIMIT p_limit);
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION app.retire_unused_proofs(timestamptz, timestamptz, integer) FROM PUBLIC"
    )
    op.execute(
        f"GRANT EXECUTE ON FUNCTION app.retire_unused_proofs(timestamptz, timestamptz, integer) TO {media}"
    )
    op.execute(f"GRANT SELECT (removed_at), UPDATE (removed_at) ON app.client_document_files TO {media}")


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, media, scheduler = (
        f'"{attributes[name]}"' for name in ("runtime_role", "media_role", "scheduler_role")
    )
    _create_requests()
    _guard(
        "guard_erased_person",
        f"""
            IF OLD.erased_at IS NOT NULL THEN
                {_refuse("what was erased does not change")}
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        """,
    )
    _erasable("kopi_customers", ("phone",), "name")
    _erasable(
        "clients", ("contact_name", "phone", "email", "billing_address", "npwp", "note"), "display_name"
    )
    _let_an_erasure_empty_notes()
    _let_an_erasure_reach_the_agent(runtime)
    _purge_unused_proofs(media)

    op.execute("ALTER TABLE app.privacy_requests ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY privacy_requests_business_unit_isolation ON app.privacy_requests "
        f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
    )
    op.execute(
        f"CREATE POLICY privacy_requests_api_asks ON app.privacy_requests AS RESTRICTIVE FOR INSERT TO {runtime} "
        "WITH CHECK (status = 'OPEN' AND copied_at IS NULL AND step_up_at IS NULL)"
    )
    for table in ("kopi_customers", "clients"):
        op.execute(
            f"CREATE POLICY {table}_nobody_starts_erased ON app.{table} AS RESTRICTIVE FOR INSERT TO {runtime} "
            "WITH CHECK (erased_at IS NULL)"
        )
    for statement in (
        f"GRANT SELECT, INSERT, UPDATE ({DECISIONS}) ON app.privacy_requests TO {runtime}",
        f"GRANT UPDATE (name, phone, erased_by, erased_at) ON app.kopi_customers TO {runtime}",
        f"GRANT UPDATE (erased_by, erased_at) ON app.clients TO {runtime}",
        # To hold a proof while it is being linked (FOR KEY SHARE asks for the right to update something);
        # guard_client_document_file_update refuses the change itself once the file was scanned.
        f"GRANT UPDATE (updated_at) ON app.client_document_files TO {runtime}",
        f"GRANT SELECT (id, business_unit_id, kind, due_at, status) ON app.privacy_requests TO {scheduler}",
    ):
        op.execute(statement)


def downgrade() -> None:
    runtime = f'"{context.config.attributes["runtime_role"]}"'
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.privacy_requests)
                OR EXISTS (SELECT 1 FROM app.kopi_customers WHERE erased_at IS NOT NULL)
                OR EXISTS (SELECT 1 FROM app.clients WHERE erased_at IS NOT NULL)
                OR EXISTS (SELECT 1 FROM app.client_document_files WHERE scan_status = 'PURGED') THEN
                RAISE EXCEPTION 'requests about personal data were answered: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    op.execute("DROP FUNCTION app.erase_client_traces(uuid, text)")
    op.execute("DROP FUNCTION app.client_run_ids(uuid)")
    op.execute(f"REVOKE UPDATE (name, phone) ON app.kopi_customers FROM {runtime}")
    op.execute(f"REVOKE UPDATE (updated_at) ON app.client_document_files FROM {runtime}")
    op.execute("DROP FUNCTION app.retire_unused_proofs(timestamptz, timestamptz, integer)")
    for function in (*ORDER_GUARDS, "guard_client_document_file_update()"):
        op.execute(
            f"""
            DO $change$
            DECLARE
                before text := pg_get_functiondef('app.{function}'::regprocedure);
                after text := regexp_replace(before, ' /\\* 0018 \\*/.*/\\* 0018 \\*/', '');
            BEGIN
                IF after = before THEN
                    RAISE EXCEPTION 'app.{function} does not hold the text of 0018';
                END IF;
                EXECUTE after;
            END;
            $change$
            """
        )
    op.execute("DROP FUNCTION app.only_empties_erased_note(text, text, jsonb, jsonb)")
    op.execute(
        """
        ALTER TABLE app.client_document_files
            DROP COLUMN removed_at,
            DROP CONSTRAINT client_document_files_scan_status_check,
            ADD CONSTRAINT client_document_files_scan_status_check
                CHECK (scan_status IN ('SCANNING', 'CLEAN', 'INFECTED', 'REJECTED'))
        """
    )
    op.execute("DROP TABLE app.privacy_requests")
    op.execute("DROP FUNCTION app.guard_privacy_request_change()")
    for table in ("kopi_customers", "clients"):
        op.execute(f"DROP POLICY {table}_nobody_starts_erased ON app.{table}")
        op.execute(f"DROP TRIGGER trg_{table}_erased ON app.{table}")
        op.execute(f"ALTER TABLE app.{table} DROP COLUMN erased_by, DROP COLUMN erased_at")
    op.execute("DROP FUNCTION app.guard_erased_person()")
