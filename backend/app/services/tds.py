"""TDS: the tax we deduct when we pay a vendor (B6b).

Each line gets a TDS section from the rule table tds_sections (Income-tax Act 2025, section
393; by SAC code and whether the vendor is an individual/HUF, read from the PAN). Tax can
change it on the review screen. We send only the section to BC: BC works out the amount,
because it knows the vendor's totals for the year and the thresholds. After posting, BC's TDS
is compared with what we expected.

Not here: goods (no TDS unless the company adds a row, e.g. for purchase of goods), imports and
other payments to non-residents, lower-deduction certificates.
"""

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.rules.engine import RuleError
from app.rules.service import decide, get_rule
from app.services import audit
from app.services.exceptions import service as exceptions

RULE_KEY = "tds_sections"
NO_PAN_RATE = Decimal(20)  # no PAN: the higher rate (BC applies it from the vendor card)
TOLERANCE = Decimal("1.00")
CENT = Decimal("0.01")

LINES = """
SELECT l.id, l.line_no, l.description, l.hsn_sac_code, l.taxable_amount, l.tds_section,
       l.tds_rate, l.tds_nature, l.tds_source
FROM pay.invoice_line l WHERE l.invoice_id = :invoice_id ORDER BY l.line_no
"""
INVOICE = """
SELECT i.id, i.vendor_id, i.currency, i.exchange_rate, i.tds_amount, i.erp_tds_amount,
       i.erp_posted_document_no, v.pan, v.gst_vendor_type, v.name AS vendor_name
FROM pay.invoice i LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.id = :invoice_id AND i.company_id = :company_id
"""
SET_LINE = """
UPDATE pay.invoice_line
SET tds_section = :section, tds_rate = :rate, tds_nature = :nature, tds_source = :source
WHERE id = :line_id
"""
SET_TOTAL = """
UPDATE pay.invoice SET tds_section = :section, tds_rate = :rate, tds_amount = :amount,
    updated_at = now()
WHERE id = :invoice_id
"""
SET_ERP_TDS = "UPDATE pay.invoice SET erp_tds_amount = :tds WHERE id = :invoice_id"


def payee_type(pan: str | None) -> str:
    """The PAN's 4th letter says who the vendor is: P (person) or H (HUF) = 'individual'."""
    code = (pan or "").strip().upper()
    return "individual" if len(code) >= 4 and code[3] in "PH" else "other"


def applies(invoice: Any) -> bool:
    """No TDS suggestion for imports or invoices in a foreign currency (non-residents)."""
    return (invoice.currency or "INR") == "INR" and invoice.gst_vendor_type != "import"


def suggest(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Decimal | None:
    """Fills the section of every line Tax hasn't set by hand, and the expected TDS."""
    invoice = _invoice(session, company, invoice_id)
    if invoice is None:
        return None
    payee = payee_type(invoice.pan)
    for line in session.execute(text(LINES), {"invoice_id": invoice_id}).all():
        if line.tds_source == "manual":
            continue
        row: dict[str, Any] = {}
        code = str(line.hsn_sac_code or "")
        if applies(invoice) and code.startswith("99"):
            try:
                found = decide(
                    session, company.company_id, RULE_KEY,
                    {"sac": code[:6], "sac4": code[:4], "payee": payee},
                )  # fmt: skip
            except (LookupError, RuleError):
                found = None
            row = found if isinstance(found, dict) else {}
        section = str(row.get("section") or "") or None
        session.execute(
            text(SET_LINE),
            {"line_id": line.id, "section": section,
             "rate": Decimal(str(row.get("rate") or 0)) if section else None,
             "nature": row.get("nature") if section else None,
             "source": "rule" if section else None},
        )  # fmt: skip
    return _total(session, invoice)


def set_line(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    line_no: int,
    section: str | None,
    *,
    automatic: bool,
    actor: audit.Actor,
) -> dict[str, Any]:
    """Tax's choice for one line: a section from the rule table, none (no TDS), or back to
    the rule table's suggestion (automatic)."""
    invoice = _invoice(session, company, invoice_id)
    if invoice is None:
        raise LookupError("Invoice not found")
    rows = session.execute(text(LINES), {"invoice_id": invoice_id}).all()
    line = next((r for r in rows if r.line_no == line_no), None)
    if line is None:
        raise LookupError(f"Line {line_no} not found")
    before = {"section": line.tds_section, "source": line.tds_source}
    if automatic:
        session.execute(
            text(SET_LINE),
            {"line_id": line.id, "section": None, "rate": None, "nature": None, "source": None},
        )
        suggest(session, company, invoice_id)
    else:
        known = {s["section"]: s for s in sections(session, company.company_id)}
        if section and section not in known:
            raise ValueError(f"TDS section {section} is not in the rule table tds_sections")
        chosen = known.get(section or "")
        session.execute(
            text(SET_LINE),
            {"line_id": line.id, "section": section or None,
             "rate": Decimal(str(chosen["rate"])) if chosen else None,
             "nature": chosen["nature"] if chosen else None, "source": "manual"},
        )  # fmt: skip
        _total(session, invoice)
    audit.record(session, actor, "invoice.tds_changed", "invoice", invoice_id,
                 before=before, after={"line_no": line_no, "section": section,
                                       "automatic": automatic})  # fmt: skip
    return summary(session, company, invoice_id)


def sections(session: Session, company_id: uuid.UUID) -> list[dict[str, Any]]:
    """The sections in the published rule table (for the review screen's choice)."""
    try:
        content = get_rule(session, company_id, RULE_KEY).content
    except LookupError:
        return []
    out: dict[str, dict[str, Any]] = {}
    for node in content.get("nodes", []):
        for rule in (node.get("content") or {}).get("rules", []):
            section = _plain(rule.get("out_section"))
            if section and section not in out:
                out[section] = {
                    "section": section,
                    "nature": _plain(rule.get("out_nature")),
                    "rate": float(rule.get("out_rate") or 0),
                    "old_section": _plain(rule.get("out_oldSection")),
                }
    return list(out.values())


def summary(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> dict[str, Any]:
    invoice = _invoice(session, company, invoice_id)
    if invoice is None:
        raise LookupError("Invoice not found")
    lines = session.execute(text(LINES), {"invoice_id": invoice_id}).all()
    warnings = []
    if not applies(invoice):
        warnings.append(
            "Import / foreign currency: TDS on payments to non-residents isn't suggested; "
            "Tax decides it in BC"
        )
    elif any(line.tds_section for line in lines) and not invoice.pan:
        warnings.append(
            f"{invoice.vendor_name or 'The vendor'} has no PAN in BC: BC will deduct TDS at "
            f"{NO_PAN_RATE}%. Ask the vendor for the PAN and add it to the vendor card."
        )
    return {
        "lines": [
            {"line_no": line.line_no, "description": line.description,
             "sac": line.hsn_sac_code, "taxable": str(line.taxable_amount),
             "section": line.tds_section,
             "rate": str(line.tds_rate) if line.tds_rate is not None else None,
             "nature": line.tds_nature, "source": line.tds_source}
            for line in lines
        ],
        "expected": str(invoice.tds_amount) if invoice.tds_amount is not None else None,
        "in_bc": str(invoice.erp_tds_amount) if invoice.erp_tds_amount is not None else None,
        "payee": payee_type(invoice.pan),
        "warnings": warnings,
        "sections": sections(session, company.company_id),
    }  # fmt: skip


def compare(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, bc_tds: Decimal
) -> None:
    """After posting: BC's TDS vs what we expected. BC deducting nothing is fine (below the
    yearly threshold); a different amount goes to Tax."""
    session.execute(text(SET_ERP_TDS), {"tds": bc_tds, "invoice_id": invoice_id})
    invoice = _invoice(session, company, invoice_id)
    if invoice is None:
        return
    expected = Decimal(invoice.tds_amount or 0)
    if Decimal(bc_tds) == 0 or abs(Decimal(bc_tds) - expected) <= TOLERANCE:
        return
    exceptions.open_exception(
        session,
        company.company_id,
        invoice_id,
        "tds",
        f"BC deducted TDS of Rs {bc_tds} on the posted invoice {invoice.erp_posted_document_no}, "
        f"but we expected Rs {expected}: check the TDS section on the lines and the vendor's "
        "PAN, assessee code and allowed sections in BC",
    )


def _total(session: Session, invoice: Any) -> Decimal:
    """The TDS we expect BC to deduct (taxable x rate; no PAN: 20%), and the main section."""
    lines = session.execute(text(LINES), {"invoice_id": invoice.id}).all()
    amount = Decimal(0)
    by_section: dict[str, Decimal] = {}
    rates: dict[str, Decimal] = {}
    for line in lines:
        if not line.tds_section:
            continue
        rate = Decimal(line.tds_rate or 0) if invoice.pan else NO_PAN_RATE
        amount += Decimal(line.taxable_amount) * rate / 100
        by_section[line.tds_section] = by_section.get(line.tds_section, Decimal(0)) + Decimal(
            line.taxable_amount
        )
        rates.setdefault(line.tds_section, rate)
    main = max(by_section, key=lambda k: by_section[k]) if by_section else None
    total = amount.quantize(CENT, rounding=ROUND_HALF_UP) if main else None
    session.execute(
        text(SET_TOTAL),
        {"section": main, "rate": rates.get(main) if main else None, "amount": total,
         "invoice_id": invoice.id},
    )  # fmt: skip
    return total if total is not None else Decimal(0)


def _invoice(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    return session.execute(
        text(INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()


def _plain(cell: Any) -> str:
    value = str(cell or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value
