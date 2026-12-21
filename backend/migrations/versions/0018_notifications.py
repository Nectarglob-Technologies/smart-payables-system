"""Email notifications: every email the system sends (or would send), as a log and a queue.

A row is written in the same transaction as what it's about (an exception opened, an
approval asked for or decided, an invoice to review, an escalation); the job "notify.send"
sends the queued ones. team = the role it's for; intended_to = that team's addresses;
sent_to = where it really went (with NOTIFY_TEST_RECIPIENT: the tester's address).

Revision ID: 0018_notifications
Revises: 0017_email_intake
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_notifications"
down_revision: str | None = "0017_email_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE pay.notification (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id    uuid NOT NULL REFERENCES pay.company(id),
            event         text NOT NULL,
            team          text NOT NULL,
            intended_to   text[] NOT NULL DEFAULT '{}',
            sent_to       text[],
            subject       text NOT NULL,
            body_html     text NOT NULL,
            link          text,
            invoice_id    uuid REFERENCES pay.invoice(id),
            exception_id  uuid REFERENCES pay.invoice_exception(id),
            status        text NOT NULL DEFAULT 'queued' CHECK (status IN (
                              'queued', 'sent', 'failed', 'skipped')),
            reason        text,
            attempts      int NOT NULL DEFAULT 0,
            dedupe_key    text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            sent_at       timestamptz,
            UNIQUE (company_id, dedupe_key)
        )
    """)
    op.execute(
        "CREATE INDEX ix_notification_company ON pay.notification (company_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_notification_queued ON pay.notification (status) WHERE status = 'queued'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE pay.notification")
    op.execute("DELETE FROM pay.job_schedule WHERE name = 'notify-send'")
