"""A failed render requested in review puts its project back in REVIEW (docs/phase-2/DESIGN.md section 5.2).

A render requested while a version waits for review moves the project to EDITING; when that render failed, the
project stayed in EDITING (or went back there from QA) with its latest version undecided, and a decision needs
REVIEW: the version could no longer be decided on. The media worker now puts the project back in REVIEW while
the output's current version is undecided. ``app.guard_project_update`` lets the media worker role move a project
into REVIEW (from QA, or from EDITING when a render failed before QA) only then, so it never puts a decided
version back in front of a reviewer; reading that needs SELECT on which versions were decided
(``review_decisions``: id, business_unit_id, version_id only; row-level security applies).

Revision ID: 0004_review_after_failed_render
Revises: 0003_creative_studio
Create Date: 2026-12-19

Rollback plan: ``downgrade`` restores the 0003 guard (media worker: EDITING to QA, QA to REVIEW, QA to EDITING)
and revokes the column grant. Stop the media worker first: a worker of this release could otherwise fail to
record a failed render requested in review (the old guard refuses EDITING to REVIEW; the job is retried and the
render ends RENDER_ERROR). Projects already back in REVIEW stay there, which the old code also allows.
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0004_review_after_failed_render"
down_revision: str | None = "0003_creative_studio"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The guard's body as 0003 wrote it, but for the media worker's rule (the trigger keeps calling it).
_BEFORE_RULE = """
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
"""
_AFTER_RULE = """
            ELSE
                RETURN NEW;
            END IF;
            IF NOT allowed THEN
                RAISE EXCEPTION 'the % may not move a project from % to %', worker, OLD.status, NEW.status
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END;
"""
OLD_MEDIA_RULE = """
                allowed := (OLD.status, NEW.status) IN (('EDITING', 'QA'), ('QA', 'REVIEW'), ('QA', 'EDITING'));
"""
NEW_MEDIA_RULE = """
                -- Into REVIEW only with a version to review: the output's current version, still undecided (a
                -- render passed QA, or a render requested in review failed). Never a decided version again.
                allowed := (OLD.status, NEW.status) IN (('EDITING', 'QA'), ('QA', 'EDITING'))
                    OR (OLD.status IN ('EDITING', 'QA') AND NEW.status = 'REVIEW' AND EXISTS (
                        SELECT 1 FROM app.assets a
                        WHERE a.id = NEW.output_asset_id AND a.current_version_id IS NOT NULL
                            AND NOT EXISTS (
                                SELECT 1 FROM app.review_decisions d WHERE d.version_id = a.current_version_id
                            )
                    ));
"""
DECIDED_COLUMNS = "id, business_unit_id, version_id"


def _guard(media_rule: str) -> str:
    """The function with ``media_rule``; its body is byte for byte 0003's but for that rule."""
    body = "\n".join(part.strip("\n") for part in (_BEFORE_RULE, media_rule, _AFTER_RULE))
    return (
        "CREATE OR REPLACE FUNCTION app.guard_project_update() RETURNS trigger\n"
        "    LANGUAGE plpgsql\n"
        "    SET search_path = pg_catalog, pg_temp\n"
        f"AS $$\n{body}\n        $$"
    )


def upgrade() -> None:
    media = context.config.attributes["media_role"]  # validated identifier (see env.py)
    op.execute(f'GRANT SELECT ({DECIDED_COLUMNS}) ON app.review_decisions TO "{media}"')
    op.execute(_guard(NEW_MEDIA_RULE))


def downgrade() -> None:
    media = context.config.attributes["media_role"]
    op.execute(_guard(OLD_MEDIA_RULE))
    op.execute(f'REVOKE SELECT ({DECIDED_COLUMNS}) ON app.review_decisions FROM "{media}"')
