"""How the coffee shop writes, and posts an agent drafted (docs/phase-8/DESIGN.md section 6; plan
docs/phase-8/IMPLEMENTATION_PLAN.md, milestone 3).

* ``brand_voices``: one short text, in versions. A new version is added; an old one never changes. Kopi only.
* ``social_posts.created_by_run_id``: the run that wrote a post, for good. The API never says a run wrote one, and
  the agent worker writes no other: for the coffee shop, under the name of who asked for the run, and only the
  columns of a draft. A time, an account or a file it cannot give, and it reads no post.

Revision ID: 0014_marketing_ai
Revises: 0013_marketing_campaigns
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while nobody wrote a brand voice and no agent a post, and refuses otherwise.
In staging/production do not downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0014_marketing_ai"
down_revision: str | None = "0013_marketing_campaigns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
VOICE_MAX = 1500
DRAFTED_COLUMNS = (
    "id",
    "business_unit_id",
    "status",
    "title",
    "note",
    "platform_key",
    "product_id",
    "campaign_id",
    "caption",
    "hashtags",
    "visibility",
    "created_by",
    "updated_by",
    "created_at",
    "updated_at",
    "created_by_run_id",
)
AGENT_READS_CAMPAIGNS = "id, business_unit_id, archived_at"  # whether the one it was shown still takes posts
POLICIES = ("social_posts_api_writes_for_people", "social_posts_agent_writes_its_drafts")


def _create_brand_voices(runtime: str) -> None:
    op.execute(
        f"""
        CREATE TABLE app.brand_voices (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_number integer NOT NULL CHECK (version_number >= 1),
            text varchar({VOICE_MAX}) NOT NULL CHECK (length(btrim(text)) > 0),
            created_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_brand_voices_unit_version UNIQUE (business_unit_id, version_number)
        )
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.guard_brand_voice() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'a brand voice stays: write a new version'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id AND code = 'KOPI_RETAIL'
            ) THEN
                RAISE EXCEPTION 'only the Kopi unit has a brand voice' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_brand_voices_guard BEFORE INSERT OR UPDATE OR DELETE ON app.brand_voices "
        "FOR EACH ROW EXECUTE FUNCTION app.guard_brand_voice()"
    )
    op.execute("ALTER TABLE app.brand_voices ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY brand_voices_business_unit_isolation ON app.brand_voices USING ({IN_UNIT}) "
        f"WITH CHECK ({IN_UNIT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON app.brand_voices TO {runtime}")


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent = (f'"{attributes[name]}"' for name in ("runtime_role", "agent_worker_role"))
    _create_brand_voices(runtime)
    op.execute(
        "ALTER TABLE app.social_posts ADD COLUMN created_by_run_id uuid, "
        "ADD CONSTRAINT fk_social_posts_run_same_unit FOREIGN KEY (created_by_run_id, business_unit_id) "
        "REFERENCES app.agent_runs (id, business_unit_id) ON DELETE RESTRICT"
    )
    op.execute(
        "CREATE INDEX ix_social_posts_run ON app.social_posts (created_by_run_id) "
        "WHERE created_by_run_id IS NOT NULL"
    )
    # ``guard_social_post`` refuses any change of the new column, as of every column it does not name.
    op.execute(
        f"CREATE POLICY {POLICIES[0]} ON app.social_posts AS RESTRICTIVE FOR INSERT TO {runtime} "
        "WITH CHECK (created_by_run_id IS NULL)"
    )
    op.execute(
        f"CREATE POLICY {POLICIES[1]} ON app.social_posts AS RESTRICTIVE FOR INSERT TO {agent} WITH CHECK ("
        "EXISTS (SELECT 1 FROM app.agent_runs run WHERE run.id = social_posts.created_by_run_id "
        "AND run.requested_by = social_posts.created_by AND run.requested_by = social_posts.updated_by) "
        "AND EXISTS (SELECT 1 FROM app.business_units unit WHERE unit.id = social_posts.business_unit_id "
        "AND unit.code = 'KOPI_RETAIL'))"
    )
    op.execute(f"GRANT INSERT ({', '.join(DRAFTED_COLUMNS)}) ON app.social_posts TO {agent}")
    op.execute(f"GRANT SELECT ({AGENT_READS_CAMPAIGNS}) ON app.campaigns TO {agent}")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.brand_voices)
                OR EXISTS (SELECT 1 FROM app.social_posts WHERE created_by_run_id IS NOT NULL) THEN
                RAISE EXCEPTION 'a brand voice or a drafted post exists: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    agent = f'"{context.config.attributes["agent_worker_role"]}"'
    op.execute(f"REVOKE SELECT ({AGENT_READS_CAMPAIGNS}) ON app.campaigns FROM {agent}")
    op.execute(f"REVOKE INSERT ({', '.join(DRAFTED_COLUMNS)}) ON app.social_posts FROM {agent}")
    for policy in POLICIES:
        op.execute(f"DROP POLICY {policy} ON app.social_posts")
    op.execute("ALTER TABLE app.social_posts DROP COLUMN created_by_run_id")
    op.execute("DROP TABLE app.brand_voices")
    op.execute("DROP FUNCTION app.guard_brand_voice()")
