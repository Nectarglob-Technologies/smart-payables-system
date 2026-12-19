"""Invoices by email: the mailbox intake.

- email_message: each email the intake handled (sender, subject, received, what became of
  it: processed / rejected / failed, and whether the sender is a known vendor address)
- email_attachment: each attachment and its outcome (accepted / duplicate / ignored /
  refused / failed), with the document it became
- document.email_message_id: the email a document came from (source_channel 'email',
  which the schema already allows)
- job schedule "email-poll" (every 5 minutes) is created by the worker itself

Revision ID: 0017_email_intake
Revises: 0016_tds_credit_memos_imports
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017_email_intake"
down_revision: str | None = "0016_tds_credit_memos_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE pay.email_message (
            id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id            uuid NOT NULL REFERENCES pay.tenant(id),
            company_id           uuid NOT NULL REFERENCES pay.company(id),
            mailbox              text NOT NULL,
            provider_message_id  text,
            internet_message_id  text NOT NULL,
            sender_email         citext,
            sender_name          text,
            subject              text,
            received_at          timestamptz,
            status               text NOT NULL DEFAULT 'processing' CHECK (status IN (
                                     'processing', 'processed', 'rejected', 'failed')),
            reason               text,
            sender_known         boolean NOT NULL DEFAULT false,
            sender_vendor_id     uuid REFERENCES pay.vendor(id),
            moved_to             text,          -- folder in the mailbox; NULL = not moved yet
            created_at           timestamptz NOT NULL DEFAULT now(),
            updated_at           timestamptz NOT NULL DEFAULT now(),
            UNIQUE (company_id, internet_message_id)
        )
    """)
    op.execute(
        "CREATE INDEX ix_email_message_received ON pay.email_message (company_id, received_at DESC)"
    )
    op.execute("""
        CREATE TABLE pay.email_attachment (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email_message_id  uuid NOT NULL REFERENCES pay.email_message(id) ON DELETE CASCADE,
            file_name         text NOT NULL,
            content_type      text,
            size_bytes        bigint,
            outcome           text NOT NULL CHECK (outcome IN (
                                  'accepted', 'duplicate', 'ignored', 'refused', 'failed')),
            reason            text,
            document_id       uuid REFERENCES pay.document(id),
            created_at        timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX ix_email_attachment_message ON pay.email_attachment (email_message_id)"
    )
    op.execute(
        "ALTER TABLE pay.document ADD COLUMN email_message_id uuid REFERENCES pay.email_message(id)"
    )
    # grants: the default privileges in sql/03_grants.sql cover the new tables


def downgrade() -> None:
    op.execute("ALTER TABLE pay.document DROP COLUMN email_message_id")
    op.execute("DROP TABLE pay.email_attachment")
    op.execute("DROP TABLE pay.email_message")
    op.execute("DELETE FROM pay.job_schedule WHERE name = 'email-poll'")
