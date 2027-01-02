"""A limit of its own for one video (docs/phase-11/DESIGN.md section 3).

``video_version_limits`` says what one version may cost when that is not the setting: less because whoever asked wanted
it so, or more because the Owner let a version that stopped go on. The newest row of a version holds; rows are added and
never changed, so what was allowed and by whom can be read later.

Revision ID: 0021_video_limits
Revises: 0020_video_copies
Create Date: 2027-01-02

Rollback plan: ``downgrade`` removes the table; the setting then holds for every version again, and who raised a limit is
still in the audit log. In staging/production roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0021_video_limits"
down_revision: str | None = "0020_video_copies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, agent = (f'"{attributes[name]}"' for name in ("runtime_role", "agent_worker_role"))
    op.execute(
        """
        CREATE TABLE app.video_version_limits (
            id uuid PRIMARY KEY,
            business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT,
            version_id uuid NOT NULL,
            limit_usd numeric(6, 2) NOT NULL CHECK (limit_usd > 0 AND limit_usd <= 100),
            set_by uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL,
            CONSTRAINT fk_video_version_limits_version_same_unit FOREIGN KEY (version_id, business_unit_id)
                REFERENCES app.video_versions (id, business_unit_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_video_version_limits_version "
        "ON app.video_version_limits (version_id, created_at DESC, id DESC)"
    )
    op.execute(
        """
        CREATE FUNCTION app.guard_video_version_limit() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'a limit of a video is added, never changed' USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM app.video_versions WHERE id = NEW.version_id AND status IN ('QUEUED', 'FAILED')
            ) THEN
                RAISE EXCEPTION 'a limit is set before a version starts or after it stopped'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_video_version_limits_guard BEFORE INSERT OR UPDATE OR DELETE "
        "ON app.video_version_limits FOR EACH ROW EXECUTE FUNCTION app.guard_video_version_limit()"
    )
    op.execute("ALTER TABLE app.video_version_limits ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY video_version_limits_business_unit_isolation ON app.video_version_limits "
        f"USING ({IN_UNIT}) WITH CHECK ({IN_UNIT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON app.video_version_limits TO {runtime}")
    op.execute(f"GRANT SELECT ON app.video_version_limits TO {agent}")


def downgrade() -> None:
    op.execute("DROP TABLE app.video_version_limits")
    op.execute("DROP FUNCTION app.guard_video_version_limit()")
