"""Reason codes for closing an exception (B3).

The reasons a person can pick come from the resolution_reasons rule table (Rules tab): per
exception type a list of codes, each owned by a team, closing as "resolved" (fixed: check
again) or "waived" (accepted as it is), some needing a note. "OTHER" applies to every type
and always needs a note. Closures the system makes itself (auto cleared, the workbench,
duplicate and bank decisions ...) have fixed codes below.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.rules import engine
from app.rules.service import decide

OTHER = "OTHER"
BEFORE_B3 = "Other (before B3)"

# Codes set by the system or by decision buttons, not chosen from the list
SYSTEM: dict[str, str] = {
    "auto_cleared": "Check passes now (closed automatically)",
    "workbench": "Decided in the resolution workbench",
    "accepted": "Difference accepted",
    "debit_note": "Debit note for the difference",
    "duplicate_confirmed": "Confirmed duplicate",
    "not_duplicate": "Not a duplicate",
    "bank_verified": "Bank account verified",
    "retried": "Posting retried",
    "invoice_rejected": "Invoice rejected",
    "cancelled": "Cancelled",
    # before B3, people closed with free text only
    "resolved": BEFORE_B3,
    "waived": BEFORE_B3,
}

TEAMS: dict[str, str] = {
    "purchase": "Purchase",
    "stores": "Stores",
    "ap_manager": "Accounts",
    "ap_clerk": "Accounts",
    "tax": "Tax",
    "vendor_master": "Vendor master",
    "finance_head": "Finance",
    "approver": "Approvers",
}


@dataclass(frozen=True)
class Reason:
    code: str
    label: str
    team: str  # role code; "" = any team
    close_as: str  # resolved, waived or "" (either)
    note_required: bool

    def fits(self, how: str) -> bool:
        return self.close_as in ("", how)


def for_type(session: Session, company_id: uuid.UUID, exception_type: str) -> list[Reason]:
    try:
        rows = decide(session, company_id, "resolution_reasons", {"exceptionType": exception_type})
    except (LookupError, engine.RuleError):
        rows = []
    found = [
        Reason(
            str(r.get("code") or ""),
            str(r.get("label") or r.get("code") or ""),
            str(r.get("team") or ""),
            str(r.get("closeAs") or ""),
            bool(r.get("noteRequired")),
        )
        for r in (rows if isinstance(rows, list) else [])
        if r.get("code")
    ]
    if not any(r.code == OTHER for r in found):
        found.append(Reason(OTHER, "Other (explain in the note)", "", "", True))
    return found


def label(code: str | None, reasons: list[Reason] | None = None) -> str | None:
    """The text shown for a closure code."""
    if not code:
        return None
    for r in reasons or []:
        if r.code == code:
            return r.label
    if code in SYSTEM:
        return SYSTEM[code]
    if code.startswith("itc_"):
        return f"ITC: {code[4:].replace('_', ' ')}"
    return code.replace("_", " ").capitalize()


def as_dict(r: Reason) -> dict[str, Any]:
    return {
        "code": r.code,
        "label": r.label,
        "team": r.team,
        "team_label": TEAMS.get(r.team, ""),
        "close_as": r.close_as,
        "note_required": r.note_required,
    }
