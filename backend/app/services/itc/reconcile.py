"""GSTR-2B against our books: pure logic, no database (tested in tests/test_itc_reconcile.py).

Our invoice and the vendor's GSTR-1 entry (as it shows in our GSTR-2B) are paired by
vendor GSTIN + invoice number (OCR mix-ups folded) + financial year. Then:

- matched          same amounts (Rs 1 tolerance) and date
- date_mismatch    same amounts, different date (ITC still fine; vendor should amend)
- amount_mismatch  taxable value or tax differs by more than Rs 1
- gstin_mismatch   same number, but reported under another GSTIN of the same PAN
- missing_in_2b    our invoice isn't in the 2B (the vendor hasn't filed it): ITC at risk
- missing_in_books in the 2B but not in our books (never received, or still being processed)
- itc_unavailable  in the 2B, but the portal says ITC isn't available (e.g. place of supply)
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.services.validation.checks import _fold

TOLERANCE = Decimal("1.00")

# Statuses that put ITC at risk on one of our invoices (an itc_risk exception is opened).
AT_RISK = ("amount_mismatch", "gstin_mismatch", "missing_in_2b", "itc_unavailable")

# What we suggest doing in the IMS (Invoice Management System) on the portal for each entry.
IMS_SUGGESTION = {
    "matched": "accept",
    "date_mismatch": "accept",
    "amount_mismatch": "pending",  # ask the vendor to amend first; reject if they won't
    "gstin_mismatch": "pending",
    "missing_in_books": "pending",  # reject if we never received it
    "itc_unavailable": "pending",
}

# What the tax team can decide on each status.
DECISIONS: dict[str, tuple[str, ...]] = {
    "matched": (),
    "date_mismatch": ("accept_2b", "follow_up"),
    "amount_mismatch": ("follow_up", "accept_2b", "hold_payment", "reject_in_ims", "not_eligible"),
    "gstin_mismatch": ("follow_up", "linked", "hold_payment", "not_eligible"),
    "missing_in_2b": ("follow_up", "hold_payment", "not_eligible"),
    "missing_in_books": ("linked", "reject_in_ims", "follow_up"),
    "itc_unavailable": ("follow_up", "hold_payment", "not_eligible"),
}


@dataclass(frozen=True)
class BookInvoice:
    id: Any
    vendor_gstin: str
    invoice_no: str
    invoice_date: date
    taxable: Decimal
    tax: Decimal  # IGST + CGST + SGST + cess


@dataclass(frozen=True)
class PortalEntry:
    id: Any
    supplier_gstin: str
    document_no: str
    document_date: date
    taxable: Decimal
    tax: Decimal
    itc_available: bool = True
    itc_unavailable_reason: str | None = None


@dataclass
class Result:
    status: str
    invoice: BookInvoice | None = None
    entry: PortalEntry | None = None
    tax_difference: Decimal = Decimal(0)  # ours minus 2B
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ims_suggestion(self) -> str | None:
        return IMS_SUGGESTION.get(self.status)


def fiscal_year(day: date) -> int:
    """Indian financial year by its starting year: 2026-27 -> 2026."""
    return day.year if day.month >= 4 else day.year - 1


def key(gstin: str, number: str, day: date) -> tuple[str, str, int]:
    return (gstin.upper(), _fold(number), fiscal_year(day))


def reconcile(books: Iterable[BookInvoice], entries: Iterable[PortalEntry]) -> list[Result]:
    books = list(books)
    entries = list(entries)
    by_key = {key(e.supplier_gstin, e.document_no, e.document_date): e for e in entries}
    used: set[Any] = set()
    results: list[Result] = []
    unpaired: list[BookInvoice] = []

    for inv in books:
        entry = by_key.get(key(inv.vendor_gstin, inv.invoice_no, inv.invoice_date))
        if entry is None or entry.id in used:
            unpaired.append(inv)
            continue
        used.add(entry.id)
        results.append(compare(inv, entry))

    # Same PAN, same number and year, but another GSTIN (the vendor's other state).
    for inv in unpaired:
        entry = next(
            (
                e
                for e in entries
                if e.id not in used
                and e.supplier_gstin[2:12] == inv.vendor_gstin[2:12]
                and _fold(e.document_no) == _fold(inv.invoice_no)
                and fiscal_year(e.document_date) == fiscal_year(inv.invoice_date)
            ),
            None,
        )
        if entry is None:
            results.append(
                Result(
                    "missing_in_2b",
                    invoice=inv,
                    tax_difference=inv.tax,
                    details={"our": _values(inv.taxable, inv.tax)},
                )
            )
            continue
        used.add(entry.id)
        result = compare(inv, entry)
        result.details["status_on_amounts"] = result.status
        result.details["gstin_in_2b"] = entry.supplier_gstin
        result.status = "gstin_mismatch"
        results.append(result)

    for entry in entries:
        if entry.id not in used:
            results.append(
                Result(
                    "missing_in_books",
                    entry=entry,
                    tax_difference=-entry.tax,
                    details={"in_2b": _values(entry.taxable, entry.tax)},
                )
            )
    return results


def compare(inv: BookInvoice, entry: PortalEntry) -> Result:
    diff_tax = inv.tax - entry.tax
    diff_taxable = inv.taxable - entry.taxable
    details: dict[str, Any] = {
        "our": _values(inv.taxable, inv.tax),
        "in_2b": _values(entry.taxable, entry.tax),
    }
    if not entry.itc_available:
        status = "itc_unavailable"
        details["reason"] = entry.itc_unavailable_reason
    elif abs(diff_tax) > TOLERANCE or abs(diff_taxable) > TOLERANCE:
        status = "amount_mismatch"
        details["taxable_difference"] = str(diff_taxable)
    elif inv.invoice_date != entry.document_date:
        status = "date_mismatch"
        details["date_in_2b"] = entry.document_date.isoformat()
    else:
        status = "matched"
    return Result(status, invoice=inv, entry=entry, tax_difference=diff_tax, details=details)


def itc_status(status: str, decision: str | None) -> str:
    """invoice.itc_status from the reconciliation result (and the tax team's decision)."""
    if decision == "not_eligible":
        return "not_eligible"
    if decision == "accept_2b":
        return "matched"
    return {
        "matched": "matched",
        "date_mismatch": "matched",
        "amount_mismatch": "mismatch",
        "gstin_mismatch": "mismatch",
        "missing_in_2b": "missing_in_2b",
        "itc_unavailable": "not_eligible",
    }.get(status, "not_checked")


def _values(taxable: Decimal, tax: Decimal) -> dict[str, str]:
    return {"taxable": str(taxable), "tax": str(tax)}
