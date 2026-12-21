"""Reads an uploaded document and saves it as an invoice to review (job "invoice.extract").

document -> extractor (fake / Azure) -> clean values -> find vendor, our GSTIN, items
-> invoice + lines + one extracted_field per value (raw text, clean value, confidence, position,
   where it came from)

B1: Azure's full answer is saved next to the document (extraction_run.raw_result_blob_path),
so it can be read again without a new call; the e-invoice QR's signature is checked; the
vendor is found by GSTIN, then PAN, then name (never by bank account); Azure pages per day
are capped (AZURE_DI_DAILY_PAGE_CAP: over it, the document waits for the next day).

Bank account numbers printed on invoices are never stored: only a fingerprint (same method
as for BC vendor bank accounts, so A5 can compare them) and the last 4 digits.
"""

import json
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai import einvoice_qr
from app.ai.base import ExtractedInvoice, Field, InvoiceExtractor
from app.core.users import CompanyContext
from app.integrations.storage.base import DocumentStorage
from app.services.bc_sync.mapping import bank_fingerprint, gstin_problem
from app.services.exceptions import service as exceptions
from app.services.invoices import learning
from app.services.invoices import normalize as n
from app.services.invoices import sql as q

ZERO = Decimal("0.00")
AZURE = "azure_document_intelligence"
QR_UNCHECKED_CONFIDENCE = 0.9  # read from the QR, but no IRP key to check its signature
QR_INVALID_CONFIDENCE = 0.4  # the QR's signature doesn't match: don't trust what it says
DEFER_SECONDS = 3600  # daily page cap reached: look again in an hour (the count is per day)
VendorMatch = tuple[uuid.UUID | None, str | None]  # vendor id, how it was found


@dataclass(frozen=True)
class SavedInvoice:
    invoice_id: uuid.UUID
    status: str
    vendor_found: bool
    duplicate_of: str | None  # invoice number of the existing invoice


def extract_document(
    session: Session,
    *,
    storage: DocumentStorage,
    extractor: InvoiceExtractor,
    company: CompanyContext,
    document_id: uuid.UUID,
    bank_key: bytes,
    qr_keys: list[Any] | None = None,
    daily_page_cap: int = 0,
) -> dict[str, Any]:
    """Runs one extraction. On failure the document shows "failed" (and the job retries)."""
    document = session.execute(
        text(q.GET_DOCUMENT), {"document_id": document_id, "company_id": company.company_id}
    ).first()
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    existing = session.execute(text(q.INVOICE_FOR_DOCUMENT), {"document_id": document_id}).first()
    if existing is not None:
        return {"skipped": "already extracted", "invoice_id": str(existing.id)}
    if _provider(extractor) == AZURE and daily_page_cap > 0:
        used = session.execute(
            text(q.AZURE_PAGES_TODAY), {"company_id": company.company_id}
        ).scalar_one()
        if int(used) >= daily_page_cap:
            return {"deferred": f"Azure daily page limit reached ({used}/{daily_page_cap})"}

    _set_document(session, document_id, "extracting")
    run_id = session.execute(
        text(q.START_EXTRACTION), {"document_id": document_id, "provider": _provider(extractor)}
    ).scalar_one()
    session.commit()  # the screen shows "Extracting" while the AI works

    try:
        content = storage.read(document.blob_path)
        result = extractor.extract(content, filename=document.original_filename)
        raw_path = None
        if result.raw is not None:  # kept, so it can be read again without paying (ai-replay)
            raw_path = storage.save(
                json.dumps(result.raw, default=str).encode("utf-8"),
                filename=f"{document_id}-{run_id}.azure.json",
            ).path
        saved = save_result(
            session, company, document_id, run_id, result, bank_key, qr_keys=qr_keys
        )
        session.execute(
            text(q.FINISH_EXTRACTION),
            {
                "run_id": run_id,
                "status": "succeeded",
                "model_id": result.model_id,
                "pages": result.pages,
                "error": None,
                "raw_path": raw_path,
                "notes": json.dumps(list(result.notes)),
            },
        )
        kind = "not_an_invoice" if saved is None else result.document_kind
        _set_document(session, document_id, "extracted", kind, result.pages)
        session.commit()
    except Exception as exc:
        session.rollback()
        error = f"{type(exc).__name__}: {exc}"[:2000]
        session.execute(
            text(q.FAIL_RUNNING_EXTRACTIONS), {"document_id": document_id, "error": error}
        )
        _set_document(session, document_id, "failed")
        session.commit()
        raise

    if saved is None:
        return {"document": "not an invoice"}
    return {
        "invoice_id": str(saved.invoice_id),
        "status": saved.status,
        "vendor_found": saved.vendor_found,
        "confidence": round(result.confidence, 2),
    }


def save_result(
    session: Session,
    company: CompanyContext,
    document_id: uuid.UUID,
    run_id: uuid.UUID | None,
    result: ExtractedInvoice,
    bank_key: bytes,
    *,
    qr_keys: list[Any] | None = None,
) -> SavedInvoice | None:
    """Saves an extraction as an invoice in "needs_review". None if it isn't an invoice."""
    if result.document_kind == "not_an_invoice":
        return None
    result = our_gstin_as_buyer(session, company.company_id, result)
    result, qr_signature = check_qr(result, qr_keys or [])
    f = result.get
    vendor_gstin = n.clean_code(f("vendor_gstin").value)
    buyer_gstin = n.clean_code(f("buyer_gstin").value)
    vendor_name = n.clean(f("vendor_name").value)
    vendor_id, vendor_match = match_vendor(
        session, company.company_id, vendor_gstin, vendor_name, n.clean_code(f("vendor_pan").value)
    )
    printed: dict[tuple[Any, ...], str | None] = {}
    if vendor_id is not None:  # B4b: what people taught us about this vendor's invoices
        result, printed = learning.apply(session, vendor_id, result)
        f = result.get
        vendor_gstin = n.clean_code(f("vendor_gstin").value)
        buyer_gstin = n.clean_code(f("buyer_gstin").value)
    buyer_id = find_buyer(session, company.company_id, buyer_gstin)
    account = n.digits(f("bank_account_no").value)
    account_hash, last4 = bank_fingerprint(account, bank_key) if account else (None, None)
    ifsc = n.clean_code(f("bank_ifsc").value)
    invoice_no = n.clean(f("invoice_no").value)
    invoice_date = n.parse_date(f("invoice_date").value)
    document_type = result.document_kind

    duplicate = None
    if vendor_id and invoice_no and invoice_date:
        duplicate = find_same_invoice(
            session, company.company_id, vendor_id, document_type, invoice_no, invoice_date, None
        )
    values: dict[str, Any] = {
        "company_id": company.company_id,
        "document_id": document_id,
        "vendor_id": vendor_id,
        "buyer_gst_registration_id": buyer_id,
        "document_type": document_type,
        "vendor_name_printed": vendor_name,
        "vendor_gstin": vendor_gstin,
        "buyer_gstin": buyer_gstin,
        "invoice_no": invoice_no,
        "invoice_date": invoice_date,
        "due_date": n.parse_date(f("due_date").value),
        "po_reference": n.clean(f("po_reference").value),
        "place_of_supply_state": valid_state(session, n.state_code(f("place_of_supply").value)),
        "supply_type": supply_type(vendor_gstin, buyer_gstin),
        "irn": _irn(f("irn").value),
        "bank_account_hash": account_hash,
        "bank_account_last4": last4,
        "bank_ifsc": ifsc,
        "extraction_confidence": round(Decimal(str(result.confidence)), 4),
        "status": "duplicate" if duplicate else "needs_review",
        "created_by": None,
    }
    for name in (
        "taxable_amount",
        "cgst_amount",
        "sgst_amount",
        "igst_amount",
        "cess_amount",
        "round_off",
        "grand_total",
    ):
        values[name] = n.parse_money(f(name).value) or ZERO
    invoice_id = _uuid(session.execute(text(q.INSERT_INVOICE), values).scalar_one())
    session.execute(
        text(q.SET_READ_RESULT),
        {
            "invoice_id": invoice_id,
            "irn_status": qr_signature
            if qr_signature in ("verified", "invalid")
            else "not_checked",
            "vendor_match": vendor_match,
        },
    )

    session.execute(
        text(q.SET_KIND),
        {
            "invoice_id": invoice_id,
            "currency": n.currency(f("currency").value) or "INR",
            "reverse_charge": n.yes(f("reverse_charge").value),
            "handwritten": result.handwritten,
        },
    )

    for name, fld in result.fields.items():
        shown = n.mask_account(account) if name == "bank_account_no" else fld.value
        if ("header", name) in printed:  # learned: keep what was printed, to undo
            shown = printed[("header", name)]
        _field(
            session, invoice_id, None, run_id, name, fld, shown, _normal(name, fld.value, values)
        )

    for line_no, line in enumerate(result.lines, start=1):
        g = line.get
        taxes = {
            k: n.parse_money(g(k).value) or ZERO
            for k in ("cgst_amount", "sgst_amount", "igst_amount", "cess_amount")
        }
        taxable = n.parse_money(g("taxable_amount").value) or ZERO
        item_code = n.clean(g("item_code").value)
        description = n.clean(g("description").value) or ""
        line_values = {
            "invoice_id": invoice_id,
            "line_no": line_no,
            "description": description,
            "item_code_printed": item_code,
            "item_id": find_item(session, company.company_id, item_code, description),
            "hsn_sac_code": (n.clean_code(g("hsn_sac_code").value) or "")[:8] or None,
            "qty": n.parse_number(g("qty").value),
            "uom": n.clean(g("uom").value),
            "unit_price": n.parse_number(g("unit_price").value),
            "taxable_amount": taxable,
            "gst_rate": n.parse_percent(g("gst_rate").value),
            **taxes,
            "line_total": n.parse_money(g("line_total").value) or taxable + sum(taxes.values()),
        }
        line_id = _uuid(session.execute(text(q.INSERT_LINE), line_values).scalar_one())
        for name, fld in line.fields.items():
            _field(
                session,
                invoice_id,
                line_id,
                run_id,
                name,
                fld,
                printed.get(("line", line_no - 1, name), fld.value),
                _normal(name, fld.value, {}),
            )

    if duplicate is not None:  # same vendor + number + year: for the AP manager to confirm
        reasons = {"same_number": True, "same_vendor": True, "same_financial_year": True}
        session.execute(
            text(q.SAVE_EXACT_DUPLICATE),
            {
                "invoice_id": invoice_id,
                "candidate_id": duplicate.id,
                "reasons": json.dumps(reasons),
            },
        )
        exceptions.open_exception(
            session,
            company.company_id,
            invoice_id,
            "duplicate",
            f"Same vendor, number and financial year as invoice {duplicate.invoice_no}, "
            "already in the system",
            source_table="duplicate_candidate",
        )
    if values["status"] == "needs_review":
        from app.services import notifications

        notifications.invoice_needs_review(session, company.company_id, invoice_id)
    return SavedInvoice(
        invoice_id,
        values["status"],
        vendor_id is not None,
        duplicate.invoice_no if duplicate else None,
    )


def create_blank_invoice(
    session: Session, company: CompanyContext, document_id: uuid.UUID
) -> uuid.UUID:
    """For manual entry: a document the AI couldn't read, or wrongly called "not an invoice"."""
    result = ExtractedInvoice("invoice", {}, [], provider="manual")
    saved = save_result(session, company, document_id, None, result, b"unused")
    if saved is None:  # can't happen: an "invoice" result is always saved
        raise RuntimeError("Blank invoice was not created")
    _set_document(session, document_id, "extracted", "invoice")
    return saved.invoice_id


# ------------------------------------------------------------------ lookups (also used by review)


def find_vendor(
    session: Session, company_id: uuid.UUID, gstin: str | None, name: str | None
) -> uuid.UUID | None:
    """The vendor's id (see match_vendor)."""
    return match_vendor(session, company_id, gstin, name)[0]


PAN_SHAPE = 10
NAME_TIEBREAK = 0.3  # several vendor codes share the PAN: the name must point to one of them


def match_vendor(
    session: Session,
    company_id: uuid.UUID,
    gstin: str | None,
    name: str | None,
    pan: str | None = None,
) -> VendorMatch:
    """Which BC vendor sent the invoice, and how we know (B1).

    1. GSTIN, exactly as in BC
    2. PAN: printed on the invoice, or inside the GSTIN (a vendor's new state registration
       not in BC yet). Several vendor codes may share a PAN (client requirement): then the
       most similar name decides; if it can't, a person chooses.
    3. the most similar name, if similar enough
    The bank account printed on the invoice is never used: it's only compared later (A5).
    """
    valid_gstin = bool(gstin) and not gstin_problem(gstin or "")
    if valid_gstin:
        row = session.execute(
            text(q.FIND_VENDOR_BY_GSTIN), {"company_id": company_id, "gstin": gstin}
        ).first()
        if row:
            return _uuid(row.id), "gstin"
    pans = [p for p in (pan, gstin[2:12] if valid_gstin and gstin else None) if p]
    for candidate in dict.fromkeys(pans):
        if len(candidate) != PAN_SHAPE:
            continue
        state = gstin[:2] if valid_gstin and gstin else None
        rows = session.execute(
            text(q.FIND_VENDORS_BY_PAN),
            {"company_id": company_id, "pan": candidate, "name": name, "state": state},
        ).all()
        if len(rows) == 1:
            return _uuid(rows[0].id), "pan"
        same_state = [r for r in rows if r.same_state]
        if len(same_state) == 1:  # B3: the code with a GSTIN in the invoice's state
            return _uuid(same_state[0].id), "pan"
        if len(rows) > 1:
            best, second = float(rows[0].score or 0), float(rows[1].score or 0)
            if best >= NAME_TIEBREAK and best > second:
                return _uuid(rows[0].id), "pan"
            return None, None  # same PAN on several vendor codes: a person picks
    if name:
        row = session.execute(
            text(q.FIND_VENDOR_BY_NAME), {"company_id": company_id, "name": name}
        ).first()
        if row:
            return _uuid(row.id), "name"
    return None, None


def check_qr(result: ExtractedInvoice, keys: list[Any]) -> tuple[ExtractedInvoice, str | None]:
    """Checks the e-invoice QR's signature and adjusts what was taken from the QR.

    verified: kept as read. Not checked (no IRP key configured): at most 0.9. Invalid: the
    QR's values are distrusted (red) and validation raises a high exception.
    """
    if not result.qr_token:
        return result, None
    signature = einvoice_qr.verify(result.qr_token, keys)
    if signature in ("verified", "not_signed"):
        suffix = " (QR signature verified)" if signature == "verified" else ""
        if not suffix:
            return result, signature
        cap, extra = 1.0, suffix
    elif signature == "not_checked":
        cap, extra = QR_UNCHECKED_CONFIDENCE, " (QR signature not checked: no IRP key set)"
    else:
        cap, extra = QR_INVALID_CONFIDENCE, " - but the QR's signature doesn't match"
    fields = {
        name: replace(fld, confidence=min(fld.confidence, cap), note=(fld.note or "") + extra)
        if fld.source == "qr"
        else fld
        for name, fld in result.fields.items()
    }
    return replace(result, fields=fields), signature


def our_gstin_as_buyer(
    session: Session, company_id: uuid.UUID, result: ExtractedInvoice
) -> ExtractedInvoice:
    """Moves our own GSTIN to buyer_gstin if the reader put it in vendor_gstin.

    On an invoice we receive, our GSTIN is always the buyer's. A reader can still mix them
    up when our GSTIN is printed first or the vendor's is missing. Left alone when both
    GSTINs are ours (a transfer between our own registrations).
    """
    vendor, buyer = result.fields.get("vendor_gstin"), result.fields.get("buyer_gstin")
    if vendor is None or find_buyer(session, company_id, n.clean_code(vendor.value)) is None:
        return result
    if buyer is not None and find_buyer(session, company_id, n.clean_code(buyer.value)):
        return result
    fields = {k: v for k, v in result.fields.items() if k not in ("vendor_gstin", "buyer_gstin")}
    fields["buyer_gstin"] = vendor
    if buyer is not None:
        fields["vendor_gstin"] = buyer
    return replace(result, fields=fields)


def find_buyer(session: Session, company_id: uuid.UUID, gstin: str | None) -> uuid.UUID | None:
    if not gstin:
        return None
    row = session.execute(
        text(q.FIND_BUYER_REGISTRATION), {"company_id": company_id, "gstin": gstin}
    ).first()
    return None if row is None else _uuid(row.id)


def find_item(
    session: Session, company_id: uuid.UUID, code: str | None, description: str
) -> uuid.UUID | None:
    if not code and not description:
        return None
    row = session.execute(
        text(q.FIND_ITEM), {"company_id": company_id, "code": code, "description": description}
    ).first()
    return None if row is None else _uuid(row.id)


def find_same_invoice(
    session: Session,
    company_id: uuid.UUID,
    vendor_id: uuid.UUID,
    document_type: str,
    invoice_no: str,
    invoice_date: Any,
    exclude_id: uuid.UUID | None,
) -> Any:
    return session.execute(
        text(q.FIND_SAME_INVOICE),
        {
            "company_id": company_id,
            "vendor_id": vendor_id,
            "document_type": document_type,
            "invoice_no": invoice_no,
            "invoice_date": invoice_date,
            "exclude_id": exclude_id,
        },
    ).first()


def valid_state(session: Session, code: str | None) -> str | None:
    if not code:
        return None
    row = session.execute(text(q.VALID_STATE), {"code": code}).first()
    return None if row is None else code


def supply_type(vendor_gstin: str | None, buyer_gstin: str | None) -> str | None:
    """Same state = intra-state (CGST + SGST); different = inter-state (IGST)."""
    if (
        not vendor_gstin
        or not buyer_gstin
        or gstin_problem(vendor_gstin)
        or gstin_problem(buyer_gstin)
    ):
        return None
    return "intra_state" if vendor_gstin[:2] == buyer_gstin[:2] else "inter_state"


# ------------------------------------------------------------------ helpers


def _field(
    session: Session,
    invoice_id: uuid.UUID,
    line_id: uuid.UUID | None,
    run_id: uuid.UUID | None,
    name: str,
    fld: Field,
    raw: str | None,
    normalized: str | None,
) -> None:
    session.execute(
        text(q.INSERT_FIELD),
        {
            "invoice_id": invoice_id,
            "invoice_line_id": line_id,
            "extraction_run_id": run_id,
            "field_name": name,
            "raw_value": raw,
            "normalized_value": normalized,
            "confidence": round(Decimal(str(fld.confidence)), 4),
            "page_no": fld.page,
            "bounding_box": json.dumps(list(fld.box)) if fld.box else None,
            "source": fld.source,
            "note": fld.note,
        },
    )


def _normal(name: str, raw: str | None, saved: dict[str, Any]) -> str | None:
    """The clean value stored next to the raw text, for the review screen."""
    if raw is None:
        return None
    if name == "bank_account_no":
        return n.mask_account(n.digits(raw))
    if name in ("invoice_date", "due_date"):
        parsed = n.parse_date(raw)
        return parsed.isoformat() if parsed else None
    if name.endswith("_amount") or name in ("round_off", "grand_total", "line_total"):
        money = n.parse_money(raw)
        return None if money is None else str(money)
    if name in ("qty", "unit_price"):
        number = n.parse_number(raw)
        return None if number is None else str(number)
    if name == "gst_rate":
        rate = n.parse_percent(raw)
        return None if rate is None else str(rate)
    if name in ("vendor_gstin", "buyer_gstin", "bank_ifsc", "hsn_sac_code"):
        return n.clean_code(raw)
    if name == "place_of_supply":
        return n.state_code(raw)
    return n.clean(raw)


def _irn(value: str | None) -> str | None:
    code = n.clean_code(value)
    return code.lower() if code and len(code) == 64 else None


def _set_document(
    session: Session,
    document_id: uuid.UUID,
    status: str,
    document_type: str | None = None,
    page_count: int | None = None,
) -> None:
    session.execute(
        text(q.SET_DOCUMENT_STATE),
        {
            "document_id": document_id,
            "status": status,
            "document_type": document_type,
            "page_count": page_count,
        },
    )


def _provider(extractor: InvoiceExtractor) -> str:
    """extraction_run.provider: each extractor class says which it is."""
    return str(getattr(extractor, "provider", "azure_document_intelligence"))


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
