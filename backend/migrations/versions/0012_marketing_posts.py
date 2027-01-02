"""The content calendar and photos to publish (docs/phase-8/DESIGN.md sections 4, 5 and 8; plan
docs/phase-8/IMPLEMENTATION_PLAN.md, decisions 1 to 10).

* ``social_posts`` and ``social_post_assets``: what is planned, in the Stock Video or the Kopi unit. A post never says
  itself how far it is: its newest publication does. While that one waits, is approved or went online, the content of the
  post is frozen for every role; only the planned time may move, until it is online.
* ``publications`` learns its post, the prices it was filled with and the promise about people. A publication of Kopi
  always has a post, and a photo is only published from one.
* ``publication_files``: one video, or up to ten photos in order. The publications of before get their row.
* ``photo_copies``: the copy of a photo that goes out, without the place and the camera in it. The API asks, the media
  worker makes (job ``COPY_PHOTO``), and a finished copy never changes.
* Instagram joins Facebook and TikTok.

Revision ID: 0012_marketing_posts
Revises: 0011_publications
Create Date: 2026-12-31

Rollback plan: ``downgrade`` works while there is no post, no copy of a photo and nothing for Instagram, and refuses
otherwise (0011 cannot say any of it). It puts the guard and the constraints of 0011 back. In staging/production do not
downgrade; roll forward, or restore from backup (docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0012_marketing_posts"
down_revision: str | None = "0011_publications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IN_UNIT = "business_unit_id = ANY ((SELECT app.current_business_unit_ids())::uuid[])"
SHA256 = "~ '^[0-9a-f]{64}$'"
CODE = "~ '^[A-Z][A-Z0-9_]{2,59}$'"
UNIT = "business_unit_id uuid NOT NULL REFERENCES app.business_units (id) ON DELETE RESTRICT"
PERSON = "uuid NOT NULL REFERENCES app.users (id) ON DELETE RESTRICT"
OLD_PLATFORMS = "'facebook','tiktok'"
PLATFORMS = f"{OLD_PLATFORMS},'instagram'"
OLD_MEDIA_JOB_KINDS = (
    "'INGEST','RENDER','PURGE','SCAN_DOCUMENT','RENDER_PREVIEW','DRAW_STILLS','DRAW_VIDEO','FINALIZE_VIDEO'"
)
# A publication in one of these keeps its post as it is.
LIVE = "'WAITING','APPROVED','PUBLISHED','REMOVED'"
MOVES = (
    ("WAITING", "APPROVED"),
    ("WAITING", "DECLINED"),
    ("WAITING", "WITHDRAWN"),
    ("APPROVED", "WITHDRAWN"),
    ("APPROVED", "PUBLISHED"),
    ("PUBLISHED", "PUBLISHED"),  # its address is corrected
    ("PUBLISHED", "REMOVED"),
)
DECISION_COLUMNS = (
    "status",
    "approved_by",
    "approved_at",
    "step_up_at",
    "published_at",
    "post_url",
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
TABLES = ("publication_files", "photo_copies", "social_post_assets", "social_posts")
FUNCTIONS = ("guard_publication_file", "guard_photo_copy", "guard_social_post_asset", "guard_social_post")


def _refuse(message: str, *arguments: str, code: str = "insufficient_privilege") -> str:
    values = "".join(f", {argument}" for argument in arguments)
    return f"RAISE EXCEPTION '{message}'{values} USING ERRCODE = '{code}';"


def _changed_outside(*columns: str) -> str:
    """SQL: whether an UPDATE changes anything but ``columns``."""
    names = ", ".join(f"'{column}'" for column in columns)
    return f"(to_jsonb(NEW) - ARRAY[{names}]) IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{names}])"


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


def _guard(name: str, table: str, body: str) -> None:
    _function(name, body)
    op.execute(
        f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE OR DELETE ON app.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION app.{name}()"
    )


def _swap_check(table: str, name: str, condition: str) -> None:
    op.execute(f"ALTER TABLE app.{table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})")


def _same_unit(table: str, column: str, target: str, name: str) -> str:
    return (
        f"CONSTRAINT fk_{table}_{name}_same_unit FOREIGN KEY ({column}, business_unit_id) "
        f"REFERENCES app.{target} (id, business_unit_id) ON DELETE RESTRICT"
    )


def _publication_guard(unit: str, kinds: str, clean: str) -> str:
    """The body 0011 wrote, with the three places this migration says differently."""
    moves = ", ".join(f"('{old}', '{new}')" for old, new in MOVES)
    return f"""
            IF TG_OP = 'DELETE' THEN
                {_refuse("publications are never removed")}
            END IF;
            IF TG_OP = 'INSERT' THEN
{unit}                IF NOT superuser AND NEW.status <> 'WAITING' THEN
                    {_refuse("a publication starts WAITING")}
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM app.asset_versions v JOIN app.assets a ON a.id = v.asset_id
                    WHERE v.id = NEW.asset_version_id AND a.id = NEW.asset_id AND {kinds}
                        AND v.scan_status = 'CLEAN' AND v.sha256 = NEW.file_sha256
                ) THEN
                    {clean}
                END IF;
                RETURN NEW;
            END IF;
            IF {_changed_outside(*DECISION_COLUMNS)} THEN
                {_refuse("a publication keeps what was asked")}
            END IF;
            IF (OLD.status, NEW.status) NOT IN ({moves}) THEN
                {_refuse("a publication does not move from % to %", "OLD.status", "NEW.status")}
            END IF;
            IF OLD.approved_at IS NOT NULL
                AND (NEW.approved_by, NEW.approved_at, NEW.step_up_at)
                    IS DISTINCT FROM (OLD.approved_by, OLD.approved_at, OLD.step_up_at)
                OR OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at
                OR NEW.status = 'REMOVED' AND NEW.post_url IS DISTINCT FROM OLD.post_url THEN
                {_refuse("what was approved and recorded stays")}
            END IF;
            RETURN NEW;
        """


def _new_publication_guard() -> str:
    return _publication_guard(
        unit=f"""                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id
                        AND (code = 'STOCK_VIDEO' OR code = 'KOPI_RETAIL' AND NEW.social_post_id IS NOT NULL)
                ) THEN
                    {_refuse("publications belong to the stock unit, or to a post of the Kopi unit", code="check_violation")}
                END IF;
                IF NEW.social_post_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM app.social_posts
                    WHERE id = NEW.social_post_id AND status = 'DRAFT' AND discarded_at IS NULL
                ) THEN
                    {_refuse("only a draft post is published", code="check_violation")}
                END IF;
""",
        kinds="(a.kind IN ('VIDEO', 'RENDER_OUTPUT') OR a.kind = 'IMAGE' AND NEW.social_post_id IS NOT NULL)",
        clean=_refuse("only a clean video, or the photo of a post, is published", code="check_violation"),
    )


def _old_publication_guard() -> str:
    return _publication_guard(
        unit=f"""                IF NOT EXISTS (
                    SELECT 1 FROM app.business_units WHERE id = NEW.business_unit_id AND code = 'STOCK_VIDEO'
                ) THEN
                    {_refuse("publications belong to the stock unit", code="check_violation")}
                END IF;
""",
        kinds="a.kind IN ('VIDEO', 'RENDER_OUTPUT')",
        clean=_refuse("only a clean video of the library is published", code="check_violation"),
    )


def _create_posts() -> None:
    op.execute(
        f"""
        CREATE TABLE app.social_posts (
            id uuid PRIMARY KEY,
            {UNIT},
            status varchar(5) NOT NULL CHECK (status IN ('IDEA', 'DRAFT')),
            title varchar(120) NOT NULL CHECK (length(btrim(title)) > 0),
            note varchar(500) CHECK (length(btrim(note)) > 0),
            platform_key varchar(20) CHECK (platform_key IN ({PLATFORMS})),
            account_name varchar(100) CHECK (length(btrim(account_name)) > 0),
            planned_at timestamptz,
            product_id uuid,
            caption varchar(2200) NOT NULL DEFAULT '',
            hashtags text[] NOT NULL DEFAULT '{{}}'
                CHECK (cardinality(hashtags) <= 10 AND length(array_to_string(hashtags, '')) <= 1000),
            visibility varchar(10) NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'PRIVATE')),
            copied_from_id uuid,
            created_by {PERSON},
            updated_by {PERSON},
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            discarded_at timestamptz,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            CONSTRAINT uq_social_posts_id_unit UNIQUE (id, business_unit_id),
            {_same_unit("social_posts", "product_id", "kopi_products", "product")},
            {_same_unit("social_posts", "copied_from_id", "social_posts", "copied_from")}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_social_posts_unit_planned ON app.social_posts (business_unit_id, planned_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_social_posts_unit_updated ON app.social_posts (business_unit_id, updated_at DESC, id)"
    )
    op.execute(
        f"""
        CREATE TABLE app.social_post_assets (
            post_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 10),
            {UNIT},
            asset_id uuid NOT NULL,
            asset_version_id uuid NOT NULL,
            PRIMARY KEY (post_id, position),
            CONSTRAINT uq_social_post_assets_file UNIQUE (post_id, asset_id),
            {_same_unit("social_post_assets", "post_id", "social_posts", "post")},
            {_same_unit("social_post_assets", "asset_id", "assets", "asset")},
            {_same_unit("social_post_assets", "asset_version_id", "asset_versions", "version")}
        )
        """
    )
    op.execute("CREATE INDEX ix_social_post_assets_asset ON app.social_post_assets (asset_id)")


def _create_copies() -> None:
    op.execute(
        f"""
        CREATE TABLE app.photo_copies (
            id uuid PRIMARY KEY,
            {UNIT},
            asset_version_id uuid NOT NULL,
            status varchar(10) NOT NULL CHECK (status IN ('QUEUED', 'READY', 'FAILED')),
            storage_key varchar(200) CHECK (length(storage_key) BETWEEN 1 AND 200),
            sha256 char(64) CHECK (sha256 {SHA256}),
            size_bytes bigint CHECK (size_bytes > 0),
            width integer CHECK (width BETWEEN 1 AND 2160),
            height integer CHECK (height BETWEEN 1 AND 2160),
            error_code varchar(60) CHECK (error_code {CODE}),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_photo_copies_id_unit UNIQUE (id, business_unit_id),
            CONSTRAINT uq_photo_copies_storage_key UNIQUE (storage_key),
            {_same_unit("photo_copies", "asset_version_id", "asset_versions", "version")},
            CONSTRAINT ck_photo_copies_ready CHECK (
                num_nonnulls(storage_key, sha256, size_bytes, width, height)
                    = CASE status WHEN 'READY' THEN 5 ELSE 0 END
            ),
            CONSTRAINT ck_photo_copies_failed CHECK ((status = 'FAILED') = (error_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_photo_copies_one_live ON app.photo_copies (asset_version_id) "
        "WHERE status IN ('QUEUED', 'READY')"
    )


def _extend_publications() -> None:
    op.execute(
        f"""
        ALTER TABLE app.publications
            ADD COLUMN social_post_id uuid,
            ADD COLUMN prices jsonb NOT NULL DEFAULT '[]',
            ADD COLUMN people_confirmed boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT ck_publications_prices CHECK (jsonb_typeof(prices) = 'array'),
            -- Asked of everyone who sends a post: no face or data of a customer without consent.
            ADD CONSTRAINT ck_publications_promise CHECK (social_post_id IS NULL OR people_confirmed),
            ADD {_same_unit("publications", "social_post_id", "social_posts", "post")}
        """
    )
    # A post has one publication that lives; a video asked for from its own page keeps the rule of 0011.
    op.execute(
        f"CREATE UNIQUE INDEX ux_publications_one_per_post ON app.publications (social_post_id) "
        f"WHERE status IN ({LIVE})"
    )
    op.execute("CREATE INDEX ix_publications_post ON app.publications (social_post_id, created_at DESC)")
    op.execute("DROP INDEX app.ux_publications_one_open")
    op.execute(f"{ONE_OPEN} AND social_post_id IS NULL")
    op.execute(
        f"""
        CREATE TABLE app.publication_files (
            publication_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 1 AND 10),
            {UNIT},
            asset_id uuid NOT NULL,
            asset_version_id uuid NOT NULL,
            file_sha256 char(64) NOT NULL CHECK (file_sha256 {SHA256}),
            photo_copy_id uuid,
            copy_sha256 char(64) CHECK (copy_sha256 {SHA256}),
            PRIMARY KEY (publication_id, position),
            CONSTRAINT uq_publication_files_version UNIQUE (publication_id, asset_version_id),
            CONSTRAINT ck_publication_files_copy CHECK ((photo_copy_id IS NULL) = (copy_sha256 IS NULL)),
            {_same_unit("publication_files", "publication_id", "publications", "publication")},
            {_same_unit("publication_files", "asset_id", "assets", "asset")},
            {_same_unit("publication_files", "asset_version_id", "asset_versions", "version")},
            {_same_unit("publication_files", "photo_copy_id", "photo_copies", "copy")}
        )
        """
    )
    op.execute("CREATE INDEX ix_publication_files_asset ON app.publication_files (asset_id)")
    op.execute(
        "INSERT INTO app.publication_files "
        "(publication_id, position, business_unit_id, asset_id, asset_version_id, file_sha256) "
        "SELECT id, 1, business_unit_id, asset_id, asset_version_id, file_sha256 FROM app.publications"
    )


ONE_OPEN = (
    "CREATE UNIQUE INDEX ux_publications_one_open "
    "ON app.publications (asset_version_id, platform_key, lower(ltrim(account_name, '@'))) "
    "WHERE status IN ('WAITING', 'APPROVED')"
)


def _create_guards() -> None:
    """What holds for every role; a superuser (a restore, a test's setup) may only insert more freely."""
    op.execute(
        f"""
        CREATE FUNCTION app.post_is_frozen(post uuid) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM app.publications WHERE social_post_id = post AND status IN ({LIVE})
            )
        $$
        """
    )
    _guard(
        "guard_social_post",
        "social_posts",
        f"""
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
            IF {_changed_outside(*POST_COLUMNS)} THEN
                {_refuse("a post keeps its unit, its writer and where it was copied from")}
            END IF;
            IF OLD.status = 'DRAFT' AND NEW.status = 'IDEA' THEN
                {_refuse("a draft does not become an idea again")}
            END IF;
            IF app.post_is_frozen(OLD.id) AND (
                {_changed_outside(*SCHEDULE_COLUMNS)}
                OR EXISTS (
                    SELECT 1 FROM app.publications
                    WHERE social_post_id = OLD.id AND status IN ('PUBLISHED', 'REMOVED')
                )
            ) THEN
                {_refuse("the post was sent for approval and stays as it is")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_social_post_asset",
        "social_post_assets",
        f"""
            IF TG_OP = 'UPDATE' THEN
                {_refuse("the files of a post are replaced, not edited")}
            END IF;
            IF app.post_is_frozen(CASE TG_OP WHEN 'DELETE' THEN OLD.post_id ELSE NEW.post_id END) THEN
                {_refuse("the post was sent for approval and stays as it is")}
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM app.asset_versions v JOIN app.assets a ON a.id = v.asset_id
                WHERE v.id = NEW.asset_version_id AND a.id = NEW.asset_id
                    AND a.kind IN ('IMAGE', 'VIDEO', 'RENDER_OUTPUT') AND v.scan_status = 'CLEAN'
            ) THEN
                {_refuse("a post shows a clean photo or video of the library", code="check_violation")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_photo_copy",
        "photo_copies",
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
                    WHERE v.id = NEW.asset_version_id AND a.kind = 'IMAGE' AND v.scan_status = 'CLEAN'
                ) THEN
                    {_refuse("only a clean photo is copied", code="check_violation")}
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.status <> 'QUEUED' OR {_changed_outside(*COPY_COLUMNS)} THEN
                {_refuse("a finished copy does not change")}
            END IF;
            RETURN NEW;
        """,
    )
    _guard(
        "guard_publication_file",
        "publication_files",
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
                    AND CASE a.kind
                        WHEN 'IMAGE' THEN EXISTS (
                            SELECT 1 FROM app.photo_copies c
                            WHERE c.id = NEW.photo_copy_id AND c.asset_version_id = v.id
                                AND c.status = 'READY' AND c.sha256 = NEW.copy_sha256
                        )
                        ELSE NEW.photo_copy_id IS NULL AND NEW.position = 1
                    END
            ) THEN
                {_refuse("a publication has one clean video, or photos with their copies", code="check_violation")}
            END IF;
            IF EXISTS (
                SELECT 1 FROM app.publication_files
                WHERE publication_id = NEW.publication_id
                    AND (photo_copy_id IS NULL OR NEW.photo_copy_id IS NULL)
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


def upgrade() -> None:
    attributes = context.config.attributes  # validated identifiers (see env.py)
    runtime, media = (f'"{attributes[name]}"' for name in ("runtime_role", "media_role"))
    _create_posts()
    _create_copies()
    _extend_publications()
    _create_guards()
    _function("guard_publication", _new_publication_guard())
    for table in ("publications", "video_captions"):
        _swap_check(table, f"{table}_platform_key_check", f"platform_key IN ({PLATFORMS})")
    _swap_check("media_jobs", "media_jobs_kind_check", f"kind IN ({OLD_MEDIA_JOB_KINDS},'COPY_PHOTO')")
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_business_unit_isolation ON app.{table} USING ({IN_UNIT}) "
            f"WITH CHECK ({IN_UNIT})"
        )
    for statement in (
        f"GRANT SELECT, INSERT ON {', '.join(f'app.{table}' for table in TABLES)} TO {runtime}",
        f"GRANT UPDATE ({', '.join(POST_COLUMNS)}) ON app.social_posts TO {runtime}",
        f"GRANT DELETE ON app.social_post_assets TO {runtime}",
        f"GRANT SELECT ON app.photo_copies TO {media}",
        f"GRANT UPDATE ({', '.join(COPY_COLUMNS)}) ON app.photo_copies TO {media}",
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.social_posts) OR EXISTS (SELECT 1 FROM app.photo_copies)
                OR EXISTS (SELECT 1 FROM app.publications WHERE platform_key = 'instagram')
                OR EXISTS (SELECT 1 FROM app.video_captions WHERE platform_key = 'instagram') THEN
                RAISE EXCEPTION 'posts were planned: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    _function("guard_publication", _old_publication_guard())
    op.execute("DROP TABLE app.publication_files")
    op.execute("DROP INDEX app.ux_publications_one_open")
    op.execute(
        "ALTER TABLE app.publications DROP COLUMN social_post_id, DROP COLUMN prices, DROP COLUMN people_confirmed"
    )
    op.execute(ONE_OPEN)
    op.execute("DROP TABLE app.photo_copies, app.social_post_assets, app.social_posts")
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION app.{name}()")
    op.execute("DROP FUNCTION app.post_is_frozen(uuid)")
    for table in ("publications", "video_captions"):
        _swap_check(table, f"{table}_platform_key_check", f"platform_key IN ({OLD_PLATFORMS})")
    op.execute("DELETE FROM app.media_jobs WHERE kind = 'COPY_PHOTO'")
    _swap_check("media_jobs", "media_jobs_kind_check", f"kind IN ({OLD_MEDIA_JOB_KINDS})")
