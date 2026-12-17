"""Per-vendor learning from corrections (B4b).

When a person changes a value on the review screen, the change is remembered for that vendor
and field: "on Apex invoices, UOM 'NOS' is 'PCS'", "Ganesh Roadlines never prints the place of
supply: it's 27". The next time that vendor's invoice is read:

- seen on 1-2 invoices: a hint next to the field ("last time changed to 'PCS'")
- seen on 3 or more: the value is changed by itself, marked "learned" (and kept amber), so a
  person sees it and can undo it with one click; an undo switches the lesson off

Only labels, codes and fixed values are learned, never amounts, rates, numbers or dates: a
one-off figure must never be copied onto the next invoice. Lessons belong to one vendor.
"""

import uuid
from dataclasses import replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.base import ExtractedInvoice, Field
from app.services.invoices import normalize as n

THRESHOLD = 3  # identical corrections (on different invoices) before a lesson is applied
LEARNED_CONFIDENCE = 0.85  # below 0.90: shown amber on the review screen

LEARNABLE: dict[str, frozenset[str]] = {
    "header": frozenset(
        {
            "vendor_gstin",
            "buyer_gstin",
            "place_of_supply",
            "bank_ifsc",
            "currency",
            "reverse_charge",
        }  # fmt: skip
    ),
    "line": frozenset({"uom", "hsn_sac_code", "item_code"}),
}

ACTIVE = """
SELECT id, scope, field_name, from_value, to_value, times_seen
FROM pay.vendor_lesson
WHERE vendor_id = :vendor_id AND is_active
ORDER BY times_seen DESC, last_seen_at DESC
"""
APPLIED = """
UPDATE pay.vendor_lesson SET times_applied = times_applied + 1
WHERE id = ANY(CAST(:ids AS uuid[]))
"""
RECORD = """
INSERT INTO pay.vendor_lesson
    (vendor_id, scope, field_name, from_value, to_value, last_invoice_id)
VALUES (:vendor_id, :scope, :field_name, :from_value, :to_value, :invoice_id)
ON CONFLICT (vendor_id, scope, field_name, from_value, to_value) DO UPDATE SET
    times_seen = pay.vendor_lesson.times_seen
        + CASE WHEN pay.vendor_lesson.last_invoice_id IS DISTINCT FROM EXCLUDED.last_invoice_id
               THEN 1 ELSE 0 END,
    last_invoice_id = EXCLUDED.last_invoice_id,
    last_seen_at = now(),
    is_active = true
"""
REJECT = """
UPDATE pay.vendor_lesson SET is_active = false
WHERE vendor_id = :vendor_id AND scope = :scope AND field_name = :field_name
  AND from_value = :from_value AND to_value = :to_value
"""
FOR_VENDOR = """
SELECT id, scope, field_name, from_value, to_value, times_seen, times_applied, is_active,
       last_seen_at, created_at
FROM pay.vendor_lesson WHERE vendor_id = :vendor_id
ORDER BY is_active DESC, times_seen DESC, field_name
"""
DELETE = "DELETE FROM pay.vendor_lesson WHERE id = :lesson_id AND vendor_id = :vendor_id"
# How often this vendor's invoices needed corrections (read by the AI, not typed in)
STATS = """
SELECT count(*) AS invoices,
       count(*) FILTER (WHERE NOT EXISTS (
           SELECT 1 FROM pay.extracted_field f
           WHERE f.invoice_id = i.id AND f.corrected_value IS NOT NULL)) AS clean,
       (SELECT count(*) FROM pay.extracted_field f JOIN pay.invoice j ON j.id = f.invoice_id
        WHERE j.vendor_id = :vendor_id AND f.corrected_value IS NOT NULL) AS corrections
FROM pay.invoice i
WHERE i.vendor_id = :vendor_id AND i.status NOT IN ('needs_review', 'cancelled')
  AND EXISTS (SELECT 1 FROM pay.extraction_run r WHERE r.document_id = i.document_id
              AND r.provider <> 'manual')
"""


def key(field: str, value: Any) -> str:
    """The value as compared and stored ('' = not found)."""
    if value is None:
        return ""
    if field == "place_of_supply":
        return n.state_code(str(value)) or n.clean(str(value)) or ""
    if field == "currency":
        return n.currency(str(value)) or (n.clean(str(value)) or "").upper()
    if field == "reverse_charge":
        return "Yes" if n.yes(str(value)) else "No"
    if field in ("vendor_gstin", "buyer_gstin", "bank_ifsc", "hsn_sac_code"):
        return n.clean_code(str(value)) or ""
    if field == "uom":
        return (n.clean(str(value)) or "").upper()
    return n.clean(str(value)) or ""


def apply(
    session: Session, vendor_id: uuid.UUID, result: ExtractedInvoice
) -> tuple[ExtractedInvoice, dict[tuple[Any, ...], str | None]]:
    """The vendor's lessons applied to a reading. Returns the new reading and, for every value
    changed, what was printed (kept as the raw value, so a person can undo)."""
    lessons: dict[tuple[str, str, str], Any] = {}
    for row in session.execute(text(ACTIVE), {"vendor_id": vendor_id}):
        lessons.setdefault((row.scope, row.field_name, row.from_value), row)  # most seen first
    if not lessons:
        return result, {}
    applied: list[str] = []
    printed: dict[tuple[Any, ...], str | None] = {}

    def learn(scope: str, name: str, fld: Field | None, where: tuple[Any, ...]) -> Field | None:
        lesson = lessons.get((scope, name, key(name, fld.value if fld else None)))
        if lesson is None:
            return fld
        if lesson.times_seen >= THRESHOLD:
            applied.append(str(lesson.id))
            printed[where] = fld.value if fld else None
            return Field(
                lesson.to_value,
                min(fld.confidence if fld else LEARNED_CONFIDENCE, LEARNED_CONFIDENCE),
                fld.page if fld else None,
                fld.box if fld else None,
                source="learned",
                note=f"learned from {lesson.times_seen} corrections "
                f"(printed: {fld.value if fld and fld.value else 'nothing'})",
            )
        if fld is None:
            return None
        hint = f"last time changed to '{lesson.to_value}' ({lesson.times_seen}x)"
        return replace(fld, note=f"{fld.note}; {hint}" if fld.note else hint)

    fields = dict(result.fields)
    for name in LEARNABLE["header"]:
        changed = learn("header", name, fields.get(name), ("header", name))
        if changed is not None:
            fields[name] = changed
    lines = []
    for index, line in enumerate(result.lines):
        line_fields = dict(line.fields)
        for name in LEARNABLE["line"]:
            changed = learn("line", name, line_fields.get(name), ("line", index, name))
            if changed is not None:
                line_fields[name] = changed
        lines.append(replace(line, fields=line_fields))
    if applied:
        session.execute(text(APPLIED), {"ids": applied})
    return replace(result, fields=fields, lines=lines), printed


def record(
    session: Session,
    vendor_id: uuid.UUID | None,
    invoice_id: uuid.UUID,
    scope: str,
    field: str,
    read: Any,
    new: Any,
    source: str | None,
) -> None:
    """A person changed a value: remember it (or, if they undid a learned value, switch that
    lesson off)."""
    if vendor_id is None or field not in LEARNABLE.get(scope, frozenset()):
        return
    params = {"vendor_id": vendor_id, "scope": scope, "field_name": field}
    if source == "learned":  # read = what was printed, the current value was learned
        return
    before, after = key(field, read), key(field, new)
    if before == after or not after:
        return
    session.execute(
        text(RECORD),
        {**params, "from_value": before, "to_value": after, "invoice_id": invoice_id},
    )


def undo(
    session: Session, vendor_id: uuid.UUID | None, scope: str, field: str, printed: Any,
    learned: Any,
) -> None:  # fmt: skip
    """A learned value was changed back by a person: stop applying that lesson."""
    if vendor_id is None:
        return
    session.execute(
        text(REJECT),
        {"vendor_id": vendor_id, "scope": scope, "field_name": field,
         "from_value": key(field, printed), "to_value": key(field, learned)},
    )  # fmt: skip


def for_vendor(session: Session, vendor_id: uuid.UUID) -> dict[str, Any]:
    lessons = [
        dict(r._mapping) if hasattr(r, "_mapping") else dict(vars(r))
        for r in session.execute(text(FOR_VENDOR), {"vendor_id": vendor_id})
    ]
    stats = session.execute(text(STATS), {"vendor_id": vendor_id}).one()
    invoices = int(stats.invoices or 0)
    clean = int(stats.clean or 0)
    for lesson in lessons:
        lesson["status"] = (
            "off" if not lesson["is_active"]
            else "applied by itself" if lesson["times_seen"] >= THRESHOLD
            else "suggested"
        )  # fmt: skip
    return {
        "threshold": THRESHOLD,
        "lessons": lessons,
        "stats": {
            "invoices": invoices,
            "clean": clean,
            "clean_pct": round(100 * clean / invoices) if invoices else None,
            "corrections": int(stats.corrections or 0),
        },
    }


def delete(session: Session, vendor_id: uuid.UUID, lesson_id: uuid.UUID) -> bool:
    return (
        session.execute(
            text(DELETE + " RETURNING id"), {"lesson_id": lesson_id, "vendor_id": vendor_id}
        ).first()
        is not None
    )
