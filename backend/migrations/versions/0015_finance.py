"""Costs, bills, their proofs and locked months (docs/phase-9/DESIGN.md section 4; plan
docs/phase-9/IMPLEMENTATION_PLAN.md, milestone 1).

* ``expenses`` (0013, until now costs of a campaign) holds every cost: of a unit, or of the whole company
  (``business_unit_id`` is null, "Bersama"), which only a session that sees every active unit reads or writes. It says
  to whom, until when and when it was paid. A cost is still never changed; what may move is held by
  ``guard_expense``: a waiting one is decided once, a bill is paid once. More than ``APPROVAL_ABOVE`` waits, whoever
  writes it.
* ``expense_events``: who approved, declined, withdrew or paid it, added and never changed.
* ``expense_files``: the proofs of a cost. They go through the scan of Phase 4 with a purpose of their own, so that
  nobody reaches them from Client Services.
* ``finance_period_locks``: a locked month takes no cost and no payment dated in it, from anybody, and is never opened
  again. Writers take the month's lock shared, the one who locks it alone, so nothing joins the month afterwards.
* What Phase 8 recorded was paid on the day it says; how, nobody wrote down.

Revision ID: 0015_finance
Revises: 0014_marketing_ai
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while there are only costs of campaigns as Phase 8 kept them, and refuses otherwise.
In staging/production do not downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0015_finance"
down_revision: str | None = "0014_marketing_ai"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
SEEN = f"{IN_UNIT} OR (business_unit_id IS NULL AND (SELECT app.sees_every_unit()))"
UNIT = (
    "business_unit_id uuid REFERENCES app.business_units (id) ON DELETE RESTRICT"  # null: the whole company
)
PERSON = "uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT"
APPROVAL_ABOVE = 2_000_000  # rupiah; app/domains/finance/limits.py says the same
CAMPAIGN_KINDS = "'IKLAN', 'JASA', 'BAHAN', 'LAIN_LAIN'"
KINDS = (
    "'GAJI', 'SEWA', 'UTILITAS', 'LANGGANAN', 'IKLAN', 'PERALATAN', 'TRANSPORT', 'JASA', 'PAJAK_IZIN', 'BAHAN', "
    "'LAIN_LAIN'"
)
PROOF_PURPOSES = "'PAYMENT_PROOF','WITHHOLDING_PROOF','ACCEPTANCE_PROOF'"  # as 0006 wrote them
PDF_PURPOSES = "'QUOTE_PDF','INVOICE_PDF','RECEIPT_PDF'"
EXPENSE_PROOF = "'EXPENSE_PROOF'"
NEW_COLUMNS = (
    "payee",
    "due_on",
    "paid_on",
    "payment_method",
    "status",
    "approval_required",
    "version",
)
MOVES = ("status", "paid_on", "payment_method", "version")  # all that may change of a cost
# What the scheduler adds to its count of the Owner's recommendations: kinds, days and amounts, never whom a
# cost pays, why money left the drawer, a note or a reference (``app.domains.finance.lines``).
SCHEDULER_READS = {
    "expenses": "id, business_unit_id, kind, amount, spent_on, due_on, paid_on, status, reverses_id, recorded_at",
    "kopi_orders": "hpp_total, cancel_stock",
    "kopi_stock_movements": "value, source_type, source_id",
    "kopi_cash_movements": "kind, amount, source_type, status",
    "client_refunds": "business_unit_id, client_project_id, amount, paid_on, status",
    "royalty_lines": "currency, net_amount",
}
TABLES = ("expense_files", "expense_events", "finance_period_locks")


def _refuse(message: str, *, code: str = "insufficient_privilege") -> str:
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = '{code}';"


def _function(name: str, body: str, *, declare: str = "") -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        {declare}BEGIN
            {body}
        END;
        $$
        """
    )


def _guard(name: str, table: str, body: str, *, declare: str = "") -> None:
    _function(name, body, declare=declare)
    op.execute(
        f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE OR DELETE ON app.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION app.{name}()"
    )


def _yes_or_no(signature: str, answer: str) -> None:
    """A question whose answer does not depend on what the caller may see: SECURITY DEFINER, owned by the schema
    owner. It tells yes or no and nothing else."""
    op.execute(
        f"""
        CREATE FUNCTION app.{signature} RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT {answer}
        $$
        """
    )


def _create_questions() -> None:
    _yes_or_no(
        "sees_every_unit()",
        """EXISTS (SELECT 1 FROM app.business_units WHERE is_active) AND NOT EXISTS (
                SELECT 1 FROM app.business_units
                WHERE is_active AND NOT id = ANY (app.current_business_unit_ids())
            )""",
    )
    op.execute(
        """
        CREATE FUNCTION app.finance_month_lock_key(p_day date) RETURNS bigint
            LANGUAGE sql IMMUTABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT hashtextextended(
                'finance_month:' || (extract(year FROM p_day) * 12 + extract(month FROM p_day))::int::text, 0
            )
        $$
        """
    )


def _create_questions_about_months() -> None:
    _yes_or_no(
        "finance_month_is_locked(p_day date)",
        "EXISTS (SELECT 1 FROM app.finance_period_locks WHERE month = date_trunc('month', p_day)::date)",
    )
    _yes_or_no(
        "finance_month_waits(p_month date)",
        """EXISTS (
                SELECT 1 FROM app.expenses
                WHERE status = 'WAITING' AND p_month IN (
                    date_trunc('month', spent_on)::date, date_trunc('month', paid_on)::date
                )
            )""",
    )


def _widen_expenses() -> None:
    op.execute("DROP TRIGGER trg_expenses_guard ON app.expenses")
    op.execute(
        f"""
        ALTER TABLE app.expenses
            ALTER COLUMN business_unit_id DROP NOT NULL,
            ADD COLUMN payee varchar(120) CHECK (length(btrim(payee)) > 0),
            ADD COLUMN due_on date,
            ADD COLUMN paid_on date,
            ADD COLUMN payment_method varchar(10)
                CHECK (payment_method IN ('TUNAI', 'TRANSFER', 'QRIS', 'KARTU', 'LAINNYA')),
            ADD COLUMN status varchar(10) NOT NULL DEFAULT 'BOOKED'
                CHECK (status IN ('WAITING', 'BOOKED', 'DECLINED', 'WITHDRAWN')),
            ADD COLUMN approval_required boolean NOT NULL DEFAULT false,
            ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            DROP CONSTRAINT expenses_kind_check,
            ADD CONSTRAINT expenses_kind_check CHECK (kind IN ({KINDS})),
            DROP CONSTRAINT ck_expenses_campaign,
            ADD CONSTRAINT ck_expenses_campaign CHECK (
                CASE WHEN campaign_id IS NULL THEN kind <> 'BAHAN'  -- goods of the shop are receipts, and HPP
                     ELSE business_unit_id IS NOT NULL AND kind IN ({CAMPAIGN_KINDS}) END
            ),
            -- The other two foreign keys hold the unit, and hold nothing where there is none.
            ADD CONSTRAINT fk_expenses_reverses FOREIGN KEY (reverses_id)
                REFERENCES app.expenses (id) ON DELETE RESTRICT
        """
    )
    op.execute("UPDATE app.expenses SET paid_on = spent_on")
    op.execute(
        """
        ALTER TABLE app.expenses
            ALTER COLUMN status DROP DEFAULT,
            ALTER COLUMN approval_required DROP DEFAULT,
            ALTER COLUMN version DROP DEFAULT,
            ADD CONSTRAINT ck_expenses_paid_or_due CHECK (
                CASE WHEN paid_on IS NULL THEN due_on IS NOT NULL AND payment_method IS NULL ELSE true END
            ),
            ADD CONSTRAINT ck_expenses_waited CHECK (status = 'BOOKED' OR approval_required)
        """
    )
    op.execute("CREATE INDEX ix_expenses_spent ON app.expenses (spent_on)")
    op.execute("CREATE INDEX ix_expenses_paid ON app.expenses (paid_on)")
    op.execute(
        "CREATE INDEX ix_expenses_due ON app.expenses (due_on) WHERE paid_on IS NULL AND status = 'BOOKED'"
    )
    op.execute("CREATE INDEX ix_expenses_waiting ON app.expenses (spent_on) WHERE status = 'WAITING'")


def _create_tables() -> None:
    op.execute(
        f"""
        CREATE TABLE app.expense_events (
            id uuid PRIMARY KEY,
            {UNIT},
            expense_id uuid NOT NULL REFERENCES app.expenses (id) ON DELETE RESTRICT,
            kind varchar(10) NOT NULL CHECK (kind IN ('APPROVED', 'DECLINED', 'WITHDRAWN', 'PAID')),
            note varchar(300) CHECK (length(btrim(note)) > 0),
            own_request boolean,
            step_up_at timestamptz,
            actor_id {PERSON},
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_expense_events_once UNIQUE (expense_id, kind),
            CONSTRAINT ck_expense_events_decided CHECK (
                CASE WHEN kind IN ('APPROVED', 'DECLINED') THEN num_nonnulls(own_request, step_up_at) = 2
                     ELSE num_nonnulls(own_request, step_up_at) = 0 END
            ),
            CONSTRAINT ck_expense_events_reason CHECK (kind <> 'DECLINED' OR note IS NOT NULL)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.expense_files (
            file_id uuid PRIMARY KEY REFERENCES app.client_document_files (id) ON DELETE RESTRICT,
            {UNIT},
            expense_id uuid NOT NULL REFERENCES app.expenses (id) ON DELETE RESTRICT,
            added_by {PERSON},
            added_at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_expense_files_expense ON app.expense_files (expense_id)")
    # One month of the company, not of a unit: everybody who reads costs may know that it is locked.
    op.execute(
        f"""
        CREATE TABLE app.finance_period_locks (
            month date PRIMARY KEY CHECK (month = date_trunc('month', month)::date),
            locked_by {PERSON},
            locked_at timestamptz NOT NULL,
            step_up_at timestamptz NOT NULL
        )
        """
    )


def _create_guards() -> None:
    names = ", ".join(f"'{column}'" for column in MOVES)
    _function(
        "guard_expense",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("a cost is taken back, never changed or removed")}
            ELSIF TG_OP = 'UPDATE' THEN
                IF (to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])
                    OR NEW.version <> OLD.version + 1 THEN
                    {_refuse("a cost is taken back, never changed or removed")}
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status THEN
                    IF OLD.status <> 'WAITING'
                        OR (NEW.paid_on, NEW.payment_method) IS DISTINCT FROM (OLD.paid_on, OLD.payment_method) THEN
                        {_refuse("a cost that waits is decided once")}
                    END IF;
                    IF NEW.status = 'BOOKED' THEN
                        days := ARRAY[NEW.spent_on, NEW.paid_on];
                    END IF;
                ELSE
                    IF OLD.paid_on IS NOT NULL OR NEW.paid_on IS NULL OR OLD.status <> 'BOOKED'
                        OR OLD.reverses_id IS NOT NULL
                        OR EXISTS (SELECT 1 FROM app.expenses WHERE reverses_id = OLD.id) THEN
                        {_refuse("a bill that counts is paid once")}
                    END IF;
                    days := ARRAY[NEW.paid_on];
                END IF;
            ELSE
                IF NEW.version <> 1 THEN
                    {_refuse("a cost begins at its first version", code="check_violation")}
                END IF;
                IF NEW.reverses_id IS NULL THEN
                    IF NEW.status NOT IN ('WAITING', 'BOOKED') OR NEW.approval_required <> (NEW.status = 'WAITING')
                        OR (NEW.status = 'BOOKED' AND NEW.amount > {APPROVAL_ABOVE}) THEN
                        {_refuse("a cost above the limit waits for approval", code="check_violation")}
                    END IF;
                ELSE
                    SELECT * INTO original FROM app.expenses WHERE id = NEW.reverses_id FOR UPDATE;
                    IF NOT FOUND OR original.reverses_id IS NOT NULL OR original.status <> 'BOOKED'
                        OR NEW.status <> 'BOOKED' OR NEW.amount <> -original.amount
                        OR (NEW.business_unit_id, NEW.kind, NEW.currency_code, NEW.campaign_id, NEW.payee, NEW.due_on,
                            NEW.payment_method, NEW.approval_required)
                            IS DISTINCT FROM
                            (original.business_unit_id, original.kind, original.currency_code, original.campaign_id,
                             original.payee, original.due_on, original.payment_method, original.approval_required)
                        OR (NEW.paid_on IS NULL) <> (original.paid_on IS NULL)
                        OR (NEW.spent_on <> original.spent_on AND NOT app.finance_month_is_locked(original.spent_on))
                        OR (NEW.paid_on <> original.paid_on AND NOT app.finance_month_is_locked(original.paid_on))
                    THEN
                        {_refuse("what takes a cost back mirrors it", code="check_violation")}
                    END IF;
                END IF;
                days := ARRAY[NEW.spent_on, NEW.paid_on];
            END IF;
            FOR month IN
                SELECT DISTINCT date_trunc('month', day)::date FROM unnest(days) AS day WHERE day IS NOT NULL ORDER BY 1
            LOOP
                PERFORM pg_advisory_xact_lock_shared(app.finance_month_lock_key(month));
                IF app.finance_month_is_locked(month) THEN
                    {_refuse("the month of this cost is locked", code="check_violation")}
                END IF;
            END LOOP;
            RETURN NEW;
        """,
        declare="""DECLARE
            original app.expenses%ROWTYPE;
            days date[] := ARRAY[]::date[];
            month date;
        """,
    )
    op.execute(
        "CREATE TRIGGER trg_expenses_guard BEFORE INSERT OR UPDATE OR DELETE ON app.expenses "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_expense()"
    )
    cost = "DECLARE\n            cost app.expenses%ROWTYPE;\n        "
    _guard(
        "guard_expense_event",
        "expense_events",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("what happened to a cost stays written")}
            END IF;
            SELECT * INTO cost FROM app.expenses WHERE id = NEW.expense_id;
            IF NOT FOUND OR cost.business_unit_id IS DISTINCT FROM NEW.business_unit_id
                OR cost.reverses_id IS NOT NULL
                OR NOT (CASE NEW.kind
                    WHEN 'PAID' THEN cost.paid_on IS NOT NULL
                    WHEN 'APPROVED' THEN cost.status = 'BOOKED' AND cost.approval_required
                    ELSE cost.status = NEW.kind
                END)
                OR (NEW.kind IN ('APPROVED', 'DECLINED')
                    AND NEW.own_request IS DISTINCT FROM (NEW.actor_id = cost.recorded_by)) THEN
                {_refuse("this did not happen to the cost", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
        declare=cost,
    )
    _guard(
        "guard_expense_file",
        "expense_files",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a proof stays with its cost")}
            END IF;
            SELECT * INTO cost FROM app.expenses WHERE id = NEW.expense_id;
            IF NOT FOUND OR cost.business_unit_id IS DISTINCT FROM NEW.business_unit_id
                OR cost.reverses_id IS NOT NULL
                OR NOT EXISTS (
                    SELECT 1 FROM app.client_document_files
                    WHERE id = NEW.file_id AND purpose = {EXPENSE_PROOF} AND business_unit_id = COALESCE(
                        cost.business_unit_id, (SELECT id FROM app.business_units WHERE code = 'CLIENT_SERVICES')
                    )
                ) THEN
                {_refuse("a proof is a file sent in for this cost", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
        declare=cost,
    )
    _guard(
        "guard_finance_period_lock",
        "finance_period_locks",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a locked month stays locked")}
            END IF;
            PERFORM pg_advisory_xact_lock(app.finance_month_lock_key(NEW.month));
            IF app.finance_month_waits(NEW.month) THEN
                {_refuse("a cost of this month still waits for a decision", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
    )


def _accept_proofs_of_costs(accepted: bool, runtime: str) -> None:
    """The purpose of a document (0006), with or without the proofs of costs."""
    proofs = f"{PROOF_PURPOSES}, {EXPENSE_PROOF}" if accepted else PROOF_PURPOSES
    op.execute(
        f"""
        ALTER TABLE app.client_document_files DROP CONSTRAINT client_document_files_purpose_check,
            ADD CONSTRAINT client_document_files_purpose_check CHECK (purpose IN ({proofs}, {PDF_PURPOSES}))
        """
    )
    op.execute("DROP POLICY client_document_files_api_inserts_new ON app.client_document_files")
    op.execute(
        f"CREATE POLICY client_document_files_api_inserts_new ON app.client_document_files AS RESTRICTIVE "
        f"FOR INSERT TO {runtime} WITH CHECK ((purpose IN ({proofs}) AND scan_status = 'SCANNING') "
        f"OR (purpose IN ({PDF_PURPOSES}) AND scan_status = 'CLEAN'))"
    )
    # The guard of the staged bytes names the purposes as well; it stays as 0006 wrote it but for that list.
    was, now = (PROOF_PURPOSES, f"{PROOF_PURPOSES},{EXPENSE_PROOF}")
    if not accepted:
        was, now = now, was
    op.execute(
        f"""
        DO $change$
        DECLARE
            before text := pg_get_functiondef('app.guard_client_document_upload_change()'::regprocedure);
            after text := replace(before, $list$({was})$list$, $list$({now})$list$);
        BEGIN
            IF after = before THEN
                RAISE EXCEPTION 'app.guard_client_document_upload_change does not name the purposes of proofs';
            END IF;
            EXECUTE after;
        END;
        $change$
        """
    )


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, scheduler = (f'"{attributes[name]}"' for name in ("runtime_role", "scheduler_role"))
    _create_questions()
    _widen_expenses()
    _create_tables()
    _create_questions_about_months()
    _create_guards()
    _accept_proofs_of_costs(True, runtime)
    op.execute("DROP POLICY expenses_business_unit_isolation ON app.expenses")
    for table in ("expenses", "expense_events", "expense_files"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} USING ({SEEN}) WITH CHECK ({SEEN})"
        )
    op.execute("ALTER TABLE app.finance_period_locks ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY finance_period_locks_known ON app.finance_period_locks FOR SELECT USING (true)")
    op.execute(
        "CREATE POLICY finance_period_locks_by_the_company ON app.finance_period_locks FOR INSERT "
        "WITH CHECK (app.sees_every_unit())"
    )
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(f'app.{table}' for table in TABLES)} TO {runtime}")
    op.execute(f"GRANT UPDATE ({', '.join(MOVES)}) ON app.expenses TO {runtime}")
    for table, columns in SCHEDULER_READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON app.{table} TO {scheduler}")
    # The Owner may put away what is about the whole company, such as a shared bill.
    op.execute("ALTER TABLE app.insight_dismissals ALTER COLUMN business_unit_id DROP NOT NULL")
    op.execute("DROP POLICY insight_dismissals_business_unit_isolation ON app.insight_dismissals")
    op.execute(
        f"CREATE POLICY insight_dismissals_business_unit_isolation ON app.insight_dismissals "
        f"USING ({SEEN}) WITH CHECK ({SEEN})"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.finance_period_locks) OR EXISTS (SELECT 1 FROM app.expense_files)
                OR EXISTS (SELECT 1 FROM app.client_document_files WHERE purpose = 'EXPENSE_PROOF')
                OR EXISTS (
                    SELECT 1 FROM app.expenses
                    WHERE campaign_id IS NULL OR approval_required OR version > 1 OR paid_on IS DISTINCT FROM spent_on
                        OR num_nonnulls(payee, due_on, payment_method) > 0
                ) THEN
                RAISE EXCEPTION 'costs of the company were recorded: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    attributes = context.config.attributes
    runtime, scheduler = (f'"{attributes[name]}"' for name in ("runtime_role", "scheduler_role"))
    for table, columns in SCHEDULER_READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON app.{table} FROM {scheduler}")
    # Nothing about the whole company was put away: that takes a shared cost, and with one we stopped above.
    op.execute("DROP POLICY insight_dismissals_business_unit_isolation ON app.insight_dismissals")
    op.execute(
        f"CREATE POLICY insight_dismissals_business_unit_isolation ON app.insight_dismissals "
        f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
    )
    op.execute("ALTER TABLE app.insight_dismissals ALTER COLUMN business_unit_id SET NOT NULL")
    op.execute(f"REVOKE UPDATE ({', '.join(MOVES)}) ON app.expenses FROM {runtime}")
    _accept_proofs_of_costs(False, runtime)
    op.execute("DROP POLICY expenses_business_unit_isolation ON app.expenses")
    op.execute(f"DROP TABLE {', '.join(f'app.{table}' for table in TABLES)}")
    for name in ("guard_finance_period_lock", "guard_expense_file", "guard_expense_event"):
        op.execute(f"DROP FUNCTION app.{name}()")
    _function("guard_expense", _GUARD_OF_0013)
    op.execute(
        "DROP INDEX app.ix_expenses_spent, app.ix_expenses_paid, app.ix_expenses_due, app.ix_expenses_waiting"
    )
    op.execute(
        f"""
        ALTER TABLE app.expenses
            DROP CONSTRAINT fk_expenses_reverses,
            DROP CONSTRAINT ck_expenses_paid_or_due,
            DROP CONSTRAINT ck_expenses_waited,
            DROP CONSTRAINT ck_expenses_campaign,
            ADD CONSTRAINT ck_expenses_campaign CHECK (campaign_id IS NOT NULL),
            DROP CONSTRAINT expenses_kind_check,
            ADD CONSTRAINT expenses_kind_check CHECK (kind IN ({CAMPAIGN_KINDS})),
            {", ".join(f"DROP COLUMN {column}" for column in NEW_COLUMNS)},
            ALTER COLUMN business_unit_id SET NOT NULL
        """
    )
    op.execute(
        f"CREATE POLICY expenses_business_unit_isolation ON app.expenses USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
    )
    op.execute("DROP FUNCTION app.finance_month_waits(date)")
    op.execute("DROP FUNCTION app.finance_month_is_locked(date)")
    op.execute("DROP FUNCTION app.finance_month_lock_key(date)")
    op.execute("DROP FUNCTION app.sees_every_unit()")


_GUARD_OF_0013 = f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a cost is taken back, never changed or removed")}
            END IF;
            IF NEW.reverses_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM app.expenses
                WHERE id = NEW.reverses_id AND reverses_id IS NULL AND amount = -NEW.amount
                    AND (business_unit_id, kind, currency_code, spent_on)
                        = (NEW.business_unit_id, NEW.kind, NEW.currency_code, NEW.spent_on)
                    AND campaign_id IS NOT DISTINCT FROM NEW.campaign_id
            ) THEN
                {_refuse("what takes a cost back mirrors it", code="check_violation")}
            END IF;
            RETURN NEW;
        """
