"""Videos go out as a copy too (docs/phase-10/DESIGN.md section 6; IMPLEMENTATION_PLAN.md, task 8).

* ``photo_copies`` says of what it is a copy (``kind``): a photo, or a video whose film was packed anew without the
  place, the camera or a word of the original. The media worker makes the second kind in job ``COPY_VIDEO``.
* Every file of a new publication made from a post names its copy; the video of a Stock publication goes out as it is.
  What was asked for before keeps its rows: the application refuses to hand such a video out, and it is asked again.

Revision ID: 0020_video_copies
Revises: 0019_system_health
Create Date: 2027-01-01

Rollback plan: ``downgrade`` works while there is no copy of a video, and refuses otherwise (0012 cannot say that a
video has one). It puts the guards of 0012 back. In staging/production do not downgrade; roll forward, or restore from
backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020_video_copies"
down_revision: str | None = "0019_system_health"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_MEDIA_JOB_KINDS = (
    "'INGEST','RENDER','PURGE','SCAN_DOCUMENT','RENDER_PREVIEW','DRAW_STILLS','DRAW_VIDEO','FINALIZE_VIDEO',"
    "'COPY_PHOTO'"
)
COPY_COLUMNS = (
    "status",
    "storage_key",
    "sha256",
    "size_bytes",
    "width",
    "height",
    "error_code",
    "updated_at",
)
# A photo is made smaller; a film keeps its size (at most 3840 on its longest side as it is shown).
SIDES = "BETWEEN 1 AND CASE kind WHEN 'PHOTO' THEN 2160 ELSE 3840 END"
OLD_SIDES = "BETWEEN 1 AND 2160"


def _refuse(message: str, code: str = "insufficient_privilege") -> str:
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = '{code}';"


def _function(name: str, body: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION app.{name}() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            superuser boolean := (SELECT rolsuper FROM pg_roles WHERE rolname = current_user);
        BEGIN
            {body}
        END;
        $$
        """
    )


def _copy_guard(right_kind: str, what: str) -> None:
    names = ", ".join(f"'{column}'" for column in COPY_COLUMNS)
    changed = f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"
    _function(
        "guard_photo_copy",
        f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("copies of photos are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NOT superuser AND NEW.status <> 'QUEUED' THEN
                    {_refuse("a copy starts QUEUED")}
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM app.asset_versions v JOIN app.assets a ON a.id = v.asset_id
                    WHERE v.id = NEW.asset_version_id AND {right_kind} AND v.scan_status = 'CLEAN'
                ) THEN
                    {_refuse(f"only a clean {what} is copied", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.status <> 'QUEUED' OR {changed} THEN
                {_refuse("a finished copy does not change")}
            END IF;
            RETURN NEW;
        """,
    )


def _file_guard(with_its_copy: str, other_is_video: str, message: str) -> None:
    """``with_its_copy``: what must hold of the copy of ``v``, a version of ``a``."""
    _function(
        "guard_publication_file",
        f"""
            IF TG_OP <> 'INSERT' THEN
                {_refuse("the files of a publication stay")}
            END IF;
            IF NOT superuser AND NOT EXISTS (
                SELECT 1 FROM app.publications WHERE id = NEW.publication_id AND status = 'WAITING'
            ) THEN
                {_refuse("nothing is added to a decided publication")}
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM app.asset_versions v JOIN app.assets a ON a.id = v.asset_id
                WHERE v.id = NEW.asset_version_id AND a.id = NEW.asset_id AND v.scan_status = 'CLEAN'
                    AND v.sha256 = NEW.file_sha256
                    AND {with_its_copy}
            ) THEN
                {_refuse(message, code="check_violation")}
            END IF;
            IF EXISTS (
                SELECT 1 FROM app.publication_files f
                WHERE f.publication_id = NEW.publication_id AND {other_is_video}
            ) THEN
                {_refuse("a video is published alone", code="check_violation")}
            END IF;
            IF NEW.position = 1 AND NOT EXISTS (
                SELECT 1 FROM app.publications
                WHERE id = NEW.publication_id AND asset_version_id = NEW.asset_version_id
            ) THEN
                {_refuse("the first file is the one the publication names", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
    )


ITS_COPY = (
    "EXISTS (SELECT 1 FROM app.photo_copies c WHERE c.id = NEW.photo_copy_id AND c.asset_version_id = v.id "
    "AND c.status = 'READY' AND c.sha256 = NEW.copy_sha256)"
)


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE app.photo_copies
            ADD COLUMN kind varchar(5) NOT NULL DEFAULT 'PHOTO' CHECK (kind IN ('PHOTO', 'VIDEO')),
            DROP CONSTRAINT photo_copies_width_check,
            DROP CONSTRAINT photo_copies_height_check,
            ADD CONSTRAINT photo_copies_width_check CHECK (width {SIDES}),
            ADD CONSTRAINT photo_copies_height_check CHECK (height {SIDES})
        """
    )
    op.execute("ALTER TABLE app.photo_copies ALTER COLUMN kind DROP DEFAULT")
    op.execute(
        "ALTER TABLE app.media_jobs DROP CONSTRAINT media_jobs_kind_check, "
        f"ADD CONSTRAINT media_jobs_kind_check CHECK (kind IN ({OLD_MEDIA_JOB_KINDS},'COPY_VIDEO'))"
    )
    _copy_guard(
        "a.kind = ANY (CASE NEW.kind WHEN 'PHOTO' THEN ARRAY['IMAGE'] ELSE ARRAY['VIDEO', 'RENDER_OUTPUT'] END)",
        "file of its kind",
    )
    _file_guard(
        f"""CASE
                        WHEN a.kind = 'IMAGE' THEN {ITS_COPY}
                        WHEN NEW.position <> 1 THEN false
                        WHEN (SELECT social_post_id IS NULL FROM app.publications WHERE id = NEW.publication_id)
                            THEN NEW.photo_copy_id IS NULL
                        ELSE {ITS_COPY}
                    END""",
        "(NOT (SELECT kind = 'IMAGE' FROM app.assets WHERE id = NEW.asset_id) "
        "OR NOT (SELECT kind = 'IMAGE' FROM app.assets WHERE id = f.asset_id))",
        "a publication has one clean video or clean photos, and a post their copies",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.photo_copies WHERE kind = 'VIDEO') THEN
                RAISE EXCEPTION 'videos were copied: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    _copy_guard("a.kind = 'IMAGE'", "photo")
    _file_guard(
        f"CASE a.kind WHEN 'IMAGE' THEN {ITS_COPY} ELSE NEW.photo_copy_id IS NULL AND NEW.position = 1 END",
        "(f.photo_copy_id IS NULL OR NEW.photo_copy_id IS NULL)",
        "a publication has one clean video, or photos with their copies",
    )
    op.execute("DELETE FROM app.media_jobs WHERE kind = 'COPY_VIDEO'")
    op.execute(
        "ALTER TABLE app.media_jobs DROP CONSTRAINT media_jobs_kind_check, "
        f"ADD CONSTRAINT media_jobs_kind_check CHECK (kind IN ({OLD_MEDIA_JOB_KINDS}))"
    )
    op.execute(
        f"""
        ALTER TABLE app.photo_copies
            DROP CONSTRAINT photo_copies_width_check,
            DROP CONSTRAINT photo_copies_height_check,
            ADD CONSTRAINT photo_copies_width_check CHECK (width {OLD_SIDES}),
            ADD CONSTRAINT photo_copies_height_check CHECK (height {OLD_SIDES}),
            DROP COLUMN kind
        """
    )
