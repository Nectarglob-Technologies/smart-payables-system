"""Upload: store the file, refuse exact copies, queue the extraction job."""

import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.integrations.storage.base import DocumentStorage
from app.jobs import queue
from app.services import audit
from app.services.invoices import sql as q

MAX_FILE_MB = 20
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
SIGNATURES = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG",),
    ".jpg": (b"\xff\xd8",),
    ".jpeg": (b"\xff\xd8",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}


@dataclass(frozen=True)
class UploadResult:
    filename: str
    outcome: Literal["uploaded", "duplicate", "rejected"]
    message: str
    document_id: uuid.UUID | None = None


def upload(
    session: Session,
    storage: DocumentStorage,
    user: CurrentUser,
    filename: str,
    content: bytes,
) -> UploadResult:
    """One file. The caller commits (one transaction per file)."""
    return store(
        session, storage, user.company, filename, content,
        actor=audit.actor_for(user), sender_email=user.email, created_by=user.id,
    )  # fmt: skip


def store(
    session: Session,
    storage: DocumentStorage,
    company: CompanyContext,
    filename: str,
    content: bytes,
    *,
    actor: audit.Actor,
    sender_email: str | None,
    created_by: uuid.UUID | None = None,
    source_channel: Literal["upload", "email"] = "upload",
    email_message_id: uuid.UUID | None = None,
    source_ref: str | None = None,
) -> UploadResult:
    """Stores a file as a document and queues its reading: an upload on the Invoices tab, or
    an attachment from the invoice mailbox (email intake)."""
    name = PurePosixPath(filename.replace("\\", "/")).name or "upload"
    problem = _problem(name, content)
    if problem:
        return UploadResult(name, "rejected", problem)

    stored = storage.save(content, filename=name)
    row = session.execute(
        text(q.INSERT_DOCUMENT),
        {
            "tenant_id": company.tenant_id,
            "company_id": company.company_id,
            "source_channel": source_channel,
            "source_ref": source_ref,
            "email_message_id": email_message_id,
            "sender_email": sender_email,
            "original_filename": name,
            "content_type": CONTENT_TYPES[PurePosixPath(name).suffix.lower()],
            "blob_path": stored.path,
            "sha256": stored.sha256,
            "size_bytes": stored.size_bytes,
        },
    ).first()
    if row is None:
        first = session.execute(
            text(q.FIND_DOCUMENT_BY_SHA), {"tenant_id": company.tenant_id, "sha256": stored.sha256}
        ).one()
        when = first.received_at.strftime("%d %b %Y %H:%M")
        what = f" as invoice {first.invoice_no}" if first.invoice_no else ""
        return UploadResult(
            name,
            "duplicate",
            f"Already uploaded on {when}{what} (file {first.original_filename})",
            first.id,
        )

    document_id = row.id
    queue.enqueue(
        session,
        "invoice.extract",
        {"document_id": str(document_id)},
        company_id=company.company_id,
        created_by=created_by,
        dedupe_key=f"invoice.extract:{document_id}",
    )
    audit.record(
        session,
        actor,
        "document.uploaded" if source_channel == "upload" else "document.received_by_email",
        "document",
        document_id,
        after={"filename": name, "size_bytes": stored.size_bytes, "sha256": stored.sha256,
               "source": source_channel, "sender": sender_email},
    )  # fmt: skip
    return UploadResult(name, "uploaded", "Uploaded: reading it now", document_id)


def _problem(name: str, content: bytes) -> str | None:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in CONTENT_TYPES:
        return f"File type {suffix or '(none)'} not accepted: use PDF, PNG, JPG or TIFF"
    if not content:
        return "The file is empty"
    if len(content) > MAX_FILE_MB * 1024 * 1024:
        return f"The file is larger than {MAX_FILE_MB} MB"
    if not content.startswith(SIGNATURES[suffix]):
        return f"The file content is not a real {suffix[1:].upper()} file"
    return None
