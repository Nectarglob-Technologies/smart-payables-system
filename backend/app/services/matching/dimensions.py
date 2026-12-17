"""Division / Location for invoice lines (B4b).

Where each line's cost goes in BC: the location and the two global dimensions (dimension 1 =
Division). Worked out after every match, in this order:

1. a person's choice (kept as it is)
2. the receipts the line is matched to: if they're at different locations the line is split,
   by the amount matched at each
3. the PO line (services, 2-way matches)
4. a charge spread over receipt lines (B2): split like the spread
5. the vendor's default (vendors that bill without a PO, set on the Vendors tab)

A line left without a location or Division gets a warning (BC may refuse to post it, B6).
"""

import uuid
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CurrentUser
from app.services import audit

CENT = Decimal("0.01")
EDIT_ROLES = ("ap_clerk", "ap_manager", "purchase", "stores")

LINES = """
SELECT l.id, l.line_no, l.qty, l.taxable_amount, i.vendor_id,
       v.default_location_code, v.default_dimension_1_code, v.default_dimension_2_code
FROM pay.invoice_line l
JOIN pay.invoice i ON i.id = l.invoice_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE l.invoice_id = :invoice_id
ORDER BY l.line_no
"""

MANUAL_LINES = """
SELECT DISTINCT d.invoice_line_id FROM pay.invoice_line_dimension d
JOIN pay.invoice_line l ON l.id = d.invoice_line_id
WHERE l.invoice_id = :invoice_id AND d.source = 'manual'
"""

CLEAR_AUTOMATIC = """
DELETE FROM pay.invoice_line_dimension d USING pay.invoice_line l
WHERE l.id = d.invoice_line_id AND l.invoice_id = :invoice_id AND d.source <> 'manual'
"""

# What the current match says: per invoice line, the receipt line's (else the PO line's)
# location and dimensions, with the quantity and amount matched there
FROM_MATCH = """
SELECT a.invoice_line_id,
       COALESCE(g.location_code, pl.location_code) AS location_code,
       COALESCE(g.dimension_1_code, pl.dimension_1_code) AS dimension_1_code,
       COALESCE(g.dimension_2_code, pl.dimension_2_code) AS dimension_2_code,
       CASE WHEN a.goods_receipt_line_id IS NULL THEN 'po' ELSE 'receipt' END AS source,
       sum(a.qty_allocated) AS qty, sum(a.amount_allocated) AS amount
FROM pay.match_allocation a
JOIN pay.match_run r ON r.id = a.match_run_id AND r.is_current
JOIN pay.purchase_order_line pl ON pl.id = a.purchase_order_line_id
LEFT JOIN pay.goods_receipt_line g ON g.id = a.goods_receipt_line_id
WHERE r.invoice_id = :invoice_id
GROUP BY 1, 2, 3, 4, 5
"""

FROM_CHARGES = """
SELECT c.invoice_line_id, g.location_code, g.dimension_1_code, g.dimension_2_code,
       'charge' AS source, NULL AS qty, sum(c.amount) AS amount
FROM pay.charge_assignment c
JOIN pay.invoice_line l ON l.id = c.invoice_line_id
JOIN pay.goods_receipt_line g ON g.id = c.goods_receipt_line_id
WHERE l.invoice_id = :invoice_id
GROUP BY 1, 2, 3, 4
"""

INSERT = """
INSERT INTO pay.invoice_line_dimension
    (invoice_line_id, location_code, dimension_1_code, dimension_2_code, qty, amount, source,
     created_by)
VALUES (:line_id, :location_code, :dimension_1_code, :dimension_2_code, :qty, :amount, :source,
        :user_id)
"""

FOR_INVOICE = """
SELECT d.invoice_line_id, l.line_no, d.location_code, d.dimension_1_code, d.dimension_2_code,
       d.qty, d.amount, d.source
FROM pay.invoice_line_dimension d
JOIN pay.invoice_line l ON l.id = d.invoice_line_id
WHERE l.invoice_id = :invoice_id
ORDER BY l.line_no, d.amount DESC
"""

LINE_BY_NO = """
SELECT l.id, l.qty, l.taxable_amount, i.status FROM pay.invoice_line l
JOIN pay.invoice i ON i.id = l.invoice_id
WHERE l.invoice_id = :invoice_id AND l.line_no = :line_no AND i.company_id = :company_id
"""
CLEAR_LINE = "DELETE FROM pay.invoice_line_dimension WHERE invoice_line_id = :line_id"
KNOWN_LOCATION = """
SELECT count(*) AS locations, count(*) FILTER (WHERE code = :code) AS found
FROM pay.location WHERE company_id = :company_id
"""
CHANGEABLE = ("needs_review", "validating", "exception", "pending_approval")


class DimensionError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def refresh(session: Session, invoice_id: uuid.UUID) -> list[str]:
    """Works out every line's location and dimensions again (a person's choice stays).
    Returns the warnings for lines left without a location or Division."""
    lines = session.execute(text(LINES), {"invoice_id": invoice_id}).all()
    manual = {r.invoice_line_id for r in session.execute(text(MANUAL_LINES),
                                                          {"invoice_id": invoice_id})}  # fmt: skip
    session.execute(text(CLEAR_AUTOMATIC), {"invoice_id": invoice_id})
    parts: dict[Any, list[Any]] = defaultdict(list)
    for sql in (FROM_MATCH, FROM_CHARGES):
        for row in session.execute(text(sql), {"invoice_id": invoice_id}):
            parts[row.invoice_line_id].append(row)
    for line in lines:
        if line.id in manual:
            continue
        found = parts.get(line.id) or []
        if found:
            for share in split(line, found):
                session.execute(text(INSERT), {**share, "line_id": line.id, "user_id": None})
        elif line.default_location_code or line.default_dimension_1_code:
            session.execute(
                text(INSERT),
                {"line_id": line.id, "location_code": line.default_location_code,
                 "dimension_1_code": line.default_dimension_1_code,
                 "dimension_2_code": line.default_dimension_2_code, "qty": line.qty,
                 "amount": Decimal(line.taxable_amount), "source": "vendor", "user_id": None},
            )  # fmt: skip
    return warnings(session, invoice_id)


def split(line: Any, parts: list[Any]) -> list[dict[str, Any]]:
    """The line's taxable value (and quantity) over the places it was matched, in proportion
    to the amount matched at each; rounding left on the biggest part. Parts with the same
    location and dimensions are one."""
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for p in parts:
        key = (p.location_code, p.dimension_1_code, p.dimension_2_code)
        m = merged.setdefault(
            key, {"location_code": key[0], "dimension_1_code": key[1], "dimension_2_code": key[2],
                  "source": p.source, "qty": Decimal(0), "weight": Decimal(0)},
        )  # fmt: skip
        m["qty"] += Decimal(p.qty or 0)
        m["weight"] += Decimal(p.amount or 0)
    rows = sorted(merged.values(), key=lambda m: -m["weight"])
    total_weight = sum((m["weight"] for m in rows), Decimal(0))
    taxable = Decimal(line.taxable_amount or 0)
    if len(rows) == 1 or total_weight <= 0:
        first = rows[0]
        return [{**_clean(first), "qty": line.qty if len(rows) == 1 else first["qty"] or None,
                 "amount": taxable}]  # fmt: skip
    out = []
    for m in rows:
        amount = (taxable * m["weight"] / total_weight).quantize(CENT, rounding=ROUND_HALF_UP)
        out.append({**_clean(m), "qty": m["qty"] or None, "amount": amount})
    out[0]["amount"] += taxable - sum((r["amount"] for r in out), Decimal(0))
    return out


def _clean(m: dict[str, Any]) -> dict[str, Any]:
    return {k: m[k] for k in ("location_code", "dimension_1_code", "dimension_2_code", "source")}


def for_invoice(session: Session, invoice_id: uuid.UUID) -> list[dict[str, Any]]:
    return [_row(r) for r in session.execute(text(FOR_INVOICE), {"invoice_id": invoice_id})]


def warnings(session: Session, invoice_id: uuid.UUID) -> list[str]:
    rows = for_invoice(session, invoice_id)
    lines = session.execute(text(LINES), {"invoice_id": invoice_id}).all()
    out = []
    for line in lines:
        mine = [r for r in rows if r["invoice_line_id"] == line.id]
        if not mine:
            out.append(
                f"Line {line.line_no}: no location or Division (set it, or a vendor default)"
            )
        elif any(not r["location_code"] for r in mine):
            out.append(f"Line {line.line_no}: no location")
        elif any(not r["dimension_1_code"] for r in mine):
            out.append(f"Line {line.line_no}: no Division (dimension 1)")
    return out


def set_line(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    line_no: int,
    values: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """A person's location and dimensions for the whole line; None = work it out again."""
    if not user.has_any_role(*EDIT_ROLES):
        raise DimensionError(403, "Only AP, Purchase and Stores can change Division / Location")
    line = session.execute(
        text(LINE_BY_NO),
        {"invoice_id": invoice_id, "line_no": line_no, "company_id": user.company.company_id},
    ).first()
    if line is None:
        raise DimensionError(404, f"Line {line_no} not found")
    if line.status not in CHANGEABLE:
        raise DimensionError(409, f"Invoice is '{line.status}': Division / Location are fixed")
    session.execute(text(CLEAR_LINE), {"line_id": line.id})
    chosen = None
    if values and any(values.get(k) for k in ("location_code", "dimension_1_code")):
        chosen = {k: (str(values.get(k) or "").strip().upper() or None)
                  for k in ("location_code", "dimension_1_code", "dimension_2_code")}  # fmt: skip
        if chosen["location_code"]:
            known = session.execute(
                text(KNOWN_LOCATION),
                {"company_id": user.company.company_id, "code": chosen["location_code"]},
            ).one()
            if known.locations and not known.found:
                raise DimensionError(422, f"Location {chosen['location_code']} isn't in BC")
        session.execute(
            text(INSERT),
            {"line_id": line.id, **chosen, "qty": line.qty,
             "amount": Decimal(line.taxable_amount), "source": "manual", "user_id": user.id},
        )  # fmt: skip
    else:
        refresh(session, invoice_id)
    audit.record(session, audit.actor_for(user), "invoice.dimensions", "invoice", invoice_id,
                 after={"line": line_no, "dimensions": chosen or "automatic"})  # fmt: skip
    return [r for r in for_invoice(session, invoice_id) if r["line_no"] == line_no]


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
