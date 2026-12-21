"""Approvals: who approves an invoice or debit note comes from the approval_matrix rule table.

- clean match under Rs 1 lakh -> approved automatically
- under Rs 10 lakh -> approver; Rs 10 lakh and above -> finance head
- debit notes -> AP manager (purchase decided them in matching: four eyes)

"Clean" is strict: matched exactly, and no exception was ever waived, decided or resolved by
a person. Whoever submitted or changed an invoice (or decided a debit note) can't approve it.
Approved invoices are queued for posting to BC straight away.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.rules import engine
from app.rules.service import get_rule
from app.services import audit
from app.services.approvals import debit_notes, posting
from app.services.approvals import sql as q
from app.services.msme import service as msme

APPROVAL_HOURS = 48
Decision = Literal["approve", "reject", "send_back"]


class ApprovalError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_clean(session: Session, invoice_id: uuid.UUID) -> bool:
    row = session.execute(text(q.NOT_CLEAN_REASONS), {"invoice_id": invoice_id}).one()
    return row.match_status == "matched" and int(row.handled_exceptions) == 0


def start_invoice_approval(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> str:
    """Called when an invoice becomes Ready for approval. Creates its debit notes first."""
    invoice = session.execute(
        text(q.INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).one()
    if invoice.status != "pending_approval":
        return "skipped"
    debit_notes.create_for_invoice(session, company, invoice_id)
    msme.set_pay_by(session, company, invoice_id)  # MSME deadline (A8)
    # B4: foreign-currency invoices are approved on their value in rupees
    amount = Decimal(invoice.grand_total) * Decimal(getattr(invoice, "exchange_rate", 1) or 1)
    return start_approval(session, company, "invoice", invoice_id, amount.quantize(Decimal("0.01")))


def start_approval(
    session: Session,
    company: CompanyContext,
    subject_type: str,
    subject_id: uuid.UUID,
    amount: Decimal,
) -> str:
    if session.execute(
        text(q.ACTIVE_REQUEST), {"subject_type": subject_type, "subject_id": subject_id}
    ).first():
        return "exists"
    rule = get_rule(session, company.company_id, "approval_matrix")
    clean = is_clean(session, subject_id) if subject_type == "invoice" else False
    out = (
        engine.evaluate(
            rule.content, {"subjectType": subject_type, "cleanMatch": clean, "amount": amount}
        )
        or {}
    )
    role = str(
        out.get("approverRole") or ("approver" if subject_type == "invoice" else "ap_manager")
    )
    label = str(out.get("label") or "")
    request_id = session.execute(
        text(q.INSERT_REQUEST),
        {
            "company_id": company.company_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "rule_set_id": rule.id,
            "amount": amount,
        },
    ).scalar_one()
    actor = audit.system_actor(company, "job")
    if role == "auto":
        session.execute(
            text(q.INSERT_STEP),
            {
                "request_id": request_id,
                "role": "auto",
                "decision": "approved",
                "comment": label,
                "hours": 0,
            },
        )
        session.execute(text(q.COMPLETE_REQUEST), {"status": "approved", "request_id": request_id})
        audit.record(
            session,
            actor,
            f"{subject_type}.approved",
            subject_type,
            subject_id,
            after={"by": "automatic", "rule": label, "amount": amount},
        )
        _approved(session, company, subject_type, subject_id)
        return "auto"
    session.execute(
        text(q.INSERT_STEP),
        {
            "request_id": request_id,
            "role": role,
            "decision": "pending",
            "comment": None,
            "hours": APPROVAL_HOURS,
        },
    )
    from app.services import notifications

    notifications.approval_requested(
        session, company.company_id, request_id, subject_type, subject_id, role, amount, label,
        APPROVAL_HOURS,
    )  # fmt: skip
    audit.record(
        session,
        actor,
        "approval.requested",
        subject_type,
        subject_id,
        after={"approver_role": role, "rule": label, "amount": amount, "clean": clean},
    )
    return "pending"


def decide(
    session: Session,
    user: CurrentUser,
    request_id: uuid.UUID,
    decision: Decision,
    comment: str | None,
) -> str:
    request = session.execute(
        text(q.GET_REQUEST), {"request_id": request_id, "company_id": user.company.company_id}
    ).first()
    if request is None:
        raise ApprovalError(404, "Approval not found")
    if request.status != "pending":
        raise ApprovalError(409, f"This approval is already {request.status}")
    step = session.execute(text(q.PENDING_STEP), {"request_id": request_id}).first()
    if step is None:
        raise ApprovalError(409, "Nothing left to approve")
    if not may_decide(user, step):
        raise ApprovalError(403, f"This approval is for the {step.approver_role} role")
    if blocked := four_eyes_problem(session, user, request):
        raise ApprovalError(403, blocked)
    if decision in ("reject", "send_back") and not (comment and comment.strip()):
        raise ApprovalError(422, "Give a reason")
    if decision == "send_back" and request.subject_type != "invoice":
        raise ApprovalError(409, "Only invoices can be sent back")

    step_decision = {"approve": "approved", "reject": "rejected", "send_back": "skipped"}[decision]
    session.execute(
        text(q.DECIDE_STEP),
        {"decision": step_decision, "user_id": user.id, "comment": comment, "step_id": step.id},
    )
    final = {"approve": "approved", "reject": "rejected", "send_back": "cancelled"}[decision]
    session.execute(text(q.COMPLETE_REQUEST), {"status": final, "request_id": request_id})
    subject_type, subject_id = request.subject_type, request.subject_id
    actor = audit.actor_for(user)
    from app.services import notifications

    notifications.approval_decided(
        session, user.company.company_id, request_id, subject_type, subject_id, decision,
        user.display_name, comment,
    )  # fmt: skip

    if decision == "approve":
        audit.record(
            session,
            actor,
            f"{subject_type}.approved",
            subject_type,
            subject_id,
            after={"by": user.display_name, "role": step.approver_role, "comment": comment},
        )
        _approved(session, user.company, subject_type, subject_id)
        return "Approved: posting to BC"
    if subject_type == "debit_note":
        session.execute(
            text(q.SET_DEBIT_NOTE_STATUS),
            {
                "status": "cancelled",
                "debit_note_id": subject_id,
                "from_statuses": ["draft", "pending_approval"],
            },
        )
        audit.record(
            session,
            actor,
            "debit_note.rejected",
            "debit_note",
            subject_id,
            after={"reason": comment},
        )
        return "Debit note cancelled"
    for note_id in [
        r.id for r in session.execute(text(q.CANCEL_OPEN_DEBIT_NOTES), {"invoice_id": subject_id})
    ]:
        session.execute(
            text(q.CANCEL_REQUESTS_FOR), {"subject_type": "debit_note", "subject_id": note_id}
        )
    new_status = "rejected" if decision == "reject" else "needs_review"
    session.execute(text(q.SET_INVOICE_STATUS), {"status": new_status, "invoice_id": subject_id})
    audit.record(
        session,
        actor,
        f"invoice.{'rejected' if decision == 'reject' else 'sent_back'}",
        "invoice",
        subject_id,
        before={"status": "pending_approval"},
        after={"status": new_status, "reason": comment},
    )
    return "Invoice rejected" if decision == "reject" else "Sent back to AP for review"


def may_decide(user: CurrentUser, step: Any) -> bool:
    """The approver role; past its deadline the finance head can decide too (A8)."""
    if user.has_any_role(step.approver_role):
        return True
    overdue = step.due_at is not None and step.due_at < datetime.now(UTC)
    return overdue and user.has_any_role("finance_head")


def cancel_for_invoice(session: Session, invoice_id: uuid.UUID) -> None:
    """The invoice went back to review: cancel its pending approval and draft debit notes."""
    session.execute(
        text(q.CANCEL_REQUESTS_FOR), {"subject_type": "invoice", "subject_id": invoice_id}
    )
    for note_id in [
        r.id for r in session.execute(text(q.CANCEL_OPEN_DEBIT_NOTES), {"invoice_id": invoice_id})
    ]:
        session.execute(
            text(q.CANCEL_REQUESTS_FOR), {"subject_type": "debit_note", "subject_id": note_id}
        )


def four_eyes_problem(session: Session, user: CurrentUser, request: Any) -> str | None:
    """Nobody approves their own work."""
    if request.subject_type == "invoice":
        touched = {
            r.actor_user_id
            for r in session.execute(text(q.TOUCHED_BY), {"entity_id": request.subject_id})
        }
        if user.id in touched:
            return "You submitted or changed this invoice, so someone else must approve it"
        return None
    note = session.execute(
        text(q.GET_DEBIT_NOTE),
        {"debit_note_id": request.subject_id, "company_id": user.company.company_id},
    ).first()
    if note is not None and note.created_by == user.id:
        return "You decided this debit note, so someone else must approve it"
    return None


def catch_up(session: Session, company: CompanyContext) -> dict[str, int]:
    """Repeating job: picks up anything that should have an approval, debit note or posting
    but doesn't (e.g. invoices that were already Ready for approval before A7)."""
    notes = 0
    for row in session.execute(
        text(q.WITH_DEBIT_NOTE_DECISIONS), {"company_id": company.company_id}
    ).all():
        notes += len(debit_notes.create_for_invoice(session, company, row.invoice_id))
    approvals = 0
    for row in session.execute(
        text(q.PENDING_WITHOUT_REQUEST), {"company_id": company.company_id}
    ).all():
        start_invoice_approval(session, company, row.id)
        approvals += 1
    postings = 0
    for row in session.execute(
        text(q.APPROVED_NOT_QUEUED), {"company_id": company.company_id}
    ).all():
        if posting.queue_invoice(session, company, row.id):
            postings += 1
    return {"debit_notes": notes, "approvals": approvals, "postings": postings}


# ------------------------------------------------------------------ screens


def list_approvals(
    session: Session, user: CurrentUser, scope: Literal["mine", "pending", "done"], limit: int = 200
) -> list[Any]:
    pending = {"mine": True, "pending": True, "done": False}[scope]
    roles = sorted(user.roles) if scope == "mine" and not user.has_any_role("admin") else None
    return list(
        session.execute(
            text(q.LIST),
            {
                "company_id": user.company.company_id,
                "pending": pending,
                "roles": roles,
                "limit": limit,
            },
        )
    )


def detail(session: Session, user: CurrentUser, request_id: uuid.UUID) -> dict[str, Any]:
    from app.services.invoices import (
        review,
    )  # (review imports matching, which imports this package)

    request = session.execute(
        text(q.GET_REQUEST), {"request_id": request_id, "company_id": user.company.company_id}
    ).first()
    if request is None:
        raise ApprovalError(404, "Approval not found")
    step = session.execute(text(q.PENDING_STEP), {"request_id": request_id}).first()
    blocked = four_eyes_problem(session, user, request) if request.status == "pending" else None
    data: dict[str, Any] = {
        "request": _row(request),
        "steps": [_row(s) for s in session.execute(text(q.STEPS), {"request_id": request_id})],
        "can_decide": bool(
            request.status == "pending" and step and may_decide(user, step) and not blocked
        ),
        "blocked_reason": blocked,
        "invoice": None,
        "debit_note": None,
    }
    if request.subject_type == "invoice":
        data["invoice"] = review.detail(session, user.company, request.subject_id)
    else:
        data["debit_note"] = debit_note_detail(session, user.company, request.subject_id)
    return data


def debit_note_detail(
    session: Session, company: CompanyContext, debit_note_id: uuid.UUID
) -> dict[str, Any]:
    note = session.execute(
        text(q.GET_DEBIT_NOTE), {"debit_note_id": debit_note_id, "company_id": company.company_id}
    ).first()
    if note is None:
        raise ApprovalError(404, "Debit note not found")
    return _row(note) | {
        "lines": [
            _row(r)
            for r in session.execute(text(q.DEBIT_NOTE_LINES), {"debit_note_id": debit_note_id})
        ],
        "posting": [
            _row(r)
            for r in session.execute(
                text(q.OUTBOX_FOR), {"aggregate_type": "debit_note", "aggregate_id": debit_note_id}
            )
        ],
    }


def invoice_view(session: Session, invoice: Any) -> dict[str, Any]:
    """Approval, debit notes and posting sections of the invoice screen."""
    request = session.execute(
        text(
            "SELECT * FROM pay.approval_request WHERE subject_type = 'invoice' AND subject_id = :i "
            "ORDER BY requested_at DESC LIMIT 1"
        ),
        {"i": invoice.id},
    ).first()
    return {
        "approval": None
        if request is None
        else _row(request)
        | {"steps": [_row(s) for s in session.execute(text(q.STEPS), {"request_id": request.id})]},
        "debit_notes": [
            _row(r)
            for r in session.execute(text(q.DEBIT_NOTES_FOR_INVOICE), {"invoice_id": invoice.id})
        ],
        "net_payable": debit_notes.net_payable(session, invoice),
        "posting": [
            _row(r)
            for r in session.execute(
                text(q.OUTBOX_FOR), {"aggregate_type": "invoice", "aggregate_id": invoice.id}
            )
        ],
        "bc_document_no": invoice.erp_document_no,
        "bc_posted_no": invoice.erp_posted_document_no,
        "posted_at": invoice.posted_at,
    }


def _approved(
    session: Session, company: CompanyContext, subject_type: str, subject_id: uuid.UUID
) -> None:
    if subject_type == "invoice":
        session.execute(
            text(q.SET_INVOICE_STATUS), {"status": "approved", "invoice_id": subject_id}
        )
        posting.queue_invoice(session, company, subject_id)  # posting: right after approval
        return
    session.execute(
        text(q.SET_DEBIT_NOTE_STATUS),
        {
            "status": "approved",
            "debit_note_id": subject_id,
            "from_statuses": ["draft", "pending_approval"],
        },
    )
    posting.queue_credit_memo(session, company, subject_id)  # waits if the invoice isn't posted yet


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
