"""Campaigns, what they cost and how posts did (docs/phase-8/DESIGN.md sections 4 and 8; plan
docs/phase-8/IMPLEMENTATION_PLAN.md, milestone 2).

* ``campaigns``: name, goal, period, the Kopi promo it goes with and what it was planned to cost. Kopi only.
* ``expenses``: what was spent, added and never changed. A wrong one is taken back once, by a row that mirrors
  it with the amount below zero, so that every total is one ``sum``. The finance module of Phase 9 keeps its
  costs in this table too; until then every row belongs to a campaign.
* ``post_metrics``: what somebody read on the platform on a day, added and never changed; the last one counts.
* ``social_posts.campaign_id``: a label of the plan. It may change at any time, also once the post is online.
* The scheduler reads when posts are due, for the Owner's two new rules; not their text, account or address.

Revision ID: 0013_marketing_campaigns
Revises: 0012_marketing_posts
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while there is no campaign and no number of a post, and refuses otherwise.
In staging/production do not downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0013_marketing_campaigns"
down_revision: str | None = "0012_marketing_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
UNIT = "business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT"
PERSON = "uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT"
CURRENCY = "currency_code char(3) NOT NULL DEFAULT 'IDR' CHECK (currency_code = 'IDR')"
MOST = 1_000_000_000  # rupiah: a typing mistake, not a campaign of this company
READINGS = ("views", "likes", "comments", "shares", "clicks")
CAMPAIGN_COLUMNS = (
    "name",
    "goal",
    "starts_on",
    "ends_on",
    "promo_id",
    "planned_cost",
    "archived_at",
    "updated_by",
    "updated_at",
    "version",
)
POST_COLUMNS = (
    "status",
    "title",
    "note",
    "platform_key",
    "account_name",
    "planned_at",
    "product_id",
    "caption",
    "hashtags",
    "visibility",
    "updated_by",
    "updated_at",
    "discarded_at",
    "version",
)
SCHEDULE_COLUMNS = ("planned_at", "updated_by", "updated_at", "version")
LABEL_COLUMNS = ("campaign_id", "updated_by", "updated_at", "version")
SCHEDULER_READS = {
    "social_posts": "id, business_unit_id, title, status, planned_at, discarded_at",
    "publications": "id, business_unit_id, social_post_id, status",
}
TABLES = ("post_metrics", "expenses", "campaigns")


def _refuse(message: str, *, code: str = "insufficient_privilege") -> str:
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = '{code}';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = ", ".join(f"'{column}'" for column in columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


SUPERUSER = "DECLARE\n            superuser boolean := (SELECT rolsuper FROM pg_roles WHERE rolname = current_user);\n        "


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


def _guard(name: str, table: str, body: str) -> None:
    _function(name, body)
    op.execute(
        f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE OR DELETE ON app.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION app.{name}()"
    )


def _same_unit(table: str, column: str, target: str, name: str) -> str:
    return (
        f"CONSTRAINT fk_{table}_{name}_same_unit FOREIGN KEY ({column}, business_unit_id) "
        f"REFERENCES app.{target} (id, business_unit_id) ON DELETE RESTRICT"
    )


def _create_tables() -> None:
    op.execute(
        f"""
        CREATE TABLE app.campaigns (
            id uuid PRIMARY KEY,
            {UNIT},
            name varchar(120) NOT NULL CHECK (length(btrim(name)) > 0),
            goal varchar(300) NOT NULL CHECK (length(btrim(goal)) > 0),
            starts_on date NOT NULL,
            ends_on date NOT NULL,
            promo_id uuid,
            planned_cost numeric(14, 2) CHECK (planned_cost BETWEEN 0 AND {MOST} AND planned_cost = trunc(planned_cost)),
            {CURRENCY},
            archived_at timestamptz,
            created_by {PERSON},
            updated_by {PERSON},
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_campaigns_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT ck_campaigns_period CHECK (ends_on >= starts_on AND ends_on - starts_on <= 365),
            {_same_unit("campaigns", "promo_id", "kopi_channel_promos", "promo")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_campaigns_unit_period ON app.campaigns (business_unit_id, starts_on DESC, id)"
    )
    op.execute(
        f"""
        CREATE TABLE app.expenses (
            id uuid PRIMARY KEY,
            {UNIT},
            campaign_id uuid,
            kind varchar(12) NOT NULL CHECK (kind IN ('IKLAN', 'JASA', 'BAHAN', 'LAIN_LAIN')),
            spent_on date NOT NULL,
            amount numeric(14, 2) NOT NULL CHECK (abs(amount) BETWEEN 1 AND {MOST} AND amount = trunc(amount)),
            {CURRENCY},
            note varchar(300) CHECK (length(btrim(note)) > 0),
            reverses_id uuid,
            recorded_by {PERSON},
            recorded_at timestamptz NOT NULL,
            idempotency_key varchar(100) NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 100),
            request_fingerprint char(64) NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT uq_expenses_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_expenses_reverses UNIQUE (reverses_id),
            CONSTRAINT uq_expenses_idempotency UNIQUE (recorded_by, idempotency_key),
            -- Until the finance module has costs of its own.
            CONSTRAINT ck_expenses_campaign CHECK (campaign_id IS NOT NULL),
            CONSTRAINT ck_expenses_sign CHECK (
                CASE WHEN reverses_id IS NULL THEN amount > 0 ELSE amount < 0 AND note IS NOT NULL END
            ),
            {_same_unit("expenses", "campaign_id", "campaigns", "campaign")},
            {_same_unit("expenses", "reverses_id", "expenses", "reverses")}
        )
        """
    )
    op.execute("CREATE INDEX ix_expenses_campaign ON app.expenses (campaign_id, spent_on)")
    op.execute("CREATE INDEX ix_expenses_unit_day ON app.expenses (business_unit_id, spent_on)")
    counts = ",\n            ".join(
        f"{name} bigint CHECK ({name} BETWEEN 0 AND 1000000000000)" for name in READINGS
    )
    op.execute(
        f"""
        CREATE TABLE app.post_metrics (
            id uuid PRIMARY KEY,
            {UNIT},
            post_id uuid NOT NULL,
            read_on date NOT NULL,
            {counts},
            recorded_by {PERSON},
            recorded_at timestamptz NOT NULL,
            CONSTRAINT ck_post_metrics_something CHECK (num_nonnulls({", ".join(READINGS)}) > 0),
            {_same_unit("post_metrics", "post_id", "social_posts", "post")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_post_metrics_post ON app.post_metrics (post_id, read_on DESC, recorded_at DESC)"
    )


def _create_guards() -> None:
    """What holds for every role."""
    _guard(
        "guard_campaign",
        "campaigns",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("campaigns are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id AND code = 'KOPI_RETAIL'
                ) THEN
                    {_refuse("campaigns belong to the Kopi unit", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside(*CAMPAIGN_COLUMNS)} THEN
                {_refuse("a campaign keeps its unit, its writer and its currency")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_expense",
        "expenses",
        f"""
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
        """,
    )
    _guard(
        "guard_post_metrics",
        "post_metrics",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("a reading stays: record a new one")}
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM app.publications
                WHERE social_post_id = NEW.post_id AND status IN ('PUBLISHED', 'REMOVED')
            ) THEN
                {_refuse("only a post that went online has numbers", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
    )


def _post_guard(label: tuple[str, ...]) -> str:
    """The body 0012 wrote; ``label``: the columns that may change at any time."""
    free = f"{_changed_outside(*label)} AND " if label else ""
    return f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("posts are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units
                    WHERE id = NEW.business_unit_id AND code IN ('STOCK_VIDEO', 'KOPI_RETAIL')
                ) THEN
                    {_refuse("posts belong to the stock or the Kopi unit", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside(*POST_COLUMNS, *label)} THEN
                {_refuse("a post keeps its unit, its writer and where it was copied from")}
            END IF;
            IF OLD.status = 'DRAFT' AND NEW.status = 'IDEA' THEN
                {_refuse("a draft does not become an idea again")}
            END IF;
            IF app.post_is_frozen(OLD.id) AND (
                {_changed_outside(*SCHEDULE_COLUMNS, *label)}
                OR {free}EXISTS (
                    SELECT 1 FROM app.publications
                    WHERE social_post_id = OLD.id AND status IN ('PUBLISHED', 'REMOVED')
                )
            ) THEN
                {_refuse("the post was sent for approval and stays as it is")}
            END IF;
            RETURN NEW;
        """


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, scheduler = (f'"{attributes[name]}"' for name in ("runtime_role", "scheduler_role"))
    _create_tables()
    op.execute(
        f"ALTER TABLE app.social_posts ADD COLUMN campaign_id uuid, "
        f"ADD {_same_unit('social_posts', 'campaign_id', 'campaigns', 'campaign')}"
    )
    op.execute("CREATE INDEX ix_social_posts_campaign ON app.social_posts (campaign_id)")
    _create_guards()
    _function("guard_social_post", _post_guard(LABEL_COLUMNS))
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} USING ({IN_UNIT}) "
            f"WITH CHECK ({IN_UNIT})"
        )
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(f'app.{table}' for table in TABLES)} TO {runtime}")
    op.execute(f"GRANT UPDATE ({', '.join(CAMPAIGN_COLUMNS)}) ON app.campaigns TO {runtime}")
    op.execute(f"GRANT UPDATE (campaign_id) ON app.social_posts TO {runtime}")
    for table, columns in SCHEDULER_READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON app.{table} TO {scheduler}")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.campaigns) OR EXISTS (SELECT 1 FROM app.post_metrics) THEN
                RAISE EXCEPTION 'campaigns were planned: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    scheduler = f'"{context.config.attributes["scheduler_role"]}"'
    for table, columns in SCHEDULER_READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON app.{table} FROM {scheduler}")
    _function("guard_social_post", _post_guard(()), declare=SUPERUSER)  # as 0012 wrote it
    op.execute("ALTER TABLE app.social_posts DROP COLUMN campaign_id")
    op.execute(f"DROP TABLE {', '.join(f'app.{table}' for table in TABLES)}")
    for name in ("guard_post_metrics", "guard_expense", "guard_campaign"):
        op.execute(f"DROP FUNCTION app.{name}()")
