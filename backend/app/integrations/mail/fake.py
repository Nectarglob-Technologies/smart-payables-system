"""A fake mailbox for tests and demos: a folder of .eml files (MAIL_PROVIDER=fake).

    <MAIL_FAKE_FOLDER>/inbox/*.eml          new emails (oldest file first)
    <MAIL_FAKE_FOLDER>/Processed|Rejected|Failed/   where handled emails are moved

scripts\\fake_mail.ps1 writes emails with sample invoices attached into inbox. Any .eml saved
from Outlook works too.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from app.integrations.mail.base import (
    Folder,
    MailAttachment,
    MailError,
    MailMessage,
    OutgoingMail,
)


class FakeMailbox:
    def __init__(self, folder: Path, address: str = "ap-invoices@example.com") -> None:
        self.folder = folder
        self.address = address
        self.inbox = folder / "inbox"

    def new_messages(self, limit: int) -> list[MailMessage]:
        self.inbox.mkdir(parents=True, exist_ok=True)
        files = sorted(self.inbox.glob("*.eml"), key=lambda p: (p.stat().st_mtime, p.name))
        return [read_eml(path) for path in files[:limit]]

    def move(self, message: MailMessage, folder: Folder) -> None:
        source = self.inbox / message.id
        if not source.exists():
            raise MailError(f"{message.id} is no longer in the inbox")
        target = self.folder / folder
        target.mkdir(parents=True, exist_ok=True)
        destination = target / source.name
        if destination.exists():  # the same file name handled before: keep both
            destination = target / f"{source.stem}-{datetime.now(UTC):%H%M%S%f}{source.suffix}"
        source.replace(destination)

    def send_mail(self, mail: OutgoingMail) -> None:
        """Notifications (NOTIFY_PROVIDER=fake): written into <folder>\\Sent as .eml files,
        which open in Outlook with a double-click."""
        from email.utils import format_datetime, make_msgid

        message = EmailMessage()
        message["From"] = self.address
        message["To"] = ", ".join(mail.to)
        message["Subject"] = mail.subject
        message["Date"] = format_datetime(datetime.now(UTC))
        message["Message-ID"] = make_msgid(domain="smart-payables.local")
        for name, value in mail.headers.items():
            message[name] = value
        message.set_content("This email needs an HTML viewer.")
        message.add_alternative(mail.html, subtype="html")
        sent = self.folder / "Sent"
        sent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        (sent / f"{stamp}.eml").write_bytes(bytes(message))


def read_eml(path: Path) -> MailMessage:
    raw = path.read_bytes()
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    if not isinstance(parsed, EmailMessage):  # pragma: no cover - policy.default always is
        raise MailError(f"{path.name} is not an email")
    name, address = parseaddr(str(parsed.get("From", "")))
    date = parsed.get("Date")
    try:
        received = parsedate_to_datetime(str(date)) if date else None
    except (TypeError, ValueError):
        received = None
    if received is None:
        received = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    if received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    return MailMessage(
        id=path.name,
        internet_message_id=str(parsed.get("Message-ID", "") or f"<{path.name}@fake-mailbox>"),
        sender_email=address.lower(),
        sender_name=name,
        subject=str(parsed.get("Subject", "") or ""),
        received_at=received,
        attachments=list(_attachments(parsed)),
    )


def _attachments(message: EmailMessage) -> list[MailAttachment]:
    out = []
    for part in message.walk():
        if part.is_multipart():
            continue
        name = part.get_filename()
        disposition = (part.get_content_disposition() or "").lower()
        if part.get_content_type() == "message/rfc822":
            out.append(MailAttachment(name or "attached email", "message/rfc822", 0, kind="item"))
            continue
        if not name and disposition != "attachment":
            continue  # the email's own text or HTML body
        payload = part.get_payload(decode=True)
        content = payload if isinstance(payload, bytes) else b""
        inline = disposition == "inline" or (
            disposition != "attachment" and part.get("Content-ID") is not None
        )
        out.append(
            MailAttachment(
                name=name or "attachment",
                content_type=part.get_content_type(),
                size=len(content),
                is_inline=inline,
                load=_constant(content),
            )
        )
    return out


def _constant(data: bytes) -> Callable[[], bytes]:
    return lambda: data
