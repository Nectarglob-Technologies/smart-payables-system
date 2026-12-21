"""What the email intake needs from a mailbox, whichever provider (MAIL_PROVIDER)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

Folder = Literal["Processed", "Rejected", "Failed"]
FOLDERS: tuple[Folder, ...] = ("Processed", "Rejected", "Failed")


class MailError(RuntimeError):
    """The mailbox couldn't be read or changed (sign-in, permissions, network)."""


@dataclass
class MailAttachment:
    name: str
    content_type: str
    size: int
    is_inline: bool = False
    kind: Literal["file", "item", "reference"] = "file"  # item = an attached email
    # The bytes are read only for attachments the intake keeps (they can be large)
    load: Callable[[], bytes] | None = field(default=None, repr=False)

    def content(self) -> bytes:
        if self.load is None:
            raise MailError(f"Attachment {self.name} has no content")
        return self.load()


@dataclass
class MailMessage:
    id: str  # the provider's id (Graph changes it when the email is moved)
    internet_message_id: str  # stays the same: our key against processing twice
    sender_email: str
    sender_name: str
    subject: str
    received_at: datetime
    attachments: list[MailAttachment]


class Mailbox(Protocol):
    address: str

    def new_messages(self, limit: int) -> list[MailMessage]:
        """The oldest emails still in the inbox, up to limit."""
        ...

    def move(self, message: MailMessage, folder: Folder) -> None:
        """Moves the email out of the inbox into Processed, Rejected or Failed."""
        ...


@dataclass
class OutgoingMail:
    """A notification email (the job "notify.send" sends it)."""

    to: list[str]
    subject: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)  # e.g. X-SP-Team


class MailSender(Protocol):
    address: str

    def send_mail(self, mail: OutgoingMail) -> None: ...
