"""Background jobs: a job queue and repeating schedules, kept in PostgreSQL.

pay.job           one row per piece of background work (extract an invoice, sync BC, ...)
pay.job_schedule  repeating jobs (e.g. BC sync every 15 minutes); the worker enqueues them

The worker claims jobs with FOR UPDATE SKIP LOCKED, so several workers never take the same
job. In Azure (Stage B) the queue can move to Azure Service Bus behind the same interface.

Revision ID: 0003_job_queue
Revises: 0002_hsn_codes_from_bc
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_job_queue"
down_revision: str | None = "0002_hsn_codes_from_bc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE pay.job (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id    uuid REFERENCES pay.company(id),
            job_type      text NOT NULL,
            payload       jsonb NOT NULL DEFAULT '{}',
            status        text NOT NULL DEFAULT 'queued'
                          CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            attempts      smallint NOT NULL DEFAULT 0,
            max_attempts  smallint NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
            run_after     timestamptz NOT NULL DEFAULT now(),
            dedupe_key    text,
            locked_by     text,
            locked_at     timestamptz,
            started_at    timestamptz,
            finished_at   timestamptz,
            result        jsonb,
            last_error    text,
            created_by    uuid REFERENCES pay.app_user(id),
            created_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_job_due ON pay.job (run_after) WHERE status = 'queued'")
    op.execute("CREATE INDEX ix_job_created ON pay.job (created_at DESC)")
    # The same work (e.g. "sync BC") can't be queued twice while one is waiting or running.
    op.execute(
        "CREATE UNIQUE INDEX ux_job_dedupe ON pay.job (dedupe_key) "
        "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')"
    )
    op.execute(
        """
        CREATE TABLE pay.job_schedule (
            name              text PRIMARY KEY,
            job_type          text NOT NULL,
            payload           jsonb NOT NULL DEFAULT '{}',
            interval_seconds  integer NOT NULL CHECK (interval_seconds >= 60),
            enabled           boolean NOT NULL DEFAULT true,
            next_run_at       timestamptz NOT NULL DEFAULT now(),
            last_run_at       timestamptz
        )
        """
    )
    # Tables created by pay_owner get pay_app/pay_readonly grants from the default privileges
    # set in sql/03_grants.sql, so no GRANT is needed here.


def downgrade() -> None:
    op.execute("DROP TABLE pay.job_schedule")
    op.execute("DROP TABLE pay.job")
