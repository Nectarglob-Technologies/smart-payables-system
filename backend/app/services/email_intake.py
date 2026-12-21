"""Invoices by email: reads the invoice mailbox and turns allowed attachments into documents.

Every 5 minutes (job "email.poll", or "Check mailbox now" on the Email intake tab):

1. the oldest emails still in the inbox (MAIL_BATCH_SIZE at a time)
2. each attachment: inline images (logos, signatures), small images and attached emails are
   skipped; the rest must be an allowed type (MAIL_ALLOWED_TYPES), checked by the file's
   CONTENT, not its name, and at most MAIL_MAX_FILE_MB; a password-protected PDF fails
3. an accepted file goes through the same path as an upload on the Invoices tab (storage,
   exact-copy check, AI reading); the invoice that comes out of it is reviewed as usual
4. the email is moved out of the inbox: Processed (at least one new invoice file),
   Rejected (no new invoice file: none allowed, or all received before) or Failed (a file
   couldn't be read: a technical problem to look at)

Each email is handled once (its Internet Message-ID is kept). The sender is compared with the
vendors' email addresses from BC: an unknown sender is processed but flagged (on the Email
intake tab, and as a check on the invoice: "email_sender").
"""

import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.users import CompanyContext
from app.integrations.mail.base import Folder, MailAttachment, Mailbox, MailError, MailMessage
from app.integrations.storage.base import DocumentStorage
from app.services import audit
from app.services.invoices import intake
from app.services.validation import checks

# Domains anyone can have an address at: a vendor's address there says nothing about others
PUBLIC_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com",
    "live.com", "msn.com", "rediffmail.com", "icloud.com", "aol.com", "zoho.com", "proton.me",
    "protonmail.com",
}  # fmt: skip
EXTENSIONS = {"pdf": ".pdf", "jpg": ".jpg", "png": ".png", "tiff": ".tiff"}
IMAGES = {"jpg", "png", "tiff"}
FOLDER_OF: dict[str, Folder] = {
    "processed": "Processed", "rejected": "Rejected", "failed": "Failed",
}  # fmt: skip

FIND_MESSAGE = """
SELECT id, status, moved_to FROM pay.email_message
WHERE company_id = :company_id AND internet_message_id = :internet_message_id
"""
INSERT_MESSAGE = """
INSERT INTO pay.email_message
    (tenant_id, company_id, mailbox, provider_message_id, internet_message_id, sender_email,
     sender_name, subject, received_at, sender_known, sender_vendor_id)
VALUES (:tenant_id, :company_id, :mailbox, :provider_message_id, :internet_message_id,
        :sender_email, :sender_name, :subject, :received_at, :sender_known,
        CAST(:sender_vendor_id AS uuid))
RETURNING id
"""
INSERT_ATTACHMENT = """
INSERT INTO pay.email_attachment
    (email_message_id, file_name, content_type, size_bytes, outcome, reason, document_id)
VALUES (:email_message_id, :file_name, :content_type, :size_bytes, :outcome, :reason,
        CAST(:document_id AS uuid))
"""
FINISH_MESSAGE = """
UPDATE pay.email_message SET status = :status, reason = :reason, updated_at = now()
WHERE id = :id
"""
SET_MOVED = """
UPDATE pay.email_message SET moved_to = :folder, provider_message_id = :provider_message_id,
    updated_at = now()
WHERE id = :id
"""
VENDOR_BY_EMAIL = """
SELECT id, name FROM pay.vendor
WHERE company_id = :company_id AND lower(email) = lower(:address)
ORDER BY is_blocked, erp_no LIMIT 1
"""
VENDORS_BY_DOMAIN = """
SELECT id, name FROM pay.vendor
WHERE company_id = :company_id AND lower(split_part(email, '@', 2)) = lower(:domain)
"""
LIST_MESSAGES = """
SELECT m.id, m.mailbox, m.sender_email, m.sender_name, m.subject, m.received_at, m.status,
       m.reason, m.sender_known, v.name AS sender_vendor, m.moved_to, m.created_at
FROM pay.email_message m LEFT JOIN pay.vendor v ON v.id = m.sender_vendor_id
WHERE m.company_id = :company_id
ORDER BY m.received_at DESC NULLS LAST, m.created_at DESC
LIMIT :limit
"""
LIST_ATTACHMENTS = """
SELECT a.email_message_id, a.file_name, a.content_type, a.size_bytes, a.outcome, a.reason,
       a.document_id, i.id AS invoice_id, i.invoice_no, i.status AS invoice_status
FROM pay.email_attachment a
LEFT JOIN pay.invoice i ON i.document_id = a.document_id AND i.status <> 'cancelled'
WHERE a.email_message_id = ANY(CAST(:ids AS uuid[]))
ORDER BY a.created_at
"""
EMAIL_OF_INVOICE = """
SELECT m.sender_email, m.sender_name, m.subject, m.received_at, m.sender_known,
       m.sender_vendor_id, sv.name AS sender_vendor, i.vendor_id, v.name AS vendor_name,
       v.email AS vendor_email
FROM pay.invoice i
JOIN pay.document d ON d.id = i.document_id
JOIN pay.email_message m ON m.id = d.email_message_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.vendor sv ON sv.id = m.sender_vendor_id
WHERE i.id = :invoice_id
"""


@dataclass(frozen=True)
class Rules:
    allowed: set[str]
    max_bytes: int
    min_image_bytes: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "Rules":
        return cls(
            allowed=settings.mail_allowed,
            max_bytes=settings.mail_max_file_mb * 1024 * 1024,
            min_image_bytes=settings.mail_min_image_kb * 1024,
        )


def poll(
    session: Session,
    company: CompanyContext,
    mailbox: Mailbox,
    storage: DocumentStorage,
    rules: Rules,
    batch_size: int = 25,
) -> dict[str, Any]:
    """Handles the emails waiting in the inbox. Each email is committed on its own."""
    counts: Counter[str] = Counter()
    problems: list[str] = []
    for message in mailbox.new_messages(batch_size):
        known = session.execute(
            text(FIND_MESSAGE),
            {"company_id": company.company_id, "internet_message_id": message.internet_message_id},
        ).first()
        if known is not None and known.status != "processing":
            # handled before but still in the inbox (the move failed, or someone moved it
            # back): only move it again; never read it twice
            _move(session, mailbox, message, known.id, FOLDER_OF[known.status], problems)
            session.commit()
            counts["moved_again"] += 1
            continue
        email_id = known.id if known is not None else _insert(session, company, mailbox, message)
        status = handle(session, company, storage, rules, message, email_id)
        session.commit()
        counts[status] += 1
        _move(session, mailbox, message, email_id, FOLDER_OF[status], problems)
        session.commit()
    result: dict[str, Any] = dict(counts)
    if problems:
        result["problems"] = problems
    if counts:
        audit.record(session, audit.system_actor(company, "job"), "email.poll", "mailbox",
                     None, after=result)  # fmt: skip
        session.commit()
    return result


def handle(
    session: Session,
    company: CompanyContext,
    storage: DocumentStorage,
    rules: Rules,
    message: MailMessage,
    email_id: uuid.UUID,
) -> str:
    """The attachments of one email; returns its status: processed, rejected or failed."""
    outcomes: Counter[str] = Counter()
    reasons: list[str] = []
    for attachment in message.attachments:
        outcome, reason, document_id = _attachment(
            session, company, storage, rules, message, email_id, attachment
        )
        outcomes[outcome] += 1
        if outcome in ("refused", "failed", "duplicate"):
            reasons.append(f"{attachment.name}: {reason}")
        session.execute(
            text(INSERT_ATTACHMENT),
            {"email_message_id": email_id, "file_name": attachment.name[:250],
             "content_type": attachment.content_type, "size_bytes": attachment.size or None,
             "outcome": outcome, "reason": reason, "document_id": document_id},
        )  # fmt: skip
    if outcomes["accepted"]:
        status, reason = "processed", None
        if reasons:
            reason = "Some files were not taken: " + "; ".join(reasons)
    elif outcomes["failed"]:
        status, reason = "failed", "; ".join(reasons)
    elif outcomes["duplicate"]:  # nothing new in it: rejected, saying where the invoice is
        status = "rejected"
        reason = "Already received, nothing new: " + "; ".join(reasons)
    else:
        status = "rejected"
        reason = "; ".join(reasons) if reasons else "No attachment: nothing to read"
        if not reasons and message.attachments:
            reason = "Only logos, signatures or other inline images: no invoice file"
    session.execute(text(FINISH_MESSAGE), {"id": email_id, "status": status, "reason": reason})
    audit.record(
        session, audit.system_actor(company, "job"), "email.received", "email_message", email_id,
        after={"from": message.sender_email, "subject": message.subject, "status": status,
               "files": dict(outcomes)},
    )  # fmt: skip
    return status


def file_kind(content: bytes) -> str | None:
    """What the file really is, by its first bytes: pdf, jpg, png, tiff or None."""
    if content.startswith(b"%PDF"):
        return "pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    return None


def sender_check(session: Session, invoice_id: uuid.UUID) -> checks.Result | None:
    """For an invoice that came by email: is the sender one of this vendor's addresses in
    BC? Not blocking: a warning to look twice (fake invoices are often sent from
    look-alike addresses)."""
    row = session.execute(text(EMAIL_OF_INVOICE), {"invoice_id": invoice_id}).first()
    if row is None:
        return None
    sender = str(row.sender_email or "")
    if row.vendor_id is None:
        return None  # the vendor check deals with an unknown vendor
    if row.sender_vendor_id == row.vendor_id or _same_address(sender, row.vendor_email):
        return checks.passed("email_sender", f"Sent from {sender}, an address of {row.vendor_name}")
    if row.sender_known and row.sender_vendor:
        return checks.warned(
            "email_sender",
            f"Sent from {sender}, an address of another vendor ({row.sender_vendor}), not of "
            f"{row.vendor_name}: check the invoice is genuine",
            sender=sender,
        )
    return checks.warned(
        "email_sender",
        f"Unknown sender: {sender} is not {row.vendor_name}'s email address in BC: check the "
        "invoice is genuine before approving (or add the address to the vendor in BC)",
        sender=sender,
    )


def for_invoice(session: Session, invoice_id: uuid.UUID) -> dict[str, Any] | None:
    """For the invoice screen: "Received by email from …"."""
    row = session.execute(text(EMAIL_OF_INVOICE), {"invoice_id": invoice_id}).first()
    if row is None:
        return None
    matches = row.vendor_id is not None and (
        row.sender_vendor_id == row.vendor_id or _same_address(row.sender_email, row.vendor_email)
    )
    return {
        "sender_email": row.sender_email,
        "sender_name": row.sender_name,
        "subject": row.subject,
        "received_at": row.received_at.isoformat() if row.received_at else None,
        "sender_known": bool(row.sender_known),
        "sender_matches_vendor": bool(matches),
    }


def list_messages(
    session: Session, company: CompanyContext, limit: int = 100
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(LIST_MESSAGES), {"company_id": company.company_id, "limit": limit}
    ).all()
    files: dict[Any, list[dict[str, Any]]] = {}
    if rows:
        for a in session.execute(text(LIST_ATTACHMENTS), {"ids": [str(r.id) for r in rows]}):
            files.setdefault(a.email_message_id, []).append(
                {"file_name": a.file_name, "content_type": a.content_type,
                 "size_bytes": a.size_bytes, "outcome": a.outcome, "reason": a.reason,
                 "invoice_id": str(a.invoice_id) if a.invoice_id else None,
                 "invoice_no": a.invoice_no, "invoice_status": a.invoice_status}
            )  # fmt: skip
    return [
        {"id": str(r.id), "mailbox": r.mailbox, "sender_email": r.sender_email,
         "sender_name": r.sender_name, "subject": r.subject,
         "received_at": r.received_at.isoformat() if r.received_at else None,
         "status": r.status, "reason": r.reason, "sender_known": r.sender_known,
         "sender_vendor": r.sender_vendor, "moved_to": r.moved_to,
         "attachments": files.get(r.id, [])}
        for r in rows
    ]  # fmt: skip


# ------------------------------------------------------------------ helpers


def _insert(
    session: Session, company: CompanyContext, mailbox: Mailbox, message: MailMessage
) -> uuid.UUID:
    vendor_id, known = _sender(session, company, message.sender_email)
    return uuid.UUID(
        str(
            session.execute(
                text(INSERT_MESSAGE),
                {"tenant_id": company.tenant_id, "company_id": company.company_id,
                 "mailbox": mailbox.address, "provider_message_id": message.id,
                 "internet_message_id": message.internet_message_id[:900],
                 "sender_email": message.sender_email or None,
                 "sender_name": message.sender_name[:200] or None,
                 "subject": message.subject[:500] or None, "received_at": message.received_at,
                 "sender_known": known, "sender_vendor_id": vendor_id},
            ).scalar_one()
        )
    )  # fmt: skip


def _sender(session: Session, company: CompanyContext, address: str) -> tuple[str | None, bool]:
    """(vendor id, known): the vendor whose BC email is this address, or whose email domain
    it shares (not gmail.com and the like). Several vendors on one domain: known, no vendor."""
    if not address or "@" not in address:
        return None, False
    exact = session.execute(
        text(VENDOR_BY_EMAIL), {"company_id": company.company_id, "address": address}
    ).first()
    if exact is not None:
        return str(exact.id), True
    domain = address.rsplit("@", 1)[1].lower()
    if domain in PUBLIC_DOMAINS:
        return None, False
    same = session.execute(
        text(VENDORS_BY_DOMAIN), {"company_id": company.company_id, "domain": domain}
    ).all()
    if len(same) == 1:
        return str(same[0].id), True
    return None, bool(same)


def _same_address(sender: Any, vendor_email: Any) -> bool:
    a, b = str(sender or "").lower(), str(vendor_email or "").lower()
    if not a or not b or "@" not in a or "@" not in b:
        return False
    if a == b:
        return True
    domain = a.rsplit("@", 1)[1]
    return domain == b.rsplit("@", 1)[1] and domain not in PUBLIC_DOMAINS


def _attachment(
    session: Session,
    company: CompanyContext,
    storage: DocumentStorage,
    rules: Rules,
    message: MailMessage,
    email_id: uuid.UUID,
    attachment: MailAttachment,
) -> tuple[str, str | None, str | None]:
    """(outcome, reason, document id) for one attachment."""
    if attachment.kind == "item":
        return "refused", "an attached email: forward the invoice file itself", None
    if attachment.kind == "reference":
        return "refused", "a link to a cloud file: attach the file itself", None
    if attachment.is_inline:
        return "ignored", "inline image in the email (logo or signature)", None
    if attachment.size and attachment.size > rules.max_bytes:
        return "refused", f"larger than {rules.max_bytes // (1024 * 1024)} MB", None
    try:
        content = attachment.content()
    except (MailError, OSError) as exc:
        return "failed", f"couldn't download it: {exc}", None
    if not content:
        return "refused", "the file is empty", None
    if len(content) > rules.max_bytes:
        return "refused", f"larger than {rules.max_bytes // (1024 * 1024)} MB", None
    kind = file_kind(content)
    if kind is None or kind not in rules.allowed:
        allowed = ", ".join(sorted(t.upper() for t in rules.allowed))
        what = PurePosixPath(attachment.name).suffix.lstrip(".").upper() or attachment.content_type
        actual = f" (the content is {kind.upper()})" if kind else ""
        return (
            "refused",
            f"not an allowed file type: {what or 'unknown'}{actual}; allowed: {allowed}",
            None,
        )
    if kind in IMAGES and len(content) < rules.min_image_bytes:
        return "ignored", "small image (logo or signature)", None
    if kind == "pdf" and b"/Encrypt" in content[-4096:] + content[:4096]:
        return "failed", "password-protected PDF: ask the vendor for an unprotected copy", None
    stem = PurePosixPath(attachment.name.replace("\\", "/")).stem or "attachment"
    name = f"{stem}{EXTENSIONS[kind]}"  # the extension of what the file really is
    stored = intake.store(
        session, storage, company, name, content,
        actor=audit.system_actor(company, "job"), sender_email=message.sender_email or None,
        source_channel="email", email_message_id=email_id,
        source_ref=message.internet_message_id[:500],
    )  # fmt: skip
    document_id = str(stored.document_id) if stored.document_id else None
    if stored.outcome == "uploaded":
        return "accepted", None, document_id
    if stored.outcome == "duplicate":
        return "duplicate", stored.message, document_id
    return "refused", stored.message, None


def _move(
    session: Session,
    mailbox: Mailbox,
    message: MailMessage,
    email_id: uuid.UUID,
    folder: Folder,
    problems: list[str],
) -> None:
    try:
        mailbox.move(message, folder)
    except MailError as exc:  # stays in the inbox; the next run only moves it
        problems.append(f"{message.subject or message.internet_message_id}: not moved ({exc})")
        return
    session.execute(
        text(SET_MOVED),
        {"id": email_id, "folder": folder, "provider_message_id": message.id},
    )
