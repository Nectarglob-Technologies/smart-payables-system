"""Exception ageing (B3): how long problems have been open, with whom, and why they closed.

Open: every open exception with its age bucket (0-2, 3-7, 8-15, 16-30, over 30 days), team,
person, deadline (overdue first) and the time each team held it (from the hand-offs).
Closed (last N days): the same, plus the reason it was closed and how long it took.
The fuller reports come in B5; this is for daily work.
"""

import csv
import io
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.services.exceptions import reasons as rs
from app.services.exceptions import sql as q

BUCKETS: list[tuple[str, int, int | None]] = [
    ("0-2 days", 0, 2),
    ("3-7 days", 3, 7),
    ("8-15 days", 8, 15),
    ("16-30 days", 16, 30),
    ("over 30 days", 31, None),
]


def bucket(days: int) -> str:
    for name, low, high in BUCKETS:
        if days >= low and (high is None or days <= high):
            return name
    return BUCKETS[0][0]


def held_by_team(periods: list[tuple[str | None, datetime]], end: datetime) -> dict[str, float]:
    """Hand-offs (team, from) -> hours per team label, in the order the teams held it."""
    out: dict[str, float] = {}
    for i, (role, start) in enumerate(periods):
        stop = periods[i + 1][1] if i + 1 < len(periods) else end
        team = rs.TEAMS.get(role or "", role or "?")
        out[team] = round(out.get(team, 0.0) + (stop - start).total_seconds() / 3600, 1)
    return out


def report(
    session: Session,
    company: CompanyContext,
    status: Literal["open", "closed"] = "open",
    days: int = 90,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    rows = session.execute(
        text(q.AGEING_ROWS),
        {"company_id": company.company_id, "closed": status == "closed",
         "days": max(1, min(days, 3650))},
    ).all()  # fmt: skip
    periods: dict[uuid.UUID, list[tuple[str | None, datetime]]] = defaultdict(list)
    if rows:
        for a in session.execute(text(q.AGEING_ASSIGNMENTS), {"ids": [str(r.id) for r in rows]}):
            periods[a.exception_id].append((a.assigned_role, a.from_at))
    reasons: dict[str, list[rs.Reason]] = {}
    out = []
    for r in rows:
        end = r.resolved_at or now
        age = max(0, (end - r.created_at).days)
        held = held_by_team(periods.get(r.id) or [(r.assigned_role, r.created_at)], end)
        label = None
        if r.resolution_code:
            if r.exception_type not in reasons:
                reasons[r.exception_type] = rs.for_type(session, company.company_id,
                                                        r.exception_type)  # fmt: skip
            label = rs.label(r.resolution_code, reasons[r.exception_type])
        out.append(
            {
                "id": r.id,
                "invoice_id": r.invoice_id,
                "invoice_no": r.invoice_no,
                "invoice_date": r.invoice_date,
                "vendor": r.vendor_name,
                "vendor_no": r.vendor_no,
                "grand_total": r.grand_total,
                "exception_type": r.exception_type,
                "severity": r.severity,
                "status": r.status,
                "summary": r.summary,
                "team": rs.TEAMS.get(r.assigned_role or "", r.assigned_role),
                "person": r.assigned_user_name,
                "escalation_level": r.escalation_level,
                "created_at": r.created_at,
                "sla_due_at": r.sla_due_at,
                "overdue": status == "open" and r.sla_due_at is not None and r.sla_due_at < now,
                "resolved_at": r.resolved_at,
                "age_days": age,
                "bucket": bucket(age),
                "reason_code": r.resolution_code,
                "reason": label,
                "note": r.resolution_note,
                "held_hours": held,
            }
        )
    out.sort(key=lambda x: (not x["overdue"], -x["age_days"]))
    return {
        "status": status,
        "buckets": [b[0] for b in BUCKETS],
        "rows": out,
        "by_team": _grouped(out, "team"),
        "by_type": _grouped(out, "exception_type"),
        "by_reason": _grouped(out, "reason") if status == "closed" else [],
    }


def _grouped(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        name = r[key] or "(none)"
        g = groups.setdefault(
            name, {"name": name, "total": 0, "overdue": 0, **{b[0]: 0 for b in BUCKETS}}
        )
        g["total"] += 1
        g["overdue"] += 1 if r["overdue"] else 0
        g[r["bucket"]] += 1
    return sorted(groups.values(), key=lambda g: (-g["overdue"], -g["total"], g["name"]))


COLUMNS = [
    ("invoice_no", "Invoice"), ("vendor_no", "Vendor no."), ("vendor", "Vendor"),
    ("exception_type", "Type"), ("severity", "Severity"), ("status", "Status"),
    ("team", "Team"), ("person", "Person"), ("age_days", "Age (days)"), ("bucket", "Age"),
    ("overdue", "Overdue"), ("sla_due_at", "Deadline"), ("created_at", "Opened"),
    ("resolved_at", "Closed"), ("reason", "Reason"), ("note", "Note"),
    ("held_hours", "Hours per team"), ("summary", "Problem"),
]  # fmt: skip


def to_csv(rows: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([title for _, title in COLUMNS])
    for r in rows:
        values = []
        for key, _ in COLUMNS:
            v = r.get(key)
            if key == "held_hours":
                v = "; ".join(f"{team} {hours}h" for team, hours in (v or {}).items())
            elif isinstance(v, datetime):
                v = v.strftime("%d-%m-%Y %H:%M")
            elif isinstance(v, bool):
                v = "yes" if v else ""
            values.append("" if v is None else v)
        writer.writerow(values)
    return "﻿" + buffer.getvalue()  # BOM: Excel opens the ₹ and names correctly
