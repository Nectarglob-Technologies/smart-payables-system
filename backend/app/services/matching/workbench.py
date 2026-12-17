"""The resolution workbench (B2): one screen to settle an invoice's matching problems.

Per invoice line it shows the PO line(s), every receipt line with what's still open
(received, invoiced in BC, claimed by our other invoices, available), the current match and
each difference. A person then, per difference:

    price           pay the invoice rate (accept) | pay the PO rate (debit note)
    quantity        pay what was received (debit note) | hold the rest until it arrives
    missing receipt hold until it arrives
    not on the PO   pay it (accept) | don't pay this line (debit note)
    extra charge    pay the charge (accept) | don't pay it (debit note)

and can choose the receipts a line is matched to, or spread a charge (e.g. a transporter's
freight) over receipt lines of any vendor. Decisions become the variances' resolutions; the
"debit note" ones end up on ONE debit note per invoice (debit_notes.create_for_invoice, at
approval); the matching exceptions close when all their differences are decided, and the
invoice is checked and matched again.
"""

import uuid
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.services import audit
from app.services.exceptions import service as exceptions
from app.services.exceptions import sql as eq
from app.services.matching import charges, dimensions, engine
from app.services.matching import service as matching
from app.services.matching import sql as q

ZERO = Decimal("0.00")
EDITABLE = ("validating", "exception")  # decisions
REMATCHABLE = ("validating", "exception", "pending_approval")  # receipts and charges
EDIT_ROLES = ("ap_clerk", "ap_manager", "purchase", "stores")

Action = Literal["accept", "debit_note", "wait_for_receipt"]
ACTIONS: dict[str, list[tuple[Action, str]]] = {
    "price": [("accept", "Pay the invoice rate"),
              ("debit_note", "Pay the PO rate (debit note for the difference)")],
    "quantity": [("debit_note", "Pay only what was received (debit note for the rest)"),
                 ("wait_for_receipt", "Hold the rest until it's received")],
    "missing_receipt": [("wait_for_receipt", "Hold until it's received")],
    "missing_po_line": [("accept", "Pay it (not on the PO)"),
                        ("debit_note", "Don't pay this line (debit note)")],
    "extra_charge": [("accept", "Pay the charge"),
                     ("debit_note", "Don't pay the charge (debit note)")],
}  # fmt: skip
RESOLUTION: dict[Action, str] = {
    "accept": "accepted",
    "debit_note": "debit_note",
    "wait_for_receipt": "awaiting_receipt",
}


class WorkbenchError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def actions_for(variance_type: str, run_status: str | None) -> list[tuple[Action, str]]:
    """Nothing matched at all: a debit note for the whole quantity is the same as not paying,
    so only holding is offered (as on the exception screen)."""
    found = list(ACTIONS.get(variance_type, []))
    if variance_type == "quantity" and run_status == "unmatched":
        found = [a for a in found if a[0] != "debit_note"]
    return found


# ------------------------------------------------------------------ the screen


def view(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> dict[str, Any]:
    invoice = _invoice(session, company, invoice_id)
    run = session.execute(text(q.CURRENT_RUN), {"invoice_id": invoice_id}).first()
    lines = session.execute(text(q.GET_LINES), {"invoice_id": invoice_id}).all()
    allocations = session.execute(text(q.RUN_ALLOCATIONS), {"run_id": run.id}).all() if run else []
    variances = session.execute(text(q.RUN_VARIANCES), {"run_id": run.id}).all() if run else []
    receipts = (
        session.execute(
            text(q.VENDOR_RECEIPT_LINES),
            {"company_id": company.company_id, "vendor_id": invoice.vendor_id,
             "invoice_id": invoice_id},
        ).all()
        if invoice.vendor_id
        else []
    )  # fmt: skip
    picks = session.execute(text(q.MANUAL_PICKS), {"invoice_id": invoice_id}).all()
    assigned = session.execute(text(q.CHARGE_ASSIGNMENTS), {"invoice_id": invoice_id}).all()
    dims = dimensions.for_invoice(session, invoice_id)  # B4b
    run_status = run.status if run else None

    out_lines = []
    totals = {"billed": ZERO, "debit_note": ZERO, "waiting": ZERO, "undecided": ZERO}
    for line in lines:
        mine = [v for v in variances if v.invoice_line_id == line.id]
        totals["billed"] += Decimal(line.taxable_amount)
        for v in mine:
            if v.within_tolerance:
                continue
            amount = Decimal(v.variance_amount)
            if v.resolution == "debit_note":
                totals["debit_note"] += amount
            elif v.resolution == "awaiting_receipt":
                totals["waiting"] += amount
            elif v.resolution == "pending":
                totals["undecided"] += amount
        out_lines.append(
            {
                "line_no": line.line_no,
                "description": line.description,
                "item_id": line.item_id,
                "qty": line.qty,
                "uom": line.uom,
                "unit_price": line.unit_price,
                "taxable": line.taxable_amount,
                "charge_type": line.charge_type,
                "matched": [_row(a) for a in allocations if a.invoice_line_id == line.id],
                "differences": [
                    {
                        **_row(v),
                        "actions": [
                            {"action": a, "label": label}
                            for a, label in actions_for(v.variance_type, run_status)
                        ],
                    }
                    for v in mine
                ],
                "receipts": [
                    {
                        **_row(r),
                        "picked": next(
                            (
                                p.qty
                                for p in picks
                                if p.invoice_line_id == line.id and p.goods_receipt_line_id == r.id
                            ),
                            None,
                        ),
                    }
                    for r in receipts
                    if line.item_id is None or r.item_id == line.item_id
                ],  # fmt: skip
                "charge_assignments": [_row(c) for c in assigned if c.invoice_line_id == line.id],
                "dimensions": [d for d in dims if d["invoice_line_id"] == line.id],
            }
        )
    totals["to_pay"] = totals["billed"] - totals["debit_note"] - totals["waiting"]
    snapshot = dict(run.tolerance_snapshot or {}) if run else {}
    return {
        "invoice_id": invoice_id,
        "status": invoice.status,
        "editable": invoice.status in EDITABLE,
        "rematchable": invoice.status in REMATCHABLE,
        "match": run_status,
        "notes": snapshot.get("notes", []),
        "lines": out_lines,
        "dimension_warnings": dimensions.warnings(session, invoice_id),
        "totals": totals,
    }


def charge_receipts(
    session: Session, company: CompanyContext, search: str | None, limit: int = 50
) -> list[dict[str, Any]]:
    """Receipt lines of ANY vendor a charge can be spread over (search: receipt no., delivery
    challan, PO no., vendor name or item)."""
    rows = session.execute(
        text(q.SEARCH_RECEIPT_LINES),
        {"company_id": company.company_id, "search": f"%{(search or '').strip()}%",
         "limit": min(limit, 200)},
    )  # fmt: skip
    return [_row(r) for r in rows]


# ------------------------------------------------------------------ decisions


def decide(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Saves the decisions on differences ({variance_id, action, note}); closes the matching
    exceptions that are fully decided (or sets them to waiting) and checks the invoice again."""
    invoice = _invoice(session, user.company, invoice_id)
    if invoice.status not in EDITABLE:
        raise WorkbenchError(409, f"Invoice is '{invoice.status}': nothing to decide")
    run = session.execute(text(q.CURRENT_RUN), {"invoice_id": invoice_id}).first()
    if run is None:
        raise WorkbenchError(409, "The invoice hasn't been matched")
    open_exceptions = {
        e.exception_type: e
        for e in session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice_id})
    }
    variances = {v.id: v for v in session.execute(text(q.RUN_VARIANCES), {"run_id": run.id})}
    touched: set[str] = set()
    for decision in decisions:
        variance_id = _uuid(decision.get("variance_id"))
        action = decision.get("action")
        v = variances.get(variance_id)
        if v is None:
            raise WorkbenchError(404, "Difference not found (the invoice was matched again?)")
        if v.within_tolerance:
            continue
        allowed = [a for a, _ in actions_for(v.variance_type, run.status)]
        if action not in allowed:
            raise WorkbenchError(409, f"'{action}' isn't possible for line {v.line_no}")
        exception_type = engine.EXCEPTION_FOR[v.variance_type]
        exc = open_exceptions.get(exception_type)
        if exc is not None and not exceptions.can_act(user, exc):
            raise WorkbenchError(
                403, f"Line {v.line_no}: this difference belongs to the {exc.assigned_role} team"
            )
        session.execute(
            text(q.SET_ONE_RESOLUTION),
            {"resolution": RESOLUTION[action], "user_id": user.id, "variance_id": v.id},
        )
        touched.add(exception_type)
        audit.record(
            session,
            audit.actor_for(user),
            f"variance.{action}",
            "invoice",
            invoice_id,
            after={"line": v.line_no, "difference": v.variance_type,
                   "amount": v.variance_amount, "note": decision.get("note")},
        )  # fmt: skip

    closed, waiting = [], []
    for exception_type in touched:
        exc = open_exceptions.get(exception_type)
        if exc is None:
            continue
        types = [t for t, e in engine.EXCEPTION_FOR.items() if e == exception_type]
        left = session.execute(text(q.UNDECIDED_OF_TYPES), {"run_id": run.id, "types": types}).all()
        if any(r.resolution == "pending" for r in left):
            continue  # still something to decide for this team
        if any(r.resolution == "awaiting_receipt" for r in left):
            session.execute(text(eq.WAIT), {"exception_id": exc.id, "user_id": user.id})
            waiting.append(exception_type)
            continue
        exceptions._close(session, exc.id, "waived", "workbench", "Decided in the workbench",
                          user.id)  # fmt: skip
        closed.append(exception_type)
    if closed:
        exceptions.after_close(session, user.company, invoice_id, user.id)
    return {"decided": len(decisions), "closed": closed, "waiting": waiting}


def set_receipts(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    line_no: int,
    picks: list[dict[str, Any]] | None,
) -> None:
    """A person's choice of receipt lines and quantities for an invoice line (None or [] =
    back to automatic, oldest receipt first). Matched again straight away."""
    line = _editable_line(session, user, invoice_id, line_no)
    session.execute(text(q.CLEAR_MANUAL_PICKS), {"line_id": line.id})
    for pick in picks or []:
        qty = Decimal(str(pick.get("qty") or 0))
        if qty <= 0:
            continue
        session.execute(
            text(q.INSERT_MANUAL_PICK),
            {"line_id": line.id, "receipt_line_id": _uuid(pick.get("receipt_line_id")),
             "qty": qty, "user_id": user.id},
        )  # fmt: skip
    audit.record(session, audit.actor_for(user), "match.receipts_chosen", "invoice", invoice_id,
                 after={"line": line_no, "picks": picks or "automatic"})  # fmt: skip
    matching.enqueue(session, user.company, invoice_id, user.id)


def assign_charge(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    line_no: int,
    receipt_line_ids: list[str],
    basis: Literal["value", "quantity"] = "value",
    treatment: Literal["item_charge", "gl_account"] = "item_charge",
) -> list[dict[str, Any]]:
    """Spreads a charge line over receipt lines (any vendor's): by value or quantity. An
    empty list removes the assignment. Matched again straight away."""
    line = _editable_line(session, user, invoice_id, line_no)
    if receipt_line_ids and line.item_id is not None:
        raise WorkbenchError(409, f"Line {line_no} is an item, not a charge")
    session.execute(text(q.CLEAR_CHARGE_ASSIGNMENT), {"line_id": line.id})
    shares: list[tuple[str, Decimal]] = []
    if receipt_line_ids:
        targets = session.execute(
            text(q.RECEIPT_LINES_BY_ID), {"ids": [str(_uuid(i)) for i in receipt_line_ids]}
        ).all()
        if len(targets) != len(set(receipt_line_ids)):
            raise WorkbenchError(404, "Receipt line not found")
        weights = [
            (str(t.id), Decimal(t.qty_received),
             Decimal(t.qty_received) * Decimal(t.unit_cost or 0))
            for t in targets
        ]  # fmt: skip
        shares = charges.spread(Decimal(line.taxable_amount), weights, basis)
        for receipt_line_id, amount in shares:
            session.execute(
                text(q.INSERT_CHARGE_ASSIGNMENT),
                {"line_id": line.id, "receipt_line_id": receipt_line_id, "amount": amount,
                 "basis": basis, "treatment": treatment, "user_id": user.id},
            )  # fmt: skip
    audit.record(session, audit.actor_for(user), "match.charge_assigned", "invoice", invoice_id,
                 after={"line": line_no, "basis": basis, "treatment": treatment,
                        "shares": [[r, str(a)] for r, a in shares]})  # fmt: skip
    matching.enqueue(session, user.company, invoice_id, user.id)
    return [{"receipt_line_id": r, "amount": a} for r, a in shares]


# ------------------------------------------------------------------ helpers


def _invoice(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    row = session.execute(
        text(q.GET_INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if row is None:
        raise WorkbenchError(404, "Invoice not found")
    return row


def _editable_line(session: Session, user: CurrentUser, invoice_id: uuid.UUID, line_no: int) -> Any:
    if not user.has_any_role(*EDIT_ROLES):
        raise WorkbenchError(403, "Only AP, Purchase and Stores can change the match")
    invoice = _invoice(session, user.company, invoice_id)
    if invoice.status not in REMATCHABLE:
        raise WorkbenchError(409, f"Invoice is '{invoice.status}': the match can't be changed")
    line = session.execute(
        text(q.LINE_BY_NO), {"invoice_id": invoice_id, "line_no": line_no}
    ).first()
    if line is None:
        raise WorkbenchError(404, f"Line {line_no} not found")
    return line


def _uuid(value: Any) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError as exc:
        raise WorkbenchError(422, f"Not an id: {value!r}") from exc


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
