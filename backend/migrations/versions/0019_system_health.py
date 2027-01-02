"""The health of the system itself (docs/phase-10/DESIGN.md section 5; IMPLEMENTATION_PLAN.md, task 6).

* ``service_heartbeats``: the media worker says that it lives and whether the virus scanner and the sandbox answer
  it; nobody else can ask them. The agent worker and the scheduler keep the tables they have.
* ``system_records``: what was done or checked, when, and how it came out: a backup, a rehearsed restore, the hash
  chain of the audit log, the coffee shop's stock against its movements. Nothing is changed or deleted. The API
  writes the two nightly checks; the scripts of ``scripts/`` write the rest as the superuser they run as.
* ``app.system_queues`` and ``app.most_refusals`` give numbers and no row: the scheduler, which warns the Owner, keeps
  reading neither a job nor the audit log.
* ``notifications`` learns ``SYSTEM_HEALTH``.

Revision ID: 0019_system_health
Revises: 0018_privacy
Create Date: 2027-01-01

Rollback plan: ``downgrade`` works while nobody was warned (``SYSTEM_HEALTH`` notices), and refuses otherwise. What
it drops is only about the system. In staging/production do not downgrade; roll forward, or restore from backup
(docs/runbooks/BACKUP_RESTORE.md).
"""

from collections.abc import Sequence

from alembic import context, op

revision: str = "0019_system_health"
down_revision: str | None = "0018_privacy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_NOTIFICATION_KINDS = (
    "'APPROVAL_REQUESTED','APPROVAL_DECIDED','RUN_COMPLETED','RUN_FAILED','ASSET_READY','ASSET_REJECTED',"
    "'ASSET_QUARANTINED','RENDER_SUCCEEDED','RENDER_FAILED','AUTOMATION_RESULT','AUTOMATION_SUSPENDED',"
    "'INSIGHTS_DAILY','BUDGET_WARNING','VIDEO_READY','VIDEO_FAILED','PUBLICATION_UPDATE','KNOWLEDGE_UPDATE'"
)
KINDS = "'BACKUP_DATABASE','BACKUP_STORAGE','RESTORE_DRILL','AUDIT_CHAIN','KOPI_STOCK'"
NIGHTLY = "'AUDIT_CHAIN','KOPI_STOCK'"
FUNCTIONS = ("system_queues(timestamptz)", "most_refusals(timestamptz)")


def _notification_kinds(kinds: str) -> None:
    op.execute(
        "ALTER TABLE app.notifications DROP CONSTRAINT notifications_kind_check, "
        f"ADD CONSTRAINT notifications_kind_check CHECK (kind IN ({kinds}))"
    )


def upgrade() -> None:
    runtime = f'"{context.config.attributes["runtime_role"]}"'
    media = f'"{context.config.attributes["media_role"]}"'
    scheduler = f'"{context.config.attributes["scheduler_role"]}"'

    op.execute(
        """
        CREATE TABLE app.service_heartbeats (
            service varchar(30) PRIMARY KEY CHECK (service IN ('MEDIA_WORKER')),
            instance varchar(100) NOT NULL,
            version varchar(40) NOT NULL,
            last_seen_at timestamptz NOT NULL,
            facts jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'object' AND octet_length(facts::text) <= 2048)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.system_records (
            id uuid PRIMARY KEY,
            kind varchar(30) NOT NULL CHECK (kind IN ({KINDS})),
            ok boolean NOT NULL,
            finished_at timestamptz NOT NULL,
            facts jsonb NOT NULL DEFAULT '{{}}'::jsonb
                CHECK (jsonb_typeof(facts) = 'object' AND octet_length(facts::text) <= 2048)
        )
        """
    )
    op.execute("CREATE INDEX ix_system_records_newest ON app.system_records (kind, finished_at DESC)")
    op.execute("ALTER TABLE app.system_records ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY system_records_read ON app.system_records FOR SELECT USING (true)")
    # A backup is recorded by the script that made it, never by a role that serves requests.
    op.execute(
        f"CREATE POLICY system_records_nightly ON app.system_records FOR INSERT TO {runtime} "
        f"WITH CHECK (kind IN ({NIGHTLY}))"
    )

    # Jobs that could run now and do not, and those that used up their attempts in the last day. A job whose lease
    # ran out waits again since then: its worker died with it. Of a video only the steps count that the worker would
    # take (app/domains/video/steps.py): a version that was cancelled or is failing leaves its other steps as they are.
    # A video that failed counts once, however many of its steps did.
    op.execute(
        """
        CREATE FUNCTION app.system_queues(at timestamptz)
            RETURNS TABLE (queue text, waiting bigint, waiting_since timestamptz, dead bigint)
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            WITH jobs AS (
                SELECT 'AI' AS queue, status, run_after, locked_until, updated_at FROM app.agent_jobs
                UNION ALL
                SELECT 'AI', CASE s.status WHEN 'PENDING' THEN 'QUEUED' ELSE s.status END, s.run_after, s.locked_until,
                    s.updated_at
                FROM app.video_steps s JOIN app.video_versions v ON v.id = s.version_id
                WHERE v.status NOT IN ('READY', 'FAILED', 'CANCELLED') AND (s.status = 'RUNNING' OR s.status = 'PENDING'
                    AND NOT EXISTS (
                        SELECT 1 FROM app.video_steps o WHERE o.version_id = s.version_id AND o.status = 'FAILED'
                    ))
                UNION ALL
                SELECT 'AI', 'DEAD', v.updated_at, NULL, v.updated_at FROM app.video_versions v
                WHERE v.status = 'FAILED' AND EXISTS (
                    SELECT 1 FROM app.video_steps s WHERE s.version_id = v.id AND s.status = 'FAILED'
                )
                UNION ALL
                SELECT 'MEDIA', status, run_after, locked_until, updated_at FROM app.media_jobs
            ), seen AS (
                SELECT queue, CASE WHEN status = 'QUEUED' AND run_after <= at THEN run_after
                                   WHEN status = 'RUNNING' AND locked_until <= at THEN locked_until END AS since,
                       status = 'DEAD' AND updated_at > at - interval '24 hours' AS died
                FROM jobs
            )
            SELECT names.queue, count(seen.since), min(seen.since), count(*) FILTER (WHERE seen.died)
            FROM (VALUES ('AI'), ('MEDIA')) AS names (queue) LEFT JOIN seen USING (queue)
            GROUP BY names.queue
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.most_refusals(since timestamptz) RETURNS bigint
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT COALESCE(max(refused.times), 0) FROM (
                SELECT count(*) AS times FROM app.audit_logs
                WHERE occurred_at > since AND outcome = 'DENIED' AND actor_user_id IS NOT NULL
                GROUP BY actor_user_id
            ) AS refused
        $$
        """
    )
    _notification_kinds(f"{OLD_NOTIFICATION_KINDS},'SYSTEM_HEALTH'")

    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION app.{function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION app.{function} TO {runtime}, {scheduler}")
    for statement in (
        f"GRANT SELECT ON app.service_heartbeats, app.system_records TO {runtime}, {scheduler}",
        f"GRANT INSERT ON app.system_records TO {runtime}",
        f"GRANT SELECT, INSERT, UPDATE (instance, version, last_seen_at, facts) ON app.service_heartbeats TO {media}",
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.notifications WHERE kind = 'SYSTEM_HEALTH') THEN
                RAISE EXCEPTION 'people were warned about the system: roll forward, or restore from backup';
            END IF;
        END;
        $$
        """
    )
    _notification_kinds(OLD_NOTIFICATION_KINDS)
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION app.{function}")
    op.execute("DROP TABLE app.system_records, app.service_heartbeats")
