"""Picks the mailbox from settings (MAIL_PROVIDER in backend/.env)."""

from app.core.config import Settings
from app.integrations.mail.base import Mailbox, MailSender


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


def get_sender(settings: Settings) -> MailSender | None:
    """Where notifications go out from (NOTIFY_PROVIDER); None = notifications off."""
    if settings.notify_provider == "none":
        return None
    address = settings.notify_sender or settings.mail_mailbox
    if settings.notify_provider == "fake":
        from app.integrations.mail.fake import FakeMailbox

        return FakeMailbox(settings.mail_fake_root, address or "smart-payables@example.com")
    from app.integrations.mail.graph import GraphMailbox

    return GraphMailbox(settings, address=address)
