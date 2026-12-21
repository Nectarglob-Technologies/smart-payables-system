"""Invoices by email against your local database: the fake mailbox, a folder of .eml files.

Run with: scripts\\test.ps1 -Integration
"""

import uuid
from email.message import EmailMessage
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.fake import FakeInvoiceExtractor
from app.core.users import CompanyContext
from app.integrations.mail.fake import FakeMailbox
from app.integrations.storage.local import LocalFolderStorage
from app.samples.invoices import SAMPLES, fresh_copy, render
from app.services import email_intake
from app.services.invoices import review
from app.services.invoices.extraction import extract_document
from tests.test_invoices_db import (  # noqa: F401 - fixtures
    KEY,
    _invoice_id,
    company,
    connection,
    session,
    storage,
)

pytestmark = pytest.mark.db

RULES = email_intake.Rules(allowed={"pdf", "jpg", "png", "tiff"}, max_bytes=20 << 20,
                           min_image_bytes=10 << 10)  # fmt: skip
LOGO = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def _email(folder: Path, name: str, sender: str, *files: tuple[str, bytes], logo: bool = False,
           message_id: str | None = None) -> Path:  # fmt: skip
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "ap-invoices@example.com"
    m["Subject"] = f"Invoice {name}"
    m["Message-ID"] = message_id or f"<{name}-{uuid.uuid4().hex}@test>"
    m["Date"] = "Thu, 17 Dec 2026 10:00:00 +0530"
    m.set_content("Please find the invoice attached.")
    for filename, content in files:
        m.add_attachment(content, maintype="application", subtype="octet-stream", filename=filename)
    if logo:
        m.add_attachment(LOGO, maintype="image", subtype="png", filename="logo.png",
                         disposition="inline", cid="<logo@x>")  # fmt: skip
    path = folder / "inbox" / f"{name}.eml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(m))
    return path


def _pdf(code: str, suffix: str) -> bytes:
    return render(fresh_copy(SAMPLES[code], suffix)).pdf


def _messages(session: Session, company: CompanyContext) -> dict[str, dict]:  # type: ignore[type-arg]
    return {m["subject"]: m for m in email_intake.list_messages(session, company)}


def test_an_email_with_an_invoice_is_read_and_moved_to_processed(
    session: Session, storage: LocalFolderStorage, company: CompanyContext, tmp_path: Path
) -> None:
    box = FakeMailbox(tmp_path / "mail")
    _email(box.folder, "one", "Billing <billing@punefasteners.example>",
           ("BC.pdf", _pdf("BC", "m1")), ("invoice.pdf.exe", b"MZ\x90 program"),
           ("scan.jpg", _pdf("A", "m2")), logo=True)  # fmt: skip
    result = email_intake.poll(session, company, box, storage, RULES)
    assert result == {"processed": 1}
    assert not list((box.folder / "inbox").glob("*.eml"))
    assert len(list((box.folder / "Processed").glob("*.eml"))) == 1

    message = _messages(session, company)["Invoice one"]
    assert message["status"] == "processed" and message["moved_to"] == "Processed"
    assert message["sender_known"] and message["sender_vendor"] == "Pune Fasteners Pvt Ltd"
    outcomes = {a["file_name"]: (a["outcome"], a["reason"]) for a in message["attachments"]}
    assert outcomes["BC.pdf"] == ("accepted", None)
    assert outcomes["scan.jpg"][0] == "accepted"  # a PDF named .jpg: taken as the PDF it is
    assert outcomes["invoice.pdf.exe"][0] == "refused"
    assert outcomes["logo.png"] == ("ignored", "inline image in the email (logo or signature)")
    assert "Some files were not taken" in message["reason"]

    documents = session.execute(
        text("SELECT original_filename, source_channel, sender_email FROM pay.document "
             "WHERE company_id = :c ORDER BY original_filename"),
        {"c": company.company_id},
    ).all()  # fmt: skip
    assert [(d.original_filename, d.source_channel) for d in documents] == [
        ("BC.pdf", "email"), ("scan.pdf", "email"),
    ]  # fmt: skip
    assert documents[0].sender_email == "billing@punefasteners.example"
    queued = session.execute(
        text("SELECT count(*) FROM pay.job WHERE job_type = 'invoice.extract' "
             "AND company_id = :c"), {"c": company.company_id},
    ).scalar_one()  # fmt: skip
    assert queued == 2


def test_rejected_failed_and_never_read_twice(
    session: Session, storage: LocalFolderStorage, company: CompanyContext, tmp_path: Path
) -> None:
    box = FakeMailbox(tmp_path / "mail")
    _email(box.folder, "nothing", "someone@gmail.com", logo=True)
    _email(box.folder, "word", "someone@gmail.com", ("invoice.docx", b"PK\x03\x04 word"))
    _email(box.folder, "locked", "accounts@apexsteel.example",
           ("locked.pdf", b"%PDF-1.7\n1 0 obj\n<< /Encrypt 5 0 R >>\n%%EOF"))  # fmt: skip
    result = email_intake.poll(session, company, box, storage, RULES)
    assert result == {"rejected": 2, "failed": 1}
    messages = _messages(session, company)
    assert messages["Invoice nothing"]["reason"].startswith("Only logos, signatures")
    assert "not an allowed file type: DOCX" in messages["Invoice word"]["reason"]
    assert not messages["Invoice word"]["sender_known"]  # gmail: anyone
    assert "password-protected" in messages["Invoice locked"]["reason"]
    assert messages["Invoice locked"]["moved_to"] == "Failed"

    # someone moves an email back into the inbox: it's moved again, never read twice
    again = next((box.folder / "Rejected").glob("word*.eml"))
    again.replace(box.folder / "inbox" / again.name)
    assert email_intake.poll(session, company, box, storage, RULES) == {"moved_again": 1}
    count = session.execute(
        text("SELECT count(*) FROM pay.email_message WHERE company_id = :c"),
        {"c": company.company_id},
    ).scalar_one()
    assert count == 3


def test_the_same_file_twice_and_the_sender_check_on_the_invoice(
    session: Session, storage: LocalFolderStorage, company: CompanyContext, tmp_path: Path
) -> None:
    box = FakeMailbox(tmp_path / "mail")
    pdf = _pdf("BC", "m3")
    _email(box.folder, "first", "billing@punefasteners.example", ("BC.pdf", pdf))
    _email(box.folder, "resent", "lookalike@punefasteners-in.example", ("BC.pdf", pdf))
    email_intake.poll(session, company, box, storage, RULES)
    messages = _messages(session, company)
    assert messages["Invoice resent"]["status"] == "rejected"  # nothing new in it
    assert messages["Invoice resent"]["reason"].startswith("Already received, nothing new")
    (file,) = messages["Invoice resent"]["attachments"]
    assert file["outcome"] == "duplicate" and "Already uploaded" in file["reason"]

    # the invoice read from the first email: its sender is Pune Fasteners' address
    document_id = session.execute(
        text("SELECT id FROM pay.document WHERE company_id = :c"), {"c": company.company_id}
    ).scalar_one()
    extract_document(session, storage=storage, extractor=FakeInvoiceExtractor(), company=company,
                     document_id=document_id, bank_key=KEY)  # fmt: skip
    invoice_id = _invoice_id(session, document_id)
    check = email_intake.sender_check(session, invoice_id)
    assert check is not None and check.outcome == "pass"
    shown = review.detail(session, company, invoice_id)["email"]
    assert shown["sender_email"] == "billing@punefasteners.example"
    assert shown["sender_matches_vendor"]

    # the same invoice as if it came from a look-alike address: a warning, not a block
    session.execute(
        text("UPDATE pay.email_message SET sender_email = 'lookalike@punefasteners-in.example',"
             " sender_known = false, sender_vendor_id = NULL WHERE company_id = :c"),
        {"c": company.company_id},
    )  # fmt: skip
    check = email_intake.sender_check(session, invoice_id)
    assert check is not None and check.outcome == "warn"
    assert "Unknown sender: lookalike@punefasteners-in.example" in check.message
    assert email_intake.sender_check(session, uuid.uuid4()) is None  # uploaded, not emailed
