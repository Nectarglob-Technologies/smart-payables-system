"""Runs the 3-way match for an invoice (job "invoice.match") and saves the result.

Runs automatically when validation passes, again whenever its exceptions are closed, after a
person picks a different PO line, and after every BC sync for invoices waiting for goods.
Result: "Ready for approval" (status pending_approval) or exceptions for purchase / stores.
"""

import json
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.jobs import queue
from app.rules import engine as rules_engine
from app.rules.service import decide
from app.services import audit
from app.services.approvals import service as approvals
from app.services.exceptions import service as exceptions
from app.services.exceptions import sql as eq
from app.services.invoices.normalize import po_numbers
from app.services.matching import charges, dimensions, engine
from app.services.matching import sql as q

MATCHABLE = ("validating", "exception", "pending_approval")
SETTLED = ("accepted", "debit_note", "po_amended", "waived")  # decided: no exception again
MATCHING_TYPES = set(engine.EXCEPTION_FOR.values())


def tolerance(session: Session, company_id: uuid.UUID) -> engine.Tolerance:
    """From the match_tolerance rule table (price 2% / Rs 5,000, quantity 0 by default)."""

    def get(kind: str) -> tuple[Decimal, Decimal]:
        try:
            out = decide(session, company_id, "match_tolerance", {"varianceType": kind}) or {}
        except (LookupError, rules_engine.RuleError):
            out = {}
        return Decimal(str(out.get("tolerancePct", 0))), Decimal(str(out.get("toleranceAmount", 0)))

    price_pct, price_amount = get("price")
    qty_pct, qty_amount = get("quantity")
    charge_pct, charge_amount = get("charge")  # B2: unplanned charges (packing, freight...)
    return engine.Tolerance(price_pct, price_amount, qty_pct, qty_amount, charge_pct, charge_amount)


def match_invoice(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID
) -> dict[str, Any]:
    invoice = session.execute(
        text(q.GET_INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if invoice is None:
        raise LookupError(f"Invoice {invoice_id} not found")
    if invoice.status not in MATCHABLE:
        return {"skipped": f"invoice is '{invoice.status}'"}

    lines = _invoice_lines(session, invoice_id)
    po_lines = _po_lines(session, company, invoice) if invoice.vendor_id else []
    referenced = set(po_numbers(invoice.po_reference))
    tol = tolerance(session, company.company_id)
    result = engine.match(lines, po_lines, referenced, tol)
    if not lines:
        result.status = "unmatched"

    session.execute(text(q.RETIRE_RUNS), {"invoice_id": invoice_id})
    snapshot = {
        "price_pct": str(tol.price_pct),
        "price_amount": str(tol.price_amount),
        "qty_pct": str(tol.qty_pct),
        "qty_amount": str(tol.qty_amount),
        "charge_pct": str(tol.charge_pct),
        "charge_amount": str(tol.charge_amount),
        "notes": result.notes,  # B2: e.g. units converted
    }
    run_id = session.execute(
        text(q.INSERT_RUN),
        {"invoice_id": invoice_id, "status": result.status, "tolerance": json.dumps(snapshot)},
    ).scalar_one()
    for a in result.allocations:
        session.execute(
            text(q.INSERT_ALLOCATION),
            {
                "run_id": run_id,
                "invoice_line_id": a.invoice_line_id,
                "po_line_id": a.po_line_id,
                "receipt_id": a.receipt_id,
                "qty": a.qty,
                "amount": a.amount,
                "method": a.method,
                "confidence": a.confidence,
            },
        )
    dimensions.refresh(session, invoice_id)  # B4b: Division / Location per line

    open_problems: dict[str, list[engine.Variance]] = defaultdict(list)
    for v in result.variances:
        decision = None
        if not v.within_tolerance:
            decision = session.execute(
                text(q.PREVIOUS_DECISION),
                {
                    "invoice_id": invoice_id,
                    "invoice_line_id": v.invoice_line_id,
                    "variance_type": v.variance_type,
                },
            ).first()
        resolution = (
            "accepted" if v.within_tolerance else (decision.resolution if decision else "pending")
        )
        session.execute(
            text(q.INSERT_VARIANCE),
            {
                "run_id": run_id,
                "invoice_line_id": v.invoice_line_id,
                "variance_type": v.variance_type,
                "expected": v.expected,
                "actual": v.actual,
                "amount": v.amount,
                "pct": v.pct,
                "within": v.within_tolerance,
                "resolution": resolution,
                "resolved_by": decision.resolved_by if decision else None,
                "resolved_at": decision.resolved_at if decision else None,
            },
        )
        if not v.within_tolerance and resolution not in SETTLED:
            open_problems[engine.EXCEPTION_FOR[v.variance_type]].append(v)
    if not lines:
        open_problems["missing_po"].append(
            engine.Variance(
                uuid.uuid4(),
                0,
                "missing_po_line",
                None,
                None,
                Decimal(0),
                None,
                False,
                "The invoice has no lines to match: add them in review",
            )
        )

    opened, cleared = _sync_exceptions(session, company, invoice_id, run_id, open_problems)
    still_open = session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice_id}).all()
    status = "exception" if still_open else "pending_approval"
    session.execute(text(q.SET_STATUS), {"status": status, "invoice_id": invoice_id})
    approval = (
        approvals.start_invoice_approval(session, company, invoice_id)
        if status == "pending_approval"
        else None
    )
    audit.record(
        session,
        audit.system_actor(company, "job"),
        "invoice.matched",
        "invoice",
        invoice_id,
        after={
            "match": result.status,
            "status": status,
            "opened": opened,
            "cleared": cleared,
            "approval": approval,
            "allocations": len(result.allocations),
            "variances": len(result.variances),
        },
    )
    return {
        "match": result.status,
        "status": status,
        "exceptions_opened": opened,
        "exceptions_cleared": cleared,
        "approval": approval,
    }


def requeue_waiting(session: Session, company: CompanyContext) -> int:
    """After a BC sync: match again every invoice waiting for goods to be received."""
    rows = session.execute(text(q.WAITING_FOR_RECEIPT), {"company_id": company.company_id}).all()
    for row in rows:
        enqueue(session, company, row.invoice_id, None)
    return len(rows)


def enqueue(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, user_id: uuid.UUID | None
) -> None:
    queue.enqueue(
        session,
        "invoice.match",
        {"invoice_id": str(invoice_id)},
        company_id=company.company_id,
        created_by=user_id,
        dedupe_key=f"invoice.match:{invoice_id}",
    )


# ------------------------------------------------------------------ helpers


def _invoice_lines(session: Session, invoice_id: uuid.UUID) -> list[engine.InvoiceLine]:
    """The invoice's lines with what B2 adds: unit, charge type, a person's receipt picks,
    and whether a charge has been spread over receipt lines."""
    picks: dict[Any, list[engine.ManualPick]] = defaultdict(list)
    for m in session.execute(text(q.MANUAL_PICKS), {"invoice_id": invoice_id}):
        picks[m.invoice_line_id].append(engine.ManualPick(m.goods_receipt_line_id, Decimal(m.qty)))
    assigned = {
        r.invoice_line_id
        for r in session.execute(text(q.ASSIGNED_CHARGE_LINES), {"invoice_id": invoice_id})
    }
    lines = []
    for r in session.execute(text(q.GET_LINES), {"invoice_id": invoice_id}):
        charge_type = charges.classify(r.description, r.hsn_sac_code, r.item_id is not None)
        if charge_type != r.charge_type:
            session.execute(text(q.SET_CHARGE_TYPE), {"charge_type": charge_type, "line_id": r.id})
        lines.append(
            engine.InvoiceLine(
                r.id,
                r.line_no,
                r.description,
                r.item_id,
                r.hsn_sac_code,
                r.qty,
                r.unit_price,
                r.taxable_amount,
                r.gst_rate,
                r.manual_po_line_id,
                r.uom,
                charge_type,
                tuple(picks.get(r.id, [])),
                r.id in assigned,
            )
        )
    return lines


def _po_lines(session: Session, company: CompanyContext, invoice: Any) -> list[engine.PoLine]:
    rows = session.execute(
        text(q.PO_LINES), {"company_id": company.company_id, "vendor_id": invoice.vendor_id}
    ).all()
    if not rows:
        return []
    receipts: dict[Any, list[engine.Receipt]] = defaultdict(list)
    for r in session.execute(
        text(q.RECEIPT_LINES), {"po_line_ids": [row.id for row in rows], "invoice_id": invoice.id}
    ):
        left = max(Decimal(r.qty_not_invoiced) - Decimal(r.claimed), Decimal(0))
        receipts[r.purchase_order_line_id].append(
            engine.Receipt(r.id, r.receipt_no, r.receipt_date, left)
        )
    units: dict[Any, list[tuple[str, Decimal]]] = defaultdict(list)
    item_ids = list({row.item_id for row in rows if row.item_id})
    if item_ids:
        for u in session.execute(text(q.ITEM_UNITS), {"item_ids": item_ids}):
            units[u.item_id].append((u.uom_code, Decimal(u.qty_per_base)))
    return [
        engine.PoLine(
            r.id,
            r.po_no,
            r.order_date,
            r.line_no,
            r.line_type,
            r.item_id,
            r.description,
            r.hsn,
            Decimal(r.unit_cost),
            Decimal(r.discount_pct),
            Decimal(r.qty_ordered),
            Decimal(r.qty_received),
            tuple(receipts.get(r.id, [])),
            r.uom,
            tuple(units.get(r.item_id, [])),
        )
        for r in rows
    ]


def _sync_exceptions(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    run_id: Any,
    problems: dict[str, list[engine.Variance]],
) -> tuple[list[str], list[str]]:
    """One open exception per problem type; matching types that are fine now close by themselves."""
    open_rows = {
        e.exception_type: e
        for e in session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice_id})
    }
    cleared = []
    for exception_type, exc in open_rows.items():
        if exception_type in MATCHING_TYPES and exception_type not in problems:
            exceptions._close(session, exc.id, "resolved", "auto_cleared", "Matches now", None)
            cleared.append(exception_type)
    opened = []
    for exception_type, found in problems.items():
        summary = "; ".join(v.message for v in found)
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
            continue
        exceptions.open_exception(
            session,
            company.company_id,
            invoice_id,
            exception_type,
            summary,
            source_table="match_run",
            source_id=uuid.UUID(str(run_id)),
        )
        opened.append(exception_type)
    return opened, cleared


# ------------------------------------------------------------------ screens


def view(session: Session, company: CompanyContext, invoice: Any) -> dict[str, Any] | None:
    """The Matching section of the invoice screen."""
    run = session.execute(text(q.CURRENT_RUN), {"invoice_id": invoice.id}).first()
    pickable = []
    if invoice.vendor_id:
        pickable = [
            _row(r)
            for r in session.execute(
                text(q.PICKABLE_PO_LINES),
                {"company_id": company.company_id, "vendor_id": invoice.vendor_id},
            )
        ]
    if run is None:
        return (
            {"run": None, "allocations": [], "variances": [], "po_lines": pickable}
            if pickable
            else None
        )
    return {
        "run": _row(run),
        "allocations": [
            _row(r) for r in session.execute(text(q.RUN_ALLOCATIONS), {"run_id": run.id})
        ],
        "variances": [_row(r) for r in session.execute(text(q.RUN_VARIANCES), {"run_id": run.id})],
        "po_lines": pickable,
    }


def pick_po_line(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    line_no: int,
    po_line_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> None:
    """A person's choice of PO line for an invoice line (None = back to automatic)."""
    row = session.execute(
        text(q.SET_MANUAL_PO_LINE),
        {"po_line_id": po_line_id, "invoice_id": invoice_id, "line_no": line_no},
    ).first()
    if row is None:
        raise LookupError(f"Line {line_no} not found")
    enqueue(session, company, invoice_id, user_id)


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
