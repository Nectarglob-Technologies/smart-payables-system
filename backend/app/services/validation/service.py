"""Runs all checks on a submitted invoice (job "invoice.validate").

1. collect the facts: invoice, lines, vendor, GST portal answer (cached), GST rates
2. run the checks (checks.py) + duplicates + bank change
3. save every result (validation_run / validation_result)
4. open an exception per failing type (routed by the rule table); close the ones now fixed
5. status: open exceptions -> "exception"; otherwise stays "validating" = validated, ready for
   matching (A6)
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.integrations.gsp.base import GstinInfo, GstPortal
from app.rules.engine import RuleError
from app.rules.service import decide
from app.services import audit, email_intake, tds
from app.services.bc_sync.mapping import gstin_problem
from app.services.exceptions import service as exceptions
from app.services.exceptions import sql as eq
from app.services.invoices import normalize as n
from app.services.invoices.extraction import find_vendor
from app.services.matching import service as matching
from app.services.validation import checks
from app.services.validation import sql as q
from app.services.validation.checks import Result

CHECKABLE = ("validating", "exception")
INDIA = timezone(timedelta(hours=5, minutes=30))


def today_in_india() -> date:
    return datetime.now(INDIA).date()


def validate_invoice(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    *,
    gst_portal: GstPortal,
    cache_hours: int = 24,
) -> dict[str, Any]:
    invoice = session.execute(
        text(q.GET_INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if invoice is None:
        raise LookupError(f"Invoice {invoice_id} not found")
    if invoice.status not in CHECKABLE:
        return {"skipped": f"invoice is '{invoice.status}'"}

    if invoice.vendor_id is None:  # the vendor may have been added in BC since
        vendor_id = find_vendor(
            session, company.company_id, invoice.vendor_gstin, invoice.vendor_name_printed
        )
        if vendor_id is not None:
            session.execute(text(q.SET_VENDOR), {"vendor_id": vendor_id, "invoice_id": invoice_id})
            invoice = session.execute(
                text(q.GET_INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
            ).one()

    run_id = session.execute(text(q.START_RUN), {"invoice_id": invoice_id}).scalar_one()
    lines = session.execute(text(q.GET_LINES), {"invoice_id": invoice_id}).all()
    vendor = _vendor(session, invoice.vendor_id)
    gstin_info = None
    if invoice.vendor_gstin and not gstin_problem(invoice.vendor_gstin):
        gstin_info = lookup_gstin(session, gst_portal, invoice.vendor_gstin, cache_hours)
    facts = checks.GstFacts(
        invoice, lines, vendor, gstin_info, _rates(session, lines),
        _pan_codes(session, company, invoice) if vendor is None else (),
        _rcm_services(session, company, lines),
        session.execute(text(q.BILL_OF_ENTRY), {"invoice_id": invoice_id}).first(),
    )  # fmt: skip

    results = checks.gst_checks(facts)
    rcm = checks.rcm_tax(facts)  # B4: GST we pay ourselves under reverse charge
    session.execute(
        text(q.SET_REVERSE_CHARGE),
        {"reverse_charge": rcm > 0 or bool(invoice.reverse_charge), "rcm_tax": rcm,
         "invoice_id": invoice_id},
    )  # fmt: skip
    tds.suggest(session, company, invoice_id)  # B6b: the TDS section of each line
    sender = email_intake.sender_check(session, invoice_id)  # invoices that came by email
    if sender is not None:
        results.append(sender)
    results += checks.order_checks(_order_facts(session, company, invoice, vendor))
    results += _duplicate_check(session, company, invoice)
    results += _bank_check(session, company, invoice, vendor)

    for r in results:
        session.execute(
            text(q.INSERT_RESULT),
            {
                "run_id": run_id,
                "invoice_id": invoice_id,
                "line_id": r.line_id,
                "check_code": r.check_code,
                "outcome": r.outcome,
                "severity": r.severity,
                "message": r.message,
                "details": json.dumps(r.details, default=str) if r.details else None,
            },
        )
    outcome = (
        "failed"
        if any(r.outcome == "fail" for r in results)
        else "warnings"
        if any(r.outcome == "warn" for r in results)
        else "passed"
    )
    session.execute(text(q.FINISH_RUN), {"outcome": outcome, "run_id": run_id})

    opened, cleared = _sync_exceptions(session, company, invoice_id, results)
    still_open = session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice_id}).all()
    status = "exception" if still_open else "validating"
    required = bool(gstin_info and gstin_info.e_invoice_enabled) or bool(
        vendor and vendor.e_invoice_applicable
    )
    if invoice.irn_status in ("verified", "invalid"):  # the QR signature, checked when read
        irn_status = invoice.irn_status
    elif not required:
        irn_status = "not_required"
    else:
        irn_status = "unverified" if invoice.irn else "missing"
    session.execute(
        text(q.SET_STATUS_AND_IRN),
        {"status": status, "irn_status": irn_status, "invoice_id": invoice_id},
    )
    if status == "validating":  # validated: on to matching (A6)
        matching.enqueue(session, company, invoice_id, None)
    audit.record(
        session,
        audit.system_actor(company, "job"),
        "invoice.validated",
        "invoice",
        invoice_id,
        after={"outcome": outcome, "opened": opened, "cleared": cleared, "status": status},
    )
    return {
        "outcome": outcome,
        "status": status,
        "exceptions_opened": opened,
        "exceptions_cleared": cleared,
    }


# ------------------------------------------------------------------ facts


def lookup_gstin(session: Session, portal: GstPortal, gstin: str, cache_hours: int) -> GstinInfo:
    """GST portal answer, reused from gstin_lookup if checked recently (calls cost money)."""
    row = session.execute(text(q.CACHED_GSTIN), {"gstin": gstin, "hours": cache_hours}).first()
    if row is not None:
        return GstinInfo(
            row.gstin,
            row.status,
            row.legal_name,
            row.trade_name,
            row.taxpayer_type,
            row.state_code,
            row.registration_date,
            row.cancellation_date,
            row.e_invoice_enabled,
            row.raw_response or {},
        )
    info = portal.lookup(gstin)
    session.execute(
        text(q.SAVE_GSTIN),
        {
            "gstin": info.gstin,
            "legal_name": info.legal_name,
            "trade_name": info.trade_name,
            "status": info.status,
            "taxpayer_type": info.taxpayer_type,
            "state_code": info.state_code
            if info.state_code and info.status != "not_found"
            else None,
            "registration_date": info.registration_date,
            "cancellation_date": info.cancellation_date,
            "e_invoice_enabled": info.e_invoice_enabled,
            "raw": json.dumps(info.raw, default=str),
        },
    )
    return info


def _vendor(session: Session, vendor_id: uuid.UUID | None) -> checks.VendorFacts | None:
    if vendor_id is None:
        return None
    row = session.execute(text(q.GET_VENDOR), {"vendor_id": vendor_id}).one()
    return checks.VendorFacts(
        row.id,
        row.erp_no,
        row.name,
        row.pan,
        frozenset(row.gstins or []),
        row.is_blocked,
        bool(getattr(row, "e_invoice_applicable", False)),
        str(getattr(row, "gst_vendor_type", None) or "registered"),
    )


def _rcm_services(
    session: Session, company: CompanyContext, lines: Sequence[Any]
) -> dict[str, checks.RcmService]:
    """B4: which of the invoice's SAC codes are under reverse charge (rule table
    reverse_charge_services)."""
    out: dict[str, checks.RcmService] = {}
    for code in {str(line.hsn_sac_code or "")[:6] for line in lines}:
        if not code.startswith("99"):
            continue
        try:
            row = decide(session, company.company_id, "reverse_charge_services", {"sac": code})
        except (LookupError, RuleError):
            return {}
        if isinstance(row, dict) and row.get("reverseCharge"):
            out[code] = checks.RcmService(
                str(row.get("service") or "Reverse charge service"),
                Decimal(str(row.get("gstRate") or 0)),
                bool(row.get("forwardChargeAllowed")),
            )
    return out


def _order_facts(
    session: Session, company: CompanyContext, invoice: Any, vendor: checks.VendorFacts | None
) -> checks.OrderFacts:
    """B3: the POs printed on the invoice, the vendor's open POs and its no-PO setting."""
    referenced = tuple(dict.fromkeys(n.po_numbers(invoice.po_reference)))
    pos = {}
    if referenced:
        for r in session.execute(
            text(q.PO_FACTS), {"company_id": company.company_id, "po_nos": list(referenced)}
        ):
            pos[str(r.po_no).upper()] = checks.PoFacts(
                r.po_no, r.vendor_id, r.vendor_no, r.status, r.order_date,
                frozenset(r.locations or []), frozenset(s.strip() for s in r.states or []),
            )  # fmt: skip
    open_pos, no_po = 0, False
    if vendor is not None:
        open_pos = int(
            session.execute(
                text(q.OPEN_PO_COUNT), {"company_id": company.company_id, "vendor_id": vendor.id}
            ).scalar_one()
        )
        no_po = bool(session.execute(text(q.NO_PO_NEEDED), {"vendor_id": vendor.id}).scalar())
    return checks.OrderFacts(invoice, vendor, today_in_india(), referenced, pos, open_pos, no_po)


def _pan_codes(session: Session, company: CompanyContext, invoice: Any) -> tuple[str, ...]:
    """B3: vendor not recognised: the BC codes that share the PAN inside its GSTIN."""
    gstin = invoice.vendor_gstin
    if not gstin or gstin_problem(gstin):
        return ()
    rows = session.execute(
        text(q.PAN_CODES), {"company_id": company.company_id, "pan": gstin[2:12]}
    ).all()
    return tuple(str(r.erp_no) for r in rows)


def _rates(session: Session, lines: Sequence[Any]) -> dict[str, list[checks.RateRange]]:
    codes = sorted(
        {
            line.hsn_sac_code[:n]
            for line in lines
            if line.hsn_sac_code
            for n in range(4, len(line.hsn_sac_code) + 1)
        }
    )
    rates: dict[str, list[checks.RateRange]] = defaultdict(list)
    if codes:
        for r in session.execute(text(q.RATES_FOR), {"codes": codes}):
            rates[r.hsn_sac_code].append((r.effective_from, r.effective_to, Decimal(r.gst_rate)))
    return dict(rates)


# ------------------------------------------------------------------ duplicates


def _duplicate_check(session: Session, company: CompanyContext, invoice: Any) -> list[Result]:
    if invoice.vendor_id is None:
        return [checks.skipped("duplicate", "Vendor unknown: duplicates not checked")]
    this = checks.InvoiceKey(
        invoice.id, invoice.invoice_no, invoice.invoice_date, invoice.grand_total
    )
    pool = session.execute(
        text(q.DUPLICATE_POOL),
        {
            "company_id": company.company_id,
            "vendor_id": invoice.vendor_id,
            "invoice_id": invoice.id,
            "document_type": invoice.document_type,
            "created_at": invoice.created_at,
        },
    ).all()
    found = []
    for other in pool:
        score, reasons = checks.duplicate_score(
            this,
            checks.InvoiceKey(other.id, other.invoice_no, other.invoice_date, other.grand_total),
        )
        if score >= checks.DUPLICATE_THRESHOLD:
            session.execute(
                text(q.SAVE_CANDIDATE),
                {
                    "invoice_id": invoice.id,
                    "candidate_id": other.id,
                    "score": round(Decimal(str(score)), 4),
                    "reasons": json.dumps(reasons),
                },
            )
            found.append((score, other))
    if not found:
        return [checks.passed("duplicate", "No similar invoice from this vendor")]
    score, best = max(found, key=lambda pair: pair[0])
    where = f" under vendor code {best.vendor_no} (same PAN)" if best.other_code else ""
    return [
        checks.failed(
            "duplicate",
            f"Looks like a duplicate of {best.invoice_no}{where} "
            f"({best.invoice_date:%d-%m-%Y}, Rs {best.grand_total}): {round(score * 100)}% likely",
            "duplicate",
            "high",
            candidates=len(found),
            best_score=score,
        )
    ]


# ------------------------------------------------------------------ bank change


def _bank_check(
    session: Session, company: CompanyContext, invoice: Any, vendor: checks.VendorFacts | None
) -> list[Result]:
    if not invoice.bank_account_hash:
        return [checks.skipped("bank_account", "No bank details on the invoice")]
    if vendor is None:
        return [checks.skipped("bank_account", "Vendor unknown: bank account not compared")]
    known = session.execute(text(q.ACTIVE_BANK_HASHES), {"vendor_id": vendor.id}).all()
    if any(k.account_hash == invoice.bank_account_hash for k in known):
        return [
            checks.passed(
                "bank_account",
                f"Bank account …{invoice.bank_account_last4} is the vendor's account in BC",
            )
        ]

    alert = session.execute(
        text(q.FIND_BANK_ALERT), {"vendor_id": vendor.id, "hash": invoice.bank_account_hash}
    ).first()
    if alert is not None and alert.status == "verified_genuine":
        return [
            checks.passed(
                "bank_account",
                f"New account …{invoice.bank_account_last4} was verified on "
                f"{alert.verified_at:%d-%m-%Y}",
            )
        ]
    if alert is None or alert.status in ("dismissed",):
        alert_id = session.execute(
            text(q.INSERT_BANK_ALERT),
            {
                "company_id": company.company_id,
                "vendor_id": vendor.id,
                "invoice_id": invoice.id,
                "previous_last4": known[0].account_last4 if known else None,
                "hash": invoice.bank_account_hash,
                "last4": invoice.bank_account_last4,
                "ifsc": invoice.bank_ifsc,
            },
        ).scalar_one()
    else:
        alert_id = alert.id
    if alert is not None and alert.status == "rejected_fraud":
        message = f"Bank account …{invoice.bank_account_last4} was rejected as fraud before"
    else:
        old = ", ".join(f"…{k.account_last4}" for k in known) or "none"
        message = (
            f"Bank account on the invoice (…{invoice.bank_account_last4}) is not the vendor's "
            f"account in BC ({old}): verify before paying"
        )
    session.execute(
        text(q.SET_PAYMENT_HOLD),
        {"hold": True, "reason": "Bank account change not verified", "invoice_id": invoice.id},
    )
    return [
        Result(
            "bank_account",
            "fail",
            message,
            "critical",
            "bank_change",
            {"alert_id": str(alert_id), "new_last4": invoice.bank_account_last4},
        )
    ]


# ------------------------------------------------------------------ exceptions


def _sync_exceptions(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, results: list[Result]
) -> tuple[list[str], list[str]]:
    """One open exception per failing type; types that pass now are closed automatically.
    A type someone waived isn't raised again."""
    failing: dict[str, list[Result]] = defaultdict(list)
    for r in results:
        if r.outcome == "fail" and r.exception_type:
            failing[r.exception_type].append(r)

    open_rows = {
        e.exception_type: e
        for e in session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice_id})
    }
    cleared = []
    for exception_type, exc in open_rows.items():
        if exception_type not in failing and exception_type in _OWNED_BY_VALIDATION:
            exceptions._close(
                session, exc.id, "resolved", "auto_cleared", "The check passes now", None
            )
            cleared.append(exception_type)

    opened = []
    for exception_type, found in failing.items():
        summary = "; ".join(r.message for r in found)
        if exception_type in open_rows:
            session.execute(
                text(eq.UPDATE_SUMMARY),
                {"summary": summary[:2000], "exception_id": open_rows[exception_type].id},
            )
            continue
        latest = session.execute(
            text(eq.LATEST_OF_TYPE), {"invoice_id": invoice_id, "exception_type": exception_type}
        ).first()
        if latest is not None and latest.status == "waived":
            continue  # accepted earlier by the responsible team
        source_table, source_id = None, None
        if exception_type == "bank_change" and found[0].details:
            source_table, source_id = "bank_change_alert", uuid.UUID(found[0].details["alert_id"])
        exceptions.open_exception(
            session,
            company.company_id,
            invoice_id,
            exception_type,
            summary,
            source_table=source_table or "validation_result",
            source_id=source_id,
            severity=max((r.severity for r in found), key=_rank),
        )
        opened.append(exception_type)
    return opened, cleared


# Exception types this validation raises (and may therefore close again by itself).
_OWNED_BY_VALIDATION = {
    "gst", "duplicate", "bank_change", "vendor_unknown", "other",
    "po_problem", "invoice_date",  # B3
}  # fmt: skip


def _rank(severity: str) -> int:
    return ["info", "low", "medium", "high", "critical"].index(severity)
