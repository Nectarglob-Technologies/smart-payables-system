"""Escalation (job "exceptions.escalate", every 15 minutes) and the attention badge.

An open exception past its deadline goes up one level: first to the AP manager, then, after
another full deadline period, to the finance head. The team it was routed to keeps it; the
people it's escalated to can act on it too, and it shows in their "Mine" list. Exceptions
waiting for the vendor (or for goods) aren't escalated.

Approvals past their 48 hours can also be decided by the finance head (four eyes still apply).

The badge in the header counts what needs the user; the team it's escalated to also gets an
email (app/services/notifications.py).
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser

CHAIN = ("ap_manager", "finance_head")
ROLE_NAMES = {"ap_manager": "AP manager", "finance_head": "finance head"}

OVERDUE = """
SELECT id, assigned_role, escalation_level, escalated_at, sla_due_at, created_at
FROM pay.invoice_exception
WHERE company_id = :company_id AND status IN ('open', 'in_progress')
  AND sla_due_at IS NOT NULL AND sla_due_at < :now
"""

ESCALATE = """
UPDATE pay.invoice_exception
SET escalation_level = :level, escalated_at = :now, updated_at = now()
WHERE id = :exception_id AND escalation_level = :level - 1
RETURNING id
"""

COMMENT = """
INSERT INTO pay.exception_comment (exception_id, author_user_id, body)
VALUES (:exception_id, NULL, :body)
"""

OVERDUE_APPROVALS = """
SELECT count(*) FROM pay.approval_request r
JOIN pay.approval_step s ON s.approval_request_id = r.id AND s.decision = 'pending'
WHERE r.company_id = :company_id AND r.status = 'pending' AND s.due_at < :now
"""

# What needs this user: open exceptions they can act on, approvals they can decide.
MY_EXCEPTIONS = """
SELECT e.id, e.invoice_id, e.exception_type, e.severity, e.summary, e.sla_due_at,
       e.escalation_level, e.assigned_role, i.invoice_no
FROM pay.invoice_exception e JOIN pay.invoice i ON i.id = e.invoice_id
WHERE e.company_id = :company_id AND e.status IN ('open', 'in_progress', 'waiting_vendor')
  AND (CAST(:roles AS text[]) IS NULL
       OR e.assigned_role = ANY(CAST(:roles AS text[]))
       OR (e.escalation_level >= 1 AND 'ap_manager' = ANY(CAST(:roles AS text[])))
       OR ('finance_head' = ANY(CAST(:roles AS text[]))
           AND (e.escalation_level >= 2
                OR (e.escalation_level >= 1 AND e.assigned_role = 'ap_manager'))))
ORDER BY e.sla_due_at NULLS LAST
"""

MY_APPROVALS = """
SELECT r.id, r.subject_type, r.amount, s.approver_role, s.due_at,
       COALESCE(i.invoice_no, d.debit_note_no) AS reference
FROM pay.approval_request r
JOIN pay.approval_step s ON s.approval_request_id = r.id AND s.decision = 'pending'
LEFT JOIN pay.invoice i ON r.subject_type = 'invoice' AND i.id = r.subject_id
LEFT JOIN pay.debit_note d ON r.subject_type = 'debit_note' AND d.id = r.subject_id
WHERE r.company_id = :company_id AND r.status = 'pending'
  AND (CAST(:roles AS text[]) IS NULL
       OR s.approver_role = ANY(CAST(:roles AS text[]))
       OR ('finance_head' = ANY(CAST(:roles AS text[])) AND s.due_at < :now))
ORDER BY s.due_at
"""


def chain_for(assigned_role: str | None) -> tuple[str, ...]:
    """Who an overdue exception goes to, level by level."""
    if assigned_role == "finance_head":
        return ()
    return tuple(r for r in CHAIN if r != assigned_role)


def escalated_roles(assigned_role: str | None, level: int) -> tuple[str, ...]:
    return chain_for(assigned_role)[: max(level, 0)]


def run(session: Session, company: CompanyContext, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    escalated = 0
    for exc in session.execute(text(OVERDUE), {"company_id": company.company_id, "now": now}).all():
        chain = chain_for(exc.assigned_role)
        level = int(exc.escalation_level)
        if level >= len(chain):
            continue
        if level >= 1:
            period = exc.sla_due_at - exc.created_at
            if exc.escalated_at is None or now < exc.escalated_at + period:
                continue
        target = chain[level]
        if session.execute(
            text(ESCALATE), {"level": level + 1, "now": now, "exception_id": exc.id}
        ).first():
            session.execute(
                text(COMMENT),
                {
                    "exception_id": exc.id,
                    "body": f"Past its deadline: escalated to the {ROLE_NAMES[target]}.",
                },
            )
            from app.services import notifications

            notifications.exception_escalated(
                session, company.company_id, exc.id, target, level + 1
            )
            escalated += 1
    overdue_approvals = int(
        session.execute(
            text(OVERDUE_APPROVALS), {"company_id": company.company_id, "now": now}
        ).scalar_one()
    )
    return {"escalated": escalated, "overdue_approvals": overdue_approvals}


def attention(session: Session, user: CurrentUser) -> dict[str, Any]:
    now = datetime.now(UTC)
    roles = None if user.has_any_role("admin") else sorted(user.roles)
    params = {"company_id": user.company.company_id, "roles": roles, "now": now}
    exceptions = session.execute(text(MY_EXCEPTIONS), params).all()
    approvals = session.execute(text(MY_APPROVALS), params).all()
    items: list[dict[str, Any]] = []
    for e in exceptions:
        items.append(
            {
                "kind": "exception",
                "id": e.id,
                "invoice_id": e.invoice_id,
                "title": f"{e.exception_type.replace('_', ' ')} · {e.invoice_no}",
                "detail": e.summary,
                "due_at": e.sla_due_at,
                "overdue": e.sla_due_at is not None and e.sla_due_at < now,
                "escalated": int(e.escalation_level) > 0,
                "severity": e.severity,
            }
        )
    for a in approvals:
        items.append(
            {
                "kind": "approval",
                "id": a.id,
                "title": f"Approve {a.subject_type.replace('_', ' ')} · {a.reference}",
                "detail": f"Rs {a.amount} ({a.approver_role})",
                "due_at": a.due_at,
                "overdue": a.due_at is not None and a.due_at < now,
                "escalated": a.approver_role not in user.roles and a.due_at < now,
                "severity": "medium",
            }
        )
    items.sort(key=lambda i: (not i["overdue"], i["due_at"] or now))
    return {
        "total": len(items),
        "exceptions": len(exceptions),
        "approvals": len(approvals),
        "overdue": sum(1 for i in items if i["overdue"]),
        "escalated": sum(1 for i in items if i["escalated"]),
        "items": items[:15],
    }
