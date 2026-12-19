"""Picks the mailbox from settings (MAIL_PROVIDER in backend/.env)."""

from app.core.config import Settings
from app.integrations.mail.base import Mailbox


def get_mailbox(settings: Settings) -> Mailbox | None:
    """None when email intake is switched off (MAIL_PROVIDER=none)."""
    if settings.mail_provider == "none":
        return None
    if settings.mail_provider == "fake":
        from app.integrations.mail.fake import FakeMailbox

        return FakeMailbox(
            settings.mail_fake_root, settings.mail_mailbox or "ap-invoices@example.com"
        )
    from app.integrations.mail.graph import GraphMailbox

    return GraphMailbox(settings)
