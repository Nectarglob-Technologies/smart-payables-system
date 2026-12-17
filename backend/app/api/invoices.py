"""Invoice intake and review endpoints (A4)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.deps import SessionDep, SettingsDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.integrations.storage.factory import get_storage
from app.services import audit
from app.services.invoices import intake, review
from app.services.invoices import sql as q
from app.services.matching import service as matching

router = APIRouter(prefix="/api/v1", tags=["invoices"])

# Who may upload, correct and submit; who may also do the manager actions.
ReviewerDep = Annotated[CurrentUser, Depends(require_roles("ap_clerk", "ap_manager"))]
ManagerDep = Annotated[CurrentUser, Depends(require_roles("ap_manager"))]
MAX_FILES = 20


class UploadOut(BaseModel):
    filename: str
    outcome: str
    message: str
    document_id: uuid.UUID | None


class InboxRow(BaseModel):
    document_id: uuid.UUID
    original_filename: str
    received_at: datetime
    document_status: str
    document_type: str
    invoice_id: uuid.UUID | None
    invoice_status: str | None
    invoice_no: str | None
    invoice_date: date | None
    grand_total: Decimal | None
    extraction_confidence: Decimal | None
    vendor_name: str | None
    vendor_no: str | None
    last_error: str | None
    payment_hold: bool | None
    validation_outcome: str | None
    open_exceptions: int | None


class FieldChange(BaseModel):
    field: str
    value: str | None
    line_no: int | None = None


class SendBack(BaseModel):
    reason: str | None = None


class PoLinePick(BaseModel):
    po_line_id: uuid.UUID | None  # None = back to automatic


class Done(BaseModel):
    ok: bool = True
    message: str
    invoice_id: uuid.UUID | None = None
    line_no: int | None = None


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Turns a ReviewError into the right HTTP answer."""
    try:
        return fn(*args, **kwargs)
    except review.ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/invoices/upload", response_model=list[UploadOut])
def upload(
    files: list[UploadFile], session: SessionDep, settings: SettingsDep, user: ReviewerDep
) -> list[UploadOut]:
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=422, detail=f"At most {MAX_FILES} files at a time")
    storage = get_storage(settings)
    out = []
    for upload_file in files:
        content = upload_file.file.read(intake.MAX_FILE_MB * 1024 * 1024 + 1)
        result = intake.upload(session, storage, user, upload_file.filename or "upload", content)
        session.commit()  # each file on its own: one bad file doesn't stop the others
        out.append(UploadOut(**result.__dict__))
    return out


@router.get("/invoices", response_model=list[InboxRow])
def inbox(session: SessionDep, user: UserDep, limit: int = 200) -> list[InboxRow]:
    rows = session.execute(
        text(q.LIST_INBOX), {"company_id": user.company.company_id, "limit": min(limit, 1000)}
    )
    return [InboxRow.model_validate(r, from_attributes=True) for r in rows]


class InvoiceLookup(BaseModel):
    invoice_id: uuid.UUID
    status: str
    document_type: str
    invoice_no: str | None
    invoice_date: date | None
    grand_total: Decimal | None
    vendor_no: str
    erp_document_no: str | None
    erp_posted_document_no: str | None
    payment_hold: bool | None


@router.get("/invoices/lookup", response_model=list[InvoiceLookup])
def lookup_invoice(
    session: SessionDep, user: UserDep, vendor_no: str, invoice_no: str
) -> list[InvoiceLookup]:
    """Invoices with this vendor code and number ("INV-778" = "INV/778"), newest first (A9).

    For pages inside the ERP (e.g. a BC vendor card showing an invoice's status).
    """
    rows = session.execute(
        text(q.LOOKUP_INVOICE),
        {"company_id": user.company.company_id, "vendor_no": vendor_no, "invoice_no": invoice_no},
    )
    return [InvoiceLookup.model_validate(r, from_attributes=True) for r in rows]


@router.get("/invoices/{invoice_id}")
def invoice_detail(invoice_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    data: dict[str, Any] = _run(review.detail, session, user.company, invoice_id)
    return data


class BillOfEntryIn(BaseModel):
    boe_no: str
    boe_date: date
    port_code: str | None = None
    assessable_value: Decimal = Decimal(0)
    basic_customs_duty: Decimal = Decimal(0)
    social_welfare_surcharge: Decimal = Decimal(0)
    igst_paid: Decimal = Decimal(0)


def _customs(fn: Any, *args: Any) -> Any:
    from app.services.invoices import customs

    try:
        return fn(*args)
    except customs.CustomsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/invoices/{invoice_id}/bill-of-entry")
def get_bill_of_entry(
    invoice_id: uuid.UUID, session: SessionDep, user: UserDep
) -> dict[str, Any] | None:
    """B4: the Bill of Entry of an import (None if not entered yet)."""
    from app.services.invoices import customs

    result: dict[str, Any] | None = _customs(customs.get, session, user, invoice_id)
    return result


@router.put("/invoices/{invoice_id}/bill-of-entry")
def save_bill_of_entry(
    invoice_id: uuid.UUID, body: BillOfEntryIn, session: SessionDep, user: UserDep
) -> dict[str, Any]:
    """B4: link the Bill of Entry (customs): the IGST paid on it is the GST credit."""
    from app.services.invoices import customs

    saved: dict[str, Any] = _customs(customs.save, session, user, invoice_id, body.model_dump())
    session.commit()
    return saved


class TdsIn(BaseModel):
    section: str | None = Field(default=None, max_length=20)  # None/"" = no TDS on this line
    automatic: bool = False  # back to the rule table's suggestion


TDS_EDIT_ROLES = ("tax", "ap_manager")
TDS_OPEN = ("needs_review", "validating", "exception", "pending_approval")


@router.get("/invoices/{invoice_id}/tds")
def get_tds(invoice_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    """B6b: the TDS section of each line (suggested or set by Tax) and the TDS expected."""
    from app.services import tds

    try:
        return tds.summary(session, user.company, invoice_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/invoices/{invoice_id}/lines/{line_no}/tds")
def set_tds(
    invoice_id: uuid.UUID, line_no: int, body: TdsIn, session: SessionDep, user: UserDep
) -> dict[str, Any]:
    """B6b: Tax changes a line's TDS section (or none, or back to automatic)."""
    from app.services import audit, tds

    if not user.has_any_role(*TDS_EDIT_ROLES):
        raise HTTPException(status_code=403, detail="Only Tax and the AP manager can change TDS")
    status = session.execute(
        text("SELECT status FROM pay.invoice WHERE id = :i AND company_id = :c"),
        {"i": invoice_id, "c": user.company.company_id},
    ).scalar()
    if status is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if status not in TDS_OPEN:
        raise HTTPException(status_code=409, detail=f"Invoice is '{status}': TDS is fixed")
    try:
        result = tds.set_line(
            session, user.company, invoice_id, line_no, body.section or None,
            automatic=body.automatic, actor=audit.actor_for(user),
        )  # fmt: skip
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return result


@router.get("/documents/{document_id}/file")
def document_file(
    document_id: uuid.UUID, session: SessionDep, settings: SettingsDep, user: UserDep
) -> Response:
    doc = session.execute(
        text(q.GET_DOCUMENT), {"document_id": document_id, "company_id": user.company.company_id}
    ).first()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    content = get_storage(settings).read(doc.blob_path)
    safe_name = doc.original_filename.replace('"', "")
    return Response(
        content,
        media_type=doc.content_type,
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.post("/invoices/{invoice_id}/fields", response_model=Done)
def correct_field(
    invoice_id: uuid.UUID,
    change: FieldChange,
    session: SessionDep,
    settings: SettingsDep,
    user: ReviewerDep,
) -> Done:
    _run(
        review.correct_field,
        session,
        user,
        invoice_id,
        change.field,
        change.value,
        change.line_no,
        bank_key=settings.bank_hash_key_bytes(),
    )
    session.commit()
    return Done(message="Saved")


@router.post("/invoices/{invoice_id}/lines", response_model=Done)
def add_line(invoice_id: uuid.UUID, session: SessionDep, user: ReviewerDep) -> Done:
    line_no = _run(review.add_line, session, user, invoice_id)
    session.commit()
    return Done(message=f"Line {line_no} added", line_no=line_no)


@router.delete("/invoices/{invoice_id}/lines/{line_no}", response_model=Done)
def delete_line(
    invoice_id: uuid.UUID, line_no: int, session: SessionDep, user: ReviewerDep
) -> Done:
    _run(review.delete_line, session, user, invoice_id, line_no)
    session.commit()
    return Done(message=f"Line {line_no} deleted")


@router.post("/invoices/{invoice_id}/submit", response_model=Done)
def submit(invoice_id: uuid.UUID, session: SessionDep, user: ReviewerDep) -> Done:
    _run(review.submit, session, user, invoice_id)
    session.commit()
    return Done(message="Submitted: the invoice goes to validation")


@router.post("/invoices/{invoice_id}/send-back", response_model=Done)
def send_back(invoice_id: uuid.UUID, body: SendBack, session: SessionDep, user: ManagerDep) -> Done:
    _run(review.send_back, session, user, invoice_id, body.reason)
    session.commit()
    return Done(message="Sent back to review")


@router.post("/documents/{document_id}/not-invoice", response_model=Done)
def not_invoice(document_id: uuid.UUID, session: SessionDep, user: ManagerDep) -> Done:
    _run(review.mark_not_invoice, session, user, document_id)
    session.commit()
    return Done(message="Marked as not an invoice")


@router.post("/documents/{document_id}/retry", response_model=Done)
def retry(document_id: uuid.UUID, session: SessionDep, user: ManagerDep) -> Done:
    _run(review.retry_extraction, session, user, document_id)
    session.commit()
    return Done(message="Reading it again")


@router.post("/documents/{document_id}/manual", response_model=Done)
def manual(document_id: uuid.UUID, session: SessionDep, user: ReviewerDep) -> Done:
    invoice_id = _run(review.enter_manually, session, user, document_id)
    session.commit()
    return Done(message="Blank invoice created: type in the values", invoice_id=invoice_id)


@router.post("/invoices/{invoice_id}/lines/{line_no}/po-line", response_model=Done)
def pick_po_line(
    invoice_id: uuid.UUID,
    line_no: int,
    body: PoLinePick,
    session: SessionDep,
    user: Annotated[CurrentUser, Depends(require_roles("ap_clerk", "ap_manager", "purchase"))],
) -> Done:
    """Match this invoice line to a PO line chosen by a person (or back to automatic)."""
    inv = _run(review.load_invoice, session, user.company, invoice_id)
    if inv.status not in ("exception", "pending_approval"):
        raise HTTPException(
            status_code=409, detail=f"Invoice is '{inv.status}': it isn't being matched"
        )
    try:
        matching.pick_po_line(session, user.company, invoice_id, line_no, body.po_line_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.po_line_picked",
        "invoice",
        invoice_id,
        after={"line_no": line_no, "po_line_id": body.po_line_id},
    )
    session.commit()
    return Done(message="Matching again with your choice")
