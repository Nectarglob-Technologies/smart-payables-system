"""Email notifications to the team that has to act (docs/notifications.md).

What sends one (each can be switched off with NOTIFY_EVENTS):
  exception.opened     a problem on an invoice -> the team it's routed to (Rules tab)
  exception.reassigned an exception passed to another team -> that team
  exception.escalated  past its deadline -> AP manager, later finance head
  approval.requested   an invoice or debit note waiting for approval -> the approver role
  approval.decided     approved / rejected / sent back -> the AP team (ap_clerk)
  invoice.needs_review a new invoice was read and waits for AP review -> the AP team

How it works: notify() writes a row in pay.notification in the same transaction as the event
(so nothing is emailed for something that was rolled back) and asks for the job
"notify.send", which sends the queued rows. One email per event and team.

Who it's for: everyone active with that role in this company (their email from Entra), or the
team mailbox from NOTIFY_TEAM_ADDRESSES. Testing: with NOTIFY_TEST_RECIPIENT every email goes
to that one address instead, and says clearly which team it was meant for: the subject starts
"[SP TEST -> Tax team]", a yellow box at the top names the team and its members, and the
headers X-SP-Team / X-SP-Event carry the team and event (for Outlook rules).
"""

import html
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.integrations.mail.base import MailSender, OutgoingMail

TEAM_NAMES: dict[str, str] = {
    "ap_clerk": "AP team",
    "ap_manager": "AP manager",
    "tax": "Tax team",
    "purchase": "Purchase team",
    "stores": "Stores team",
    "vendor_master": "Vendor master team",
    "approver": "Approvers",
    "finance_head": "Finance head",
    "admin": "Admins",
    "viewer": "Viewers",
}
MAX_ATTEMPTS = 3
BATCH = 50

TEAM_MEMBERS = """
SELECT u.email::text AS email, u.display_name
FROM pay.user_company_role r JOIN pay.app_user u ON u.id = r.user_id
WHERE r.company_id = :company_id AND r.role = :role AND u.is_active
  AND u.email IS NOT NULL AND u.email::text LIKE '%@%'
ORDER BY u.display_name
"""

INVOICE_FACTS = """
SELECT i.id, i.invoice_no, i.invoice_date, i.grand_total, i.currency, i.status,
       COALESCE(v.name, i.vendor_name_printed, 'Unknown vendor') AS vendor
FROM pay.invoice i LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.id = :invoice_id
"""

DEBIT_NOTE_FACTS = """
SELECT d.id, d.debit_note_no, d.total_amount, d.invoice_id
FROM pay.debit_note d WHERE d.id = :debit_note_id
"""

INSERT = """
INSERT INTO pay.notification
    (company_id, event, team, intended_to, subject, body_html, link, invoice_id, exception_id,
     status, reason, dedupe_key)
VALUES (:company_id, :event, :team, CAST(:intended_to AS text[]), :subject, :body_html, :link,
        :invoice_id, :exception_id, :status, :reason, :dedupe_key)
ON CONFLICT (company_id, dedupe_key) DO NOTHING
RETURNING id
"""

QUEUED = """
SELECT id, company_id, event, team, intended_to, subject, body_html, attempts
FROM pay.notification
WHERE status = 'queued'
ORDER BY created_at
LIMIT :limit
FOR UPDATE SKIP LOCKED
"""

MARK = """
UPDATE pay.notification
SET status = :status, reason = :reason, attempts = attempts + :tried, sent_to = :sent_to,
    sent_at = CASE WHEN :status = 'sent' THEN now() ELSE sent_at END
WHERE id = :id
"""

LIST = """
SELECT n.id, n.event, n.team, n.intended_to, n.sent_to, n.subject, n.status, n.reason,
       n.attempts, n.created_at, n.sent_at, n.invoice_id, n.exception_id, i.invoice_no
FROM pay.notification n LEFT JOIN pay.invoice i ON i.id = n.invoice_id
WHERE n.company_id = :company_id
  AND (CAST(:team AS text) IS NULL OR n.team = :team)
  AND (CAST(:status AS text) IS NULL OR n.status = :status)
ORDER BY n.created_at DESC
LIMIT :limit
"""

BODY = """
SELECT body_html FROM pay.notification WHERE id = :id AND company_id = :company_id
"""


@dataclass(frozen=True)
class Member:
    email: str
    name: str


def team_name(role: str) -> str:
    return TEAM_NAMES.get(role, role.replace("_", " ").capitalize())


def enabled(settings: Settings, event: str) -> bool:
    wanted = {e.strip() for e in settings.notify_events.split(",") if e.strip()}
    return event in wanted


def members(session: Session, company_id: uuid.UUID, role: str) -> list[Member]:
    rows = session.execute(text(TEAM_MEMBERS), {"company_id": company_id, "role": role}).all()
    return [Member(str(r.email), str(r.display_name)) for r in rows]


def recipients(
    session: Session, settings: Settings, company_id: uuid.UUID, role: str
) -> tuple[list[str], list[Member]]:
    """(addresses the team should get, the people in the team)."""
    people = members(session, company_id, role)
    team_mailbox = settings.notify_team_map.get(role)
    if team_mailbox:
        return team_mailbox, people
    seen: list[str] = []
    for p in people:
        if p.email.lower() not in (s.lower() for s in seen):
            seen.append(p.email)
    return seen, people


def notify(
    session: Session,
    company_id: uuid.UUID,
    event: str,
    role: str,
    *,
    title: str,
    intro: str,
    facts: Iterable[tuple[str, str]] = (),
    invoice_id: uuid.UUID | None = None,
    exception_id: uuid.UUID | None = None,
    link: str | None = None,
    dedupe_key: str,
    settings: Settings | None = None,
    force: bool = False,  # the "Send a test email" button: not limited by NOTIFY_EVENTS
) -> uuid.UUID | None:
    """Queues one email for one team. Never raises: a notification must not stop the work."""
    settings = settings or get_settings()
    if not force and not enabled(settings, event):
        return None
    try:
        with session.begin_nested():
            return _queue(
                session, settings, company_id, event, role, title, intro, list(facts),
                invoice_id, exception_id, link, dedupe_key,
            )  # fmt: skip
    except Exception:  # noqa: BLE001 - logged, and the event itself goes on
        import logging

        logging.getLogger(__name__).exception("Could not queue notification %s", event)
        return None


def _queue(
    session: Session,
    settings: Settings,
    company_id: uuid.UUID,
    event: str,
    role: str,
    title: str,
    intro: str,
    facts: list[tuple[str, str]],
    invoice_id: uuid.UUID | None,
    exception_id: uuid.UUID | None,
    link: str | None,
    dedupe_key: str,
) -> uuid.UUID | None:
    to, people = recipients(session, settings, company_id, role)
    team = team_name(role)
    test = settings.notify_test_recipient.strip()
    subject = f"[SP TEST \u2192 {team}] {title}" if test else f"[Smart Payables] {title}"
    url = link or (
        f"{settings.app_base_url.rstrip('/')}/?invoice={invoice_id}" if invoice_id else None
    )
    body = render(team, role, people, to, title, intro, facts, url, test_mode=bool(test))
    status, reason = "queued", None
    if settings.notify_provider == "none":
        status, reason = "skipped", "Notifications are off (NOTIFY_PROVIDER=none)"
    elif not to and not test:
        status, reason = "skipped", f"Nobody in the {team} has an email address"
    new_id = session.execute(
        text(INSERT),
        {
            "company_id": company_id,
            "event": event,
            "team": role,
            "intended_to": to,
            "subject": subject[:500],
            "body_html": body,
            "link": url,
            "invoice_id": invoice_id,
            "exception_id": exception_id,
            "status": status,
            "reason": reason,
            "dedupe_key": dedupe_key[:300],
        },
    ).first()
    new_id = new_id[0] if new_id else None
    if new_id is not None and status == "queued":
        from app.jobs import queue

        queue.enqueue(session, "notify.send", {}, company_id=company_id, dedupe_key="notify-send")
    return uuid.UUID(str(new_id)) if new_id else None


def render(
    team: str,
    role: str,
    people: list[Member],
    to: list[str],
    title: str,
    intro: str,
    facts: list[tuple[str, str]],
    url: str | None,
    *,
    test_mode: bool,
) -> str:
    e = html.escape
    parts = ['<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222">']
    if test_mode:
        names = ", ".join(f"{p.name} &lt;{e(p.email)}&gt;" for p in people) or "nobody yet"
        would = ", ".join(e(a) for a in to) or "nobody (no email addresses)"
        parts.append(
            '<div style="border:2px solid #c19c00;background:#fff4ce;padding:10px 14px;'
            'margin-bottom:16px;border-radius:4px">'
            f"<b>TEST NOTIFICATION, meant for: {e(team)}</b> (role <code>{e(role)}</code>)<br>"
            f"Team members: {names}<br>"
            f"In production this would go to: {would}</div>"
        )
    parts.append(
        f'<div style="font-size:12px;color:#666;margin-bottom:4px">For the {e(team)}</div>'
        f'<h2 style="margin:0 0 10px;font-size:18px">{e(title)}</h2>'
        f"<p>{e(intro)}</p>"
    )
    if facts:
        parts.append('<table style="border-collapse:collapse;margin:8px 0 14px">')
        for label, value in facts:
            parts.append(
                f'<tr><td style="padding:3px 14px 3px 0;color:#666">{e(label)}</td>'
                f'<td style="padding:3px 0"><b>{e(value)}</b></td></tr>'
            )
        parts.append("</table>")
    if url:
        parts.append(
            f'<p><a href="{e(url)}" style="background:#0f6cbd;color:#fff;padding:8px 14px;'
            'border-radius:4px;text-decoration:none">Open in Smart Payables</a></p>'
        )
    parts.append(
        '<p style="font-size:12px;color:#888;margin-top:20px">Sent automatically by Smart '
        "Payables. Please don't reply to this email.</p></div>"
    )
    return "".join(parts)


# ------------------------------------------------------------------ sending (job notify.send)


def send_queued(
    session: Session, sender: MailSender, settings: Settings | None = None, limit: int = BATCH
) -> dict[str, int]:
    """Sends what's queued. A failed send is tried again on the next run, up to 3 times."""
    settings = settings or get_settings()
    test = settings.notify_test_recipient.strip()
    counts = {"sent": 0, "failed": 0, "retry": 0}
    for row in session.execute(text(QUEUED), {"limit": limit}).all():
        to = [test] if test else list(row.intended_to or [])
        if not to:
            session.execute(
                text(MARK),
                {"id": row.id, "status": "skipped", "reason": "No addresses", "tried": 0,
                 "sent_to": None},
            )  # fmt: skip
            continue
        mail = OutgoingMail(
            to=to,
            subject=row.subject,
            html=row.body_html,
            headers={
                "X-SP-Team": team_name(row.team),
                "X-SP-Role": row.team,
                "X-SP-Event": row.event,
                "X-SP-Test": "yes" if test else "no",
            },
        )
        try:
            sender.send_mail(mail)
        except Exception as exc:  # noqa: BLE001 - kept on the row, shown on the screen
            last = int(row.attempts) + 1 >= MAX_ATTEMPTS
            session.execute(
                text(MARK),
                {"id": row.id, "status": "failed" if last else "queued",
                 "reason": str(exc)[:1000], "tried": 1, "sent_to": None},
            )  # fmt: skip
            counts["failed" if last else "retry"] += 1
            continue
        session.execute(
            text(MARK),
            {"id": row.id, "status": "sent", "reason": None, "tried": 1, "sent_to": to},
        )
        counts["sent"] += 1
    return counts


# ------------------------------------------------------------------ the screen


def list_notifications(
    session: Session,
    company_id: uuid.UUID,
    team: str | None = None,
    status: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(LIST),
        {"company_id": company_id, "team": team or None, "status": status or None,
         "limit": min(max(limit, 1), 1000)},
    ).all()  # fmt: skip
    return [
        {
            "id": str(r.id),
            "event": r.event,
            "team": r.team,
            "team_name": team_name(r.team),
            "intended_to": list(r.intended_to or []),
            "sent_to": list(r.sent_to or []),
            "subject": r.subject,
            "status": r.status,
            "reason": r.reason,
            "attempts": int(r.attempts),
            "created_at": r.created_at.isoformat(),
            "sent_at": r.sent_at.isoformat() if r.sent_at else None,
            "invoice_id": str(r.invoice_id) if r.invoice_id else None,
            "invoice_no": r.invoice_no,
        }
        for r in rows
    ]


def body_of(session: Session, company_id: uuid.UUID, notification_id: uuid.UUID) -> str | None:
    row = session.execute(text(BODY), {"id": notification_id, "company_id": company_id}).first()
    return str(row.body_html) if row else None


# ------------------------------------------------------------------ the events


def money(amount: Any, currency: str = "INR") -> str:
    value = Decimal(str(amount or 0)).quantize(Decimal("0.01"))
    symbol = "\u20b9" if currency == "INR" else f"{currency} "
    return f"{symbol}{value:,}"


def _invoice(session: Session, invoice_id: uuid.UUID) -> Any:
    return session.execute(text(INVOICE_FACTS), {"invoice_id": invoice_id}).first()


def _invoice_facts(inv: Any) -> list[tuple[str, str]]:
    if inv is None:
        return []
    return [
        ("Invoice", str(inv.invoice_no)),
        ("Vendor", str(inv.vendor)),
        ("Date", inv.invoice_date.strftime("%d %b %Y") if inv.invoice_date else ""),
        ("Amount", money(inv.grand_total, (inv.currency or "INR").strip())),
    ]


def exception_opened(
    session: Session,
    company_id: uuid.UUID,
    invoice_id: uuid.UUID,
    exception_id: uuid.UUID,
    exception_type: str,
    summary: str,
    role: str,
    severity: str,
    sla_hours: int,
) -> None:
    inv = _invoice(session, invoice_id)
    kind = exception_type.replace("_", " ")
    notify(
        session, company_id, "exception.opened", role,
        title=f"Action needed: {kind} on invoice {inv.invoice_no if inv else ''}".strip(),
        intro=summary,
        facts=[*_invoice_facts(inv), ("Problem", kind), ("Severity", severity),
               ("Deadline", f"{sla_hours} hours")],
        invoice_id=invoice_id, exception_id=exception_id,
        dedupe_key=f"exception.opened:{exception_id}",
    )  # fmt: skip


def exception_reassigned(
    session: Session,
    company_id: uuid.UUID,
    exc: Any,
    role: str,
    by: str,
    person: str | None,
    note: str | None,
    assignment_no: int,
) -> None:
    inv = _invoice(session, exc.invoice_id)
    kind = str(exc.exception_type).replace("_", " ")
    facts = [*_invoice_facts(inv), ("Problem", kind), ("Passed on by", by)]
    if person:
        facts.append(("For", person))
    if note:
        facts.append(("Note", note))
    notify(
        session, company_id, "exception.reassigned", role,
        title=f"Passed to you: {kind} on invoice {inv.invoice_no if inv else ''}".strip(),
        intro=str(exc.summary or ""),
        facts=facts, invoice_id=exc.invoice_id, exception_id=exc.id,
        dedupe_key=f"exception.reassigned:{exc.id}:{assignment_no}",
    )  # fmt: skip


def exception_escalated(
    session: Session, company_id: uuid.UUID, exception_id: uuid.UUID, role: str, level: int
) -> None:
    row = session.execute(
        text(
            "SELECT invoice_id, exception_type, summary, assigned_role, sla_due_at "
            "FROM pay.invoice_exception WHERE id = :id"
        ),
        {"id": exception_id},
    ).first()
    if row is None:
        return
    inv = _invoice(session, row.invoice_id)
    kind = str(row.exception_type).replace("_", " ")
    notify(
        session, company_id, "exception.escalated", role,
        title=f"Overdue, escalated to you: {kind} on invoice "
              f"{inv.invoice_no if inv else ''}".strip(),
        intro=f"The {team_name(row.assigned_role or 'ap_manager')} hasn't closed this problem "
              f"by its deadline. {row.summary or ''}",
        facts=[*_invoice_facts(inv), ("Problem", kind),
               ("Was with", team_name(row.assigned_role or "ap_manager")),
               ("Deadline was", row.sla_due_at.strftime("%d %b %Y %H:%M UTC")
                if row.sla_due_at else "")],
        invoice_id=row.invoice_id, exception_id=exception_id,
        dedupe_key=f"exception.escalated:{exception_id}:{level}",
    )  # fmt: skip


def approval_requested(
    session: Session,
    company_id: uuid.UUID,
    request_id: uuid.UUID,
    subject_type: str,
    subject_id: uuid.UUID,
    role: str,
    amount: Decimal,
    rule: str,
    hours: int,
) -> None:
    if subject_type == "debit_note":
        dn = session.execute(text(DEBIT_NOTE_FACTS), {"debit_note_id": subject_id}).first()
        inv = _invoice(session, dn.invoice_id) if dn else None
        title = f"Approve debit note {dn.debit_note_no if dn else ''}".strip()
        facts = [("Debit note", str(dn.debit_note_no) if dn else ""),
                 ("Amount", money(dn.total_amount) if dn else ""),
                 *(_invoice_facts(inv)[:2] if inv else [])]  # fmt: skip
        invoice_id = dn.invoice_id if dn else None
        intro = "A debit note for this invoice is waiting for your approval."
    else:
        inv = _invoice(session, subject_id)
        title = f"Approve invoice {inv.invoice_no if inv else ''}".strip()
        facts = _invoice_facts(inv)
        invoice_id = subject_id
        intro = "This invoice passed its checks and is waiting for your approval."
    facts = [*facts, ("Value for approval", money(amount))]
    if rule:
        facts.append(("Rule", rule))
    facts.append(("Please decide within", f"{hours} hours"))
    notify(
        session, company_id, "approval.requested", role,
        title=title, intro=intro, facts=facts, invoice_id=invoice_id,
        dedupe_key=f"approval.requested:{request_id}",
    )  # fmt: skip


def approval_decided(
    session: Session,
    company_id: uuid.UUID,
    request_id: uuid.UUID,
    subject_type: str,
    subject_id: uuid.UUID,
    decision: str,
    by: str,
    comment: str | None,
) -> None:
    word = {"approve": "Approved", "reject": "Rejected", "send_back": "Sent back"}[decision]
    if subject_type == "debit_note":
        dn = session.execute(text(DEBIT_NOTE_FACTS), {"debit_note_id": subject_id}).first()
        ref = f"debit note {dn.debit_note_no}" if dn else "debit note"
        invoice_id = dn.invoice_id if dn else None
        facts: list[tuple[str, str]] = [("Debit note", str(dn.debit_note_no) if dn else "")]
    else:
        inv = _invoice(session, subject_id)
        ref = f"invoice {inv.invoice_no}" if inv else "invoice"
        invoice_id = subject_id
        facts = _invoice_facts(inv)
    intro = {
        "approve": "It was approved and is being posted to Business Central.",
        "reject": "It was rejected. No further action unless the vendor sends a new one.",
        "send_back": "It was sent back to AP for review. Please check the reason and fix it.",
    }[decision]
    facts = [*facts, ("Decision", word), ("By", by)]
    if comment:
        facts.append(("Reason / comment", comment))
    notify(
        session, company_id, "approval.decided", "ap_clerk",
        title=f"{word}: {ref}", intro=intro, facts=facts, invoice_id=invoice_id,
        dedupe_key=f"approval.decided:{request_id}",
    )  # fmt: skip


def invoice_needs_review(session: Session, company_id: uuid.UUID, invoice_id: uuid.UUID) -> None:
    inv = _invoice(session, invoice_id)
    notify(
        session, company_id, "invoice.needs_review", "ap_clerk",
        title=f"New invoice to review: {inv.invoice_no if inv else ''}".strip(),
        intro="A new invoice was read automatically and is waiting for AP review.",
        facts=_invoice_facts(inv), invoice_id=invoice_id,
        dedupe_key=f"invoice.needs_review:{invoice_id}",
    )  # fmt: skip
