"""Exceptions: problems on invoices, each routed to a team with a deadline.

Who gets which problem, its severity and deadline come from the exception_routing rule table
(Rules tab), not from code. When the last open exception of an invoice is closed, the invoice
is checked again automatically.
"""

import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.integrations.bank.base import BankVerifier
from app.jobs import queue
from app.rules import engine
from app.rules.service import decide
from app.services import audit
from app.services.bc_sync.mapping import IFSC_RE, bank_fingerprint
from app.services.exceptions import reasons as rs
from app.services.exceptions import sql as q
from app.services.invoices import normalize as n
from app.services.matching import sql as mq
from app.services.validation.checks import name_similarity

OPEN = ("open", "in_progress", "waiting_vendor")
FALLBACK_ROUTE = {"assignedRole": "ap_manager", "slaHours": 48, "severity": "medium"}
NAME_MATCH_FOR_GENUINE = 0.8  # bank's account holder name vs vendor name


class ExceptionError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Route:
    role: str
    sla_hours: int
    severity: str


def route(session: Session, company_id: uuid.UUID, exception_type: str) -> Route:
    """exception_routing rule -> team, deadline, severity (a safe default if no rule)."""
    try:
        out = (
            decide(session, company_id, "exception_routing", {"exceptionType": exception_type})
            or {}
        )
    except (LookupError, engine.RuleError):
        out = {}
    merged = FALLBACK_ROUTE | {k: v for k, v in out.items() if v not in (None, "")}
    return Route(str(merged["assignedRole"]), int(merged["slaHours"]), str(merged["severity"]))


def open_exception(
    session: Session,
    company_id: uuid.UUID,
    invoice_id: uuid.UUID,
    exception_type: str,
    summary: str,
    *,
    source_table: str | None = None,
    source_id: uuid.UUID | None = None,
    severity: str | None = None,
) -> uuid.UUID:
    r = route(session, company_id, exception_type)
    exception_id = session.execute(
        text(q.INSERT_EXCEPTION),
        {
            "company_id": company_id,
            "invoice_id": invoice_id,
            "exception_type": exception_type,
            "source_table": source_table,
            "source_id": source_id,
            "severity": _max_severity(r.severity, severity),
            "summary": summary[:2000],
            "assigned_role": r.role,
            "sla_hours": r.sla_hours,
        },
    ).scalar_one()
    session.execute(
        text(q.INSERT_ASSIGNMENT),
        {"exception_id": exception_id, "role": r.role, "user_id": None, "by": None, "note": None},
    )
    exception_id = uuid.UUID(str(exception_id))
    from app.services import notifications

    notifications.exception_opened(
        session, company_id, invoice_id, exception_id, exception_type, summary,
        r.role, _max_severity(r.severity, severity), r.sla_hours,
    )  # fmt: skip
    return exception_id


# ------------------------------------------------------------------ reading


def list_exceptions(
    session: Session,
    user: CurrentUser,
    scope: Literal["mine", "open", "closed", "all"],
    limit: int = 300,
) -> list[Any]:
    open_only = {"mine": True, "open": True, "closed": False, "all": None}[scope]
    roles = None
    if scope == "mine" and not user.has_any_role("admin"):
        roles = sorted(user.roles)
    rows = session.execute(
        text(q.LIST),
        {
            "company_id": user.company.company_id,
            "open_only": open_only,
            "roles": roles,
            "limit": limit,
        },
    ).all()
    cache: dict[str, list[rs.Reason]] = {}
    out = []
    for r in rows:
        data = _row(r)
        if r.resolution_code:
            if r.exception_type not in cache:
                cache[r.exception_type] = rs.for_type(
                    session, user.company.company_id, r.exception_type
                )
            data["resolution_label"] = rs.label(r.resolution_code, cache[r.exception_type])
        data["team_label"] = rs.TEAMS.get(r.assigned_role or "", r.assigned_role)
        out.append(SimpleNamespace(**data))
    return out


def detail(session: Session, user: CurrentUser, exception_id: uuid.UUID) -> dict[str, Any]:
    exc = _get(session, user.company, exception_id)
    invoice = session.execute(
        text(q.INVOICE_SUMMARY),
        {"invoice_id": exc.invoice_id, "company_id": user.company.company_id},
    ).one()
    results = session.execute(text(q.LATEST_RESULTS), {"invoice_id": exc.invoice_id}).all()
    data: dict[str, Any] = {
        "exception": _row(exc),
        "invoice": _row(invoice),
        "results": [_row(r) for r in results],
        "comments": [
            _row(c) for c in session.execute(text(q.COMMENTS), {"exception_id": exception_id})
        ],
        "can_act": exc.status in OPEN and can_act(user, exc),
        "can_decide_bank": exc.status in OPEN and user.has_any_role("vendor_master"),
        "duplicates": [],
        "bank": None,
        "variances": [],
    }
    # B3: reasons to close with, who held it, and who it can be passed to
    reason_list = rs.for_type(session, user.company.company_id, exc.exception_type)
    data["reasons"] = [rs.as_dict(r) for r in reason_list] if data["can_act"] else []
    data["exception"]["resolution_label"] = rs.label(exc.resolution_code, reason_list)
    data["exception"]["team_label"] = rs.TEAMS.get(exc.assigned_role or "", exc.assigned_role)
    data["history"] = _history(session, exc)
    data["teams"] = [{"role": k, "label": v} for k, v in rs.TEAMS.items() if k in ASSIGNABLE]
    data["members"] = (
        [
            {"id": m.id, "name": m.display_name, "roles": list(m.roles)}
            for m in session.execute(text(q.TEAM_MEMBERS), {"company_id": user.company.company_id})
        ]
        if data["can_act"]
        else []
    )
    if exc.exception_type in VARIANCE_ACTIONS:
        run = session.execute(text(mq.CURRENT_RUN), {"invoice_id": exc.invoice_id}).first()
        if run is not None:
            kinds = VARIANCE_TYPES[exc.exception_type]
            for v in session.execute(text(mq.RUN_VARIANCES), {"run_id": run.id}):
                if v.variance_type in kinds and not v.within_tolerance:
                    gst = (v.variance_amount * (v.gst_rate or 0) / 100).quantize(Decimal("0.01"))
                    data["variances"].append(
                        _row(v)
                        | {"debit_note_gst": gst, "debit_note_total": v.variance_amount + gst}
                    )
            data["allocations"] = [
                _row(a) for a in session.execute(text(mq.RUN_ALLOCATIONS), {"run_id": run.id})
            ]
        data["variance_actions"] = variance_actions(exc.exception_type, run.status if run else None)
        if (
            run is not None
            and run.status == "unmatched"
            and exc.exception_type == "quantity_variance"
        ):
            data["hint"] = (
                "Nothing on this invoice could be matched: rejecting it is usually right."
            )
    if exc.exception_type == "posting_failed":
        data["posting_actions"] = ["retry_posting"]
    if exc.exception_type == "itc_risk":
        from app.services.itc import service as itc  # (itc imports this module)

        data["itc"] = itc.for_invoice(session, exc.invoice_id)
    if exc.exception_type == "duplicate":
        for cand in session.execute(text(q.CANDIDATES), {"invoice_id": exc.invoice_id}):
            other = session.execute(
                text(q.INVOICE_SUMMARY),
                {"invoice_id": cand.candidate_invoice_id, "company_id": user.company.company_id},
            ).first()
            data["duplicates"].append(_row(cand) | {"other": _row(other) if other else None})
    if exc.exception_type == "bank_change" and exc.source_id:
        alert = session.execute(
            text(q.ALERT_FOR_EXCEPTION),
            {"alert_id": exc.source_id, "company_id": user.company.company_id},
        ).first()
        if alert is not None:
            checks = session.execute(
                text(q.VERIFICATIONS),
                {"vendor_id": alert.vendor_id, "hash": alert.new_account_hash},
            ).all()
            alert_data = _row(alert)
            alert_data.pop("new_account_hash", None)
            data["bank"] = alert_data | {"verifications": [_row(c) for c in checks]}
    return data


def can_act(user: CurrentUser, exc: Any) -> bool:
    """The team it's routed to, the AP manager, or whoever it's been escalated to (A8).
    Admin passes everything."""
    from app.services.escalation import escalated_roles

    extra = escalated_roles(exc.assigned_role, int(getattr(exc, "escalation_level", 0) or 0))
    return user.has_any_role(exc.assigned_role or "ap_manager", "ap_manager", *extra)


# ------------------------------------------------------------------ actions


def take(session: Session, user: CurrentUser, exception_id: uuid.UUID) -> None:
    exc = _actionable(session, user, exception_id)
    session.execute(text(q.TAKE), {"exception_id": exception_id, "user_id": user.id})
    session.execute(
        text(q.INSERT_ASSIGNMENT),
        {"exception_id": exc.id, "role": exc.assigned_role, "user_id": user.id, "by": user.id,
         "note": "Taken"},
    )  # fmt: skip
    audit.record(session, audit.actor_for(user), "exception.taken", "invoice_exception", exc.id)


def comment(session: Session, user: CurrentUser, exception_id: uuid.UUID, body: str) -> None:
    exc = _get(session, user.company, exception_id)
    if not body.strip():
        raise ExceptionError(422, "Write a comment first")
    session.execute(
        text(q.INSERT_COMMENT),
        {"exception_id": exc.id, "user_id": user.id, "body": body.strip()[:4000]},
    )


def close(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    how: Literal["resolved", "waived"],
    note: str | None,
    reason_code: str | None = None,
) -> None:
    """Resolve = it's been fixed (the check runs again). Waive = accept it as it is.
    B3: a reason from the resolution_reasons list is required (a note too for some)."""
    exc = _actionable(session, user, exception_id)
    if exc.exception_type in ("duplicate", "bank_change", "posting_failed"):
        raise ExceptionError(409, "Use the decision buttons for this exception")
    if not reason_code:
        raise ExceptionError(422, "Choose a reason")
    reason = next(
        (r for r in rs.for_type(session, user.company.company_id, exc.exception_type)
         if r.code == reason_code),
        None,
    )  # fmt: skip
    if reason is None:
        raise ExceptionError(422, f"'{reason_code}' isn't a reason for this exception")
    if not reason.fits(how):
        word = "resolving" if how == "resolved" else "waiving"
        raise ExceptionError(422, f"'{reason.label}' isn't a reason for {word}")
    if reason.note_required and not (note and note.strip()):
        raise ExceptionError(422, f"'{reason.label}' needs a note")
    _close(session, exc.id, how, reason.code, note, user.id)
    audit.record(
        session,
        audit.actor_for(user),
        f"exception.{how}",
        "invoice_exception",
        exc.id,
        after={"type": exc.exception_type, "reason": reason.code, "note": note},
    )
    after_close(session, user.company, exc.invoice_id, user.id)


ASSIGNABLE = ("purchase", "stores", "ap_manager", "ap_clerk", "tax", "vendor_master",
              "finance_head")  # fmt: skip


def reassign(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    role: str,
    user_id: uuid.UUID | None,
    note: str | None,
) -> None:
    """B3: pass an exception to another team, or to one person in a team. Its deadline stays;
    the hand-off is kept for the ageing report ("time per team")."""
    exc = _actionable(session, user, exception_id)
    if role not in ASSIGNABLE:
        raise ExceptionError(422, f"Unknown team '{role}'")
    name = None
    if user_id is not None:
        member = session.execute(
            text(q.USER_IN_ROLE),
            {"user_id": user_id, "company_id": user.company.company_id, "role": role},
        ).first()
        if member is None:
            raise ExceptionError(422, f"That person isn't in the {rs.TEAMS[role]} team")
        name = member.display_name
    if role == exc.assigned_role and user_id == exc.assigned_user_id:
        raise ExceptionError(409, "It's already with them")
    session.execute(text(q.REASSIGN), {"role": role, "user_id": user_id, "exception_id": exc.id})
    session.execute(
        text(q.INSERT_ASSIGNMENT),
        {"exception_id": exc.id, "role": role, "user_id": user_id, "by": user.id,
         "note": (note or "").strip()[:500] or None},
    )  # fmt: skip
    from app.services import notifications

    hand_offs = session.execute(
        text("SELECT count(*) FROM pay.exception_assignment WHERE exception_id = :id"),
        {"id": exc.id},
    ).scalar_one()
    notifications.exception_reassigned(
        session, user.company.company_id, exc, role, user.display_name, name,
        (note or "").strip() or None, int(hand_offs),
    )  # fmt: skip
    who = f"{name}, {rs.TEAMS[role]}" if name else rs.TEAMS[role]
    body = f"Passed to {who}" + (f": {note.strip()}" if note and note.strip() else "")
    session.execute(
        text(q.INSERT_COMMENT), {"exception_id": exc.id, "user_id": user.id, "body": body}
    )
    audit.record(
        session,
        audit.actor_for(user),
        "exception.reassigned",
        "invoice_exception",
        exc.id,
        before={"role": exc.assigned_role, "user_id": exc.assigned_user_id},
        after={"role": role, "user_id": user_id, "note": note},
    )


def _history(session: Session, exc: Any) -> list[dict[str, Any]]:
    """Who held it, from when, for how long (hours)."""
    from datetime import UTC, datetime

    rows = session.execute(text(q.ASSIGNMENTS), {"exception_id": exc.id}).all()
    end_all = exc.resolved_at or datetime.now(UTC)
    out = []
    for i, r in enumerate(rows):
        end = rows[i + 1].from_at if i + 1 < len(rows) else end_all
        out.append(
            _row(r)
            | {
                "team_label": rs.TEAMS.get(r.assigned_role or "", r.assigned_role),
                "hours": round((end - r.from_at).total_seconds() / 3600, 1),
            }
        )
    return out


def reject_invoice(
    session: Session, user: CurrentUser, exception_id: uuid.UUID, note: str | None
) -> None:
    """Stops the invoice for good (e.g. the vendor must send a corrected invoice)."""
    exc = _actionable(session, user, exception_id)
    if not (note and note.strip()):
        raise ExceptionError(422, "Give a reason for rejecting")
    _reject(session, user, exc.invoice_id, note, "invoice_rejected")


def decide_duplicate(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    candidate_id: uuid.UUID,
    decision: Literal["duplicate", "not_duplicate"],
    note: str | None,
) -> None:
    exc = _actionable(session, user, exception_id)
    if exc.exception_type != "duplicate":
        raise ExceptionError(409, "Not a duplicate exception")
    invoice = _invoice(session, user.company, exc.invoice_id)
    if decision == "not_duplicate" and invoice.status == "duplicate":
        raise ExceptionError(
            409,
            "Same vendor, number and financial year as an invoice already in the system: "
            "it can't be kept as well. If the other one is wrong, reject that one first.",
        )
    row = session.execute(
        text(q.DECIDE_CANDIDATE),
        {
            "decision": decision,
            "user_id": user.id,
            "candidate_id": candidate_id,
            "invoice_id": exc.invoice_id,
        },
    ).first()
    if row is None:
        raise ExceptionError(404, "Candidate not found")
    audit.record(
        session,
        audit.actor_for(user),
        "duplicate.decided",
        "invoice",
        exc.invoice_id,
        after={"decision": decision, "other_invoice_id": row.candidate_invoice_id, "note": note},
    )
    if decision == "duplicate":
        session.execute(
            text(q.SET_INVOICE_STATUS),
            {
                "status": "duplicate",
                "invoice_id": exc.invoice_id,
                "company_id": user.company.company_id,
            },
        )
        for other in session.execute(
            text(q.OPEN_FOR_INVOICE), {"invoice_id": exc.invoice_id}
        ).all():
            _close(session, other.id, "resolved", "duplicate_confirmed", note, user.id)
        return
    pending = [
        c
        for c in session.execute(text(q.CANDIDATES), {"invoice_id": exc.invoice_id})
        if c.decision == "pending"
    ]
    if not pending:
        _close(session, exc.id, "resolved", "not_duplicate", note, user.id)
        after_close(session, user.company, exc.invoice_id, user.id)


def verify_bank(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    account_no: str,
    ifsc: str,
    *,
    verifier: BankVerifier,
    bank_key: bytes,
) -> dict[str, Any]:
    """Penny drop: who holds the new account? The number typed in must be the one on the invoice."""
    exc, alert = _bank_alert(session, user, exception_id)
    account = n.digits(account_no)
    code = n.clean_code(ifsc)
    if not account or not code or not IFSC_RE.match(code):
        raise ExceptionError(422, "Enter the account number and a valid IFSC from the invoice")
    fingerprint, last4 = bank_fingerprint(account, bank_key)
    if fingerprint != alert.new_account_hash:
        raise ExceptionError(
            422, f"That isn't the account on the invoice (it ends in {alert.new_account_last4})"
        )
    result = verifier.verify(account, code)
    score = (
        name_similarity(result.name_at_bank or "", alert.vendor_name)
        if result.name_at_bank
        else None
    )
    verification_id = session.execute(
        text(q.INSERT_VERIFICATION),
        {
            "company_id": user.company.company_id,
            "vendor_id": alert.vendor_id,
            "hash": fingerprint,
            "last4": last4,
            "ifsc": code,
            "provider": str(getattr(verifier, "provider", "unknown")),
            "reference": result.reference,
            "status": result.status,
            "name_at_bank": result.name_at_bank,
            "score": None if score is None else round(Decimal(str(score)), 4),
            "raw": json.dumps(result.raw),
            "user_id": user.id,
        },
    ).scalar_one()
    audit.record(
        session,
        audit.actor_for(user),
        "bank.verified",
        "bank_change_alert",
        alert.id,
        after={
            "status": result.status,
            "name_at_bank": result.name_at_bank,
            "score": None if score is None else round(score, 2),
        },
    )
    return {
        "verification_id": verification_id,
        "status": result.status,
        "name_at_bank": result.name_at_bank,
        "vendor_name": alert.vendor_name,
        "name_match": None if score is None else round(score, 2),
        "looks_genuine": score is not None and score >= NAME_MATCH_FOR_GENUINE,
        "message": result.message,
    }


def decide_bank(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    decision: Literal["genuine", "fraud"],
    method: Literal["phone_callback", "bank_verification", "vendor_portal", "other"] | None,
    note: str | None,
) -> None:
    """Vendor master only. Genuine: the hold is lifted. Fraud: the invoice is rejected."""
    if not user.has_any_role("vendor_master"):
        raise ExceptionError(403, "Only the vendor master team can decide on a bank change")
    exc, alert = _bank_alert(session, user, exception_id)
    verification_id = None
    if decision == "genuine":
        if method is None:
            raise ExceptionError(422, "Say how the new account was verified")
        if method == "bank_verification":
            good = [
                v
                for v in session.execute(
                    text(q.VERIFICATIONS),
                    {"vendor_id": alert.vendor_id, "hash": alert.new_account_hash},
                )
                if v.status == "success"
                and (v.name_match_score or 0) >= Decimal(str(NAME_MATCH_FOR_GENUINE))
            ]
            if not good:
                raise ExceptionError(
                    422, "No successful bank verification with a matching name for this account"
                )
            verification_id = good[0].id
        elif not (note and note.strip()):
            raise ExceptionError(422, "Note who you spoke to and on which number")
    session.execute(
        text(q.DECIDE_ALERT),
        {
            "status": "verified_genuine" if decision == "genuine" else "rejected_fraud",
            "method": method,
            "verification_id": verification_id,
            "user_id": user.id,
            "note": note,
            "alert_id": alert.id,
        },
    )
    audit.record(
        session,
        audit.actor_for(user),
        f"bank.{decision}",
        "bank_change_alert",
        alert.id,
        after={"method": method, "note": note, "invoice_id": exc.invoice_id},
    )
    if decision == "fraud":
        _reject(
            session, user, exc.invoice_id, note or "Bank account change rejected as fraud", "fraud"
        )
        return
    session.execute(text(q.CLEAR_PAYMENT_HOLD), {"invoice_id": exc.invoice_id})
    _close(session, exc.id, "resolved", "bank_verified", note, user.id)
    after_close(session, user.company, exc.invoice_id, user.id)


# What can be decided on each matching exception, and the variance types behind it.
VARIANCE_ACTIONS: dict[str, list[str]] = {
    "price_variance": ["accept", "debit_note"],
    "quantity_variance": ["debit_note", "wait_for_receipt"],
    "missing_receipt": ["wait_for_receipt"],
    "missing_po": ["accept"],
}
VARIANCE_TYPES: dict[str, tuple[str, ...]] = {
    "price_variance": ("price",),
    "quantity_variance": ("quantity",),
    "missing_receipt": ("missing_receipt",),
    "missing_po": ("missing_po_line",),
}
DECISION_TEXT = {
    "accept": ("accepted", "accepted", "Difference accepted"),
    "debit_note": ("debit_note", "debit_note", "Debit note to recover the difference"),
}


def variance_actions(exception_type: str, run_status: str | None) -> list[str]:
    """A debit note for everything billed is the same as not paying: when nothing matched,
    only waiting (or rejecting the invoice) is offered."""
    actions = list(VARIANCE_ACTIONS.get(exception_type, []))
    if exception_type == "quantity_variance" and run_status == "unmatched":
        actions = [a for a in actions if a != "debit_note"]
    return actions


def retry_posting(
    session: Session, user: CurrentUser, exception_id: uuid.UUID, note: str | None
) -> None:
    """Sends the failed posting to BC again (after fixing the cause in BC)."""
    from app.services.approvals import posting  # (posting imports this module)

    exc = _actionable(session, user, exception_id)
    if exc.exception_type != "posting_failed" or exc.source_id is None:
        raise ExceptionError(409, "Not a posting exception")
    try:
        posting.retry(session, user.company, exc.source_id, user.id)
    except LookupError as error:
        raise ExceptionError(409, str(error)) from error
    _close(session, exc.id, "resolved", "retried", note, user.id)
    audit.record(
        session,
        audit.actor_for(user),
        "posting.retried",
        "invoice",
        exc.invoice_id,
        after={"note": note},
    )


def decide_variance(
    session: Session,
    user: CurrentUser,
    exception_id: uuid.UUID,
    decision: Literal["accept", "debit_note", "wait_for_receipt"],
    note: str | None,
) -> dict[str, Any]:
    """Accept: pay as billed (update the PO in BC). Debit note: pay, and recover the
    difference with a debit note (created in A7). Wait for receipt: matched again after the
    next BC sync that brings the goods."""
    exc = _actionable(session, user, exception_id)
    run = session.execute(text(mq.CURRENT_RUN), {"invoice_id": exc.invoice_id}).first()
    if run is None:
        raise ExceptionError(409, "The invoice hasn't been matched")
    if decision not in variance_actions(exc.exception_type, run.status):
        raise ExceptionError(409, f"'{decision}' isn't possible here")
    resolution = (
        "awaiting_receipt" if decision == "wait_for_receipt" else DECISION_TEXT[decision][0]
    )
    rows = session.execute(
        text(mq.SET_VARIANCE_RESOLUTION),
        {
            "resolution": resolution,
            "user_id": user.id,
            "run_id": run.id,
            "types": list(VARIANCE_TYPES[exc.exception_type]),
        },
    ).all()
    amount = sum((r.variance_amount for r in rows), Decimal(0))
    audit.record(
        session,
        audit.actor_for(user),
        f"variance.{decision}",
        "invoice",
        exc.invoice_id,
        after={
            "exception_type": exc.exception_type,
            "variances": len(rows),
            "amount": amount,
            "note": note,
        },
    )
    if decision == "wait_for_receipt":
        session.execute(text(q.WAIT), {"exception_id": exc.id, "user_id": user.id})
        if note:
            comment(session, user, exc.id, f"Waiting for receipt: {note}")
        return {
            "message": "Waiting for the goods: matched again after the next BC sync",
            "amount": amount,
        }
    _close(session, exc.id, "waived", DECISION_TEXT[decision][1], note, user.id)
    after_close(session, user.company, exc.invoice_id, user.id)
    if decision == "debit_note":
        return {
            "message": f"Debit note of Rs {amount} + GST planned (created in A7)",
            "amount": amount,
        }
    return {"message": "Difference accepted: update the PO in BC to match", "amount": amount}


def recheck(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> None:
    invoice = _invoice(session, user.company, invoice_id)
    if invoice.status not in ("validating", "exception"):
        raise ExceptionError(409, f"Invoice is '{invoice.status}': nothing to check")
    enqueue_validation(session, user.company, invoice_id, user.id)


# ------------------------------------------------------------------ shared


def after_close(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, user_id: uuid.UUID | None
) -> None:
    """Last open exception closed -> check the invoice again."""
    if session.execute(text(q.OPEN_FOR_INVOICE), {"invoice_id": invoice_id}).first() is None:
        invoice = _invoice(session, company, invoice_id)
        if invoice.status in ("exception", "validating"):
            enqueue_validation(session, company, invoice_id, user_id)


def enqueue_validation(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, user_id: uuid.UUID | None
) -> None:
    queue.enqueue(
        session,
        "invoice.validate",
        {"invoice_id": str(invoice_id)},
        company_id=company.company_id,
        created_by=user_id,
        dedupe_key=f"invoice.validate:{invoice_id}",
    )


def _reject(
    session: Session, user: CurrentUser, invoice_id: uuid.UUID, note: str, code: str
) -> None:
    invoice = _invoice(session, user.company, invoice_id)
    if invoice.status not in ("validating", "exception", "duplicate", "needs_review"):
        raise ExceptionError(409, f"Invoice is '{invoice.status}': it can't be rejected now")
    session.execute(
        text(q.SET_INVOICE_STATUS),
        {"status": "rejected", "invoice_id": invoice_id, "company_id": user.company.company_id},
    )
    for other in session.execute(text(q.OPEN_FOR_INVOICE), {"invoice_id": invoice_id}).all():
        _close(session, other.id, "resolved", code, note, user.id)
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.rejected",
        "invoice",
        invoice_id,
        before={"status": invoice.status},
        after={"status": "rejected", "reason": note},
    )


def _close(
    session: Session,
    exception_id: uuid.UUID,
    status: str,
    code: str,
    note: str | None,
    user_id: uuid.UUID | None,
) -> None:
    session.execute(
        text(q.CLOSE),
        {
            "status": status,
            "code": code,
            "note": note,
            "user_id": user_id,
            "exception_id": exception_id,
        },
    )


def _bank_alert(session: Session, user: CurrentUser, exception_id: uuid.UUID) -> tuple[Any, Any]:
    exc = _get(session, user.company, exception_id)
    if exc.status not in OPEN:
        raise ExceptionError(409, "This exception is already closed")
    if exc.exception_type != "bank_change" or not exc.source_id:
        raise ExceptionError(409, "Not a bank-change exception")
    if not user.has_any_role("vendor_master", "ap_manager"):
        raise ExceptionError(
            403, "Only the vendor master team (or AP manager) can check bank accounts"
        )
    alert = session.execute(
        text(q.ALERT_FOR_EXCEPTION),
        {"alert_id": exc.source_id, "company_id": user.company.company_id},
    ).one()
    if alert.status != "open":
        raise ExceptionError(409, f"The bank change is already '{alert.status}'")
    return exc, alert


def _get(session: Session, company: CompanyContext, exception_id: uuid.UUID) -> Any:
    row = session.execute(
        text(q.GET), {"exception_id": exception_id, "company_id": company.company_id}
    ).first()
    if row is None:
        raise ExceptionError(404, "Exception not found")
    return row


def _actionable(session: Session, user: CurrentUser, exception_id: uuid.UUID) -> Any:
    exc = _get(session, user.company, exception_id)
    if exc.status not in OPEN:
        raise ExceptionError(409, "This exception is already closed")
    if not can_act(user, exc):
        raise ExceptionError(403, f"This exception belongs to the {exc.assigned_role} team")
    return exc


def _invoice(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    row = session.execute(
        text(q.INVOICE_SUMMARY), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if row is None:
        raise ExceptionError(404, "Invoice not found")
    return row


_SEVERITY = ["info", "low", "medium", "high", "critical"]


def _max_severity(a: str, b: str | None) -> str:
    """invoice_exception severities: low..critical (rule value wins unless the check says worse)."""
    values = [s for s in (a, b) if s in _SEVERITY]
    best = max(values, key=_SEVERITY.index) if values else "medium"
    return "low" if best == "info" else best


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
