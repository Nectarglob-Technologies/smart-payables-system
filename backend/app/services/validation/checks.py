"""The validation checks, as pure functions: facts in, results out (no database here).

Each result says pass / warn / fail / skipped. A "fail" names the exception type it raises
(exception_routing decides who gets it). Warnings are shown but don't stop the invoice.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any, Literal

from app.integrations.gsp.base import GstinInfo
from app.services.bc_sync.mapping import gstin_problem

Outcome = Literal["pass", "warn", "fail", "skipped"]
TOLERANCE = Decimal("1.00")  # rupees of rounding that are fine
NAME_MATCH = 0.6  # portal name vs BC vendor name


@dataclass(frozen=True)
class Result:
    check_code: str
    outcome: Outcome
    message: str
    severity: str = "info"  # info, low, medium, high, critical
    exception_type: str | None = None  # set on "fail": the exception it raises
    details: dict[str, Any] | None = None
    line_id: uuid.UUID | None = None


def passed(code: str, message: str, *, line_id: Any = None, **details: Any) -> Result:
    return Result(code, "pass", message, details=details or None, line_id=line_id)


def warned(code: str, message: str, **details: Any) -> Result:
    return Result(code, "warn", message, "low", details=details or None)


def failed(
    code: str,
    message: str,
    exception_type: str,
    severity: str = "high",
    *,
    line_id: Any = None,
    **details: Any,
) -> Result:
    return Result(code, "fail", message, severity, exception_type, details or None, line_id)


def skipped(code: str, message: str) -> Result:
    return Result(code, "skipped", message)


@dataclass(frozen=True)
class VendorFacts:
    id: uuid.UUID
    erp_no: str
    name: str
    pan: str | None
    gstins: frozenset[str]
    is_blocked: bool = False
    e_invoice_applicable: bool = False  # B1: set on the vendor card in BC
    gst_type: str = "registered"  # B4: registered, composite, unregistered, import, exempted, sez


@dataclass(frozen=True)
class RcmService:
    """B4: a service under reverse charge (rule table reverse_charge_services)."""

    service: str
    rate: Decimal  # GST % we pay
    forward_allowed: bool = False  # the vendor may charge GST instead (GTA at 12%)


RateRange = tuple[date, date | None, Decimal]  # from, to (None = still in force), GST %


@dataclass(frozen=True)
class GstFacts:
    invoice: Any  # pay.invoice row
    lines: Sequence[Any]  # pay.invoice_line rows
    vendor: VendorFacts | None
    gstin_info: GstinInfo | None  # GST portal answer for the invoice's vendor GSTIN
    rates: dict[str, list[RateRange]] = field(default_factory=dict)  # HSN/SAC -> rates
    pan_codes: tuple[str, ...] = ()  # B3: vendor unknown, but these BC codes share its PAN
    rcm: dict[str, RcmService] = field(default_factory=dict)  # B4: SAC (6 digits) -> service
    boe: Any = None  # B4: the Bill of Entry linked to an import invoice


# ------------------------------------------------------------------ GST


def vendor_type(f: GstFacts) -> str:
    return f.vendor.gst_type if f.vendor is not None else "registered"


def gst_checks(f: GstFacts) -> list[Result]:
    """B4: the checks depend on the vendor's GST type (from BC)."""
    kind = vendor_type(f)
    if kind == "import":
        return [*_vendor_checks(f), *_import_checks(f), _totals_check(f)]
    if kind == "unregistered":
        out = [*_vendor_checks(f), _no_gst_check(f, kind)]
        return [*out, *_rcm_checks(f), _totals_check(f)]
    if kind in ("composite", "exempted"):
        out = [*_vendor_checks(f), *_gstin_checks(f), _buyer_check(f), _no_gst_check(f, kind)]
        return [*out, _totals_check(f), _irn_check(f)]
    out = [*_vendor_checks(f), *_gstin_checks(f), _buyer_check(f), _tax_type_check(f)]
    out += _rate_checks(f)
    out += _rcm_checks(f)
    out.append(_totals_check(f))
    out.append(_irn_check(f))
    return out


# ------------------------------------------------------------------ vendor types (B4)


def _taxes(obj: Any) -> Decimal:
    return sum(
        (Decimal(getattr(obj, k, 0) or 0) for k in ("cgst_amount", "sgst_amount", "igst_amount")),
        Decimal(0),
    )


NO_GST_WORDS = {
    "composite": "A composition dealer",
    "exempted": "An exempted supplier",
    "unregistered": "An unregistered vendor",
}


def _no_gst_check(f: GstFacts, kind: str) -> Result:
    charged = _taxes(f.invoice)
    who = NO_GST_WORDS[kind]
    if charged:
        return failed(
            "gst_vendor_type",
            f"{who} can't charge GST (Rs {charged} on the invoice): it can't be claimed; "
            "ask for a bill of supply without GST",
            "gst",
            "high",
            vendor_type=kind,
        )
    note = (
        "; the invoice shows a GSTIN: update the vendor in BC"
        if kind == "unregistered" and f.invoice.vendor_gstin
        else ""
    )
    if note:
        return warned("gst_vendor_type", f"{who}: no GST charged{note}", vendor_type=kind)
    return passed("gst_vendor_type", f"{who}: no GST charged, none claimed", vendor_type=kind)


def _is_service(hsn: str | None) -> bool:
    return bool(hsn) and str(hsn).startswith("99")


def _import_checks(f: GstFacts) -> list[Result]:
    inv = f.invoice
    out: list[Result] = []
    charged = _taxes(inv)
    if charged:
        out.append(
            failed(
                "gst_import",
                f"A foreign supplier doesn't charge Indian GST (Rs {charged} on the invoice): "
                "for goods the IGST is paid at customs",
                "gst",
                "high",
            )
        )
    else:
        out.append(passed("gst_import", "Import: no GSTIN and no GST on the invoice"))
    currency = getattr(inv, "currency", "INR") or "INR"
    if currency != "INR" and Decimal(getattr(inv, "exchange_rate", 1) or 1) == 1:
        out.append(warned("exchange_rate", f"Billed in {currency}: the exchange rate is still 1"))
    goods = [line for line in f.lines if not _is_service(line.hsn_sac_code)]
    if goods:
        boe = f.boe
        if boe is None:
            out.append(
                failed(
                    "bill_of_entry",
                    "Imported goods: link the Bill of Entry (number, date, IGST paid at customs) "
                    "so the GST credit can be claimed",
                    "gst",
                    "medium",
                )
            )
        else:
            out.append(
                passed(
                    "bill_of_entry",
                    f"Bill of Entry {boe.boe_no} of {boe.boe_date:%d-%m-%Y}: IGST paid "
                    f"Rs {boe.igst_paid} (the GST credit), customs duty "
                    f"Rs {Decimal(boe.basic_customs_duty) + Decimal(boe.social_welfare_surcharge)}",
                )
            )
    return [*out, *_rcm_checks(f)]


def rcm_lines(f: GstFacts) -> list[tuple[Any, RcmService]]:
    """Lines under reverse charge: the services in the rule table, and every imported service
    (import of services: we pay IGST)."""
    out = []
    for line in f.lines:
        code = str(line.hsn_sac_code or "")
        found = f.rcm.get(code[:6])
        if found is None and vendor_type(f) == "import" and _is_service(code):
            on = f.invoice.invoice_date
            rate = rate_for(code, on, f.rates) if on else None
            found = RcmService("Imported service", rate[1] if rate else Decimal(18))
        if found is not None:
            out.append((line, found))
    return out


def rcm_tax(f: GstFacts) -> Decimal:
    """GST we pay ourselves under reverse charge (lines where the vendor charged none)."""
    total = Decimal(0)
    for line, svc in rcm_lines(f):
        if not _taxes(line):
            total += (Decimal(line.taxable_amount or 0) * svc.rate / 100).quantize(Decimal("0.01"))
    return total


def _rcm_checks(f: GstFacts) -> list[Result]:
    out = []
    for line, svc in rcm_lines(f):
        label = f"Line {line.line_no}: {svc.service}"
        charged = _taxes(line)
        if charged and svc.forward_allowed and vendor_type(f) == "registered":
            out.append(
                passed(
                    "reverse_charge",
                    f"{label}: the vendor charged GST (forward charge)",
                    line_id=line.id,
                )  # fmt: skip
            )
        elif charged:
            out.append(
                failed(
                    "reverse_charge",
                    f"{label} is under reverse charge: the vendor shouldn't charge GST "
                    f"(Rs {charged}); we pay it ourselves",
                    "gst",
                    "medium",
                    line_id=line.id,
                )
            )
        else:
            tax = (Decimal(line.taxable_amount or 0) * svc.rate / 100).quantize(Decimal("0.01"))
            out.append(
                passed(
                    "reverse_charge",
                    f"{label}: reverse charge, we pay GST {_pct(svc.rate)} = Rs {tax}",
                    line_id=line.id,
                    rcm_tax=str(tax),
                )
            )
    return out


def _vendor_checks(f: GstFacts) -> list[Result]:
    if f.vendor is None:
        if len(f.pan_codes) > 1:  # B3: a person chooses which of the codes
            return [
                failed(
                    "vendor_known",
                    f"The vendor's PAN is on {len(f.pan_codes)} vendor codes in BC "
                    f"({', '.join(f.pan_codes)}): choose the right one",
                    "vendor_unknown",
                    "medium",
                    codes=list(f.pan_codes),
                )
            ]
        return [
            failed(
                "vendor_known", "Vendor is not one of our BC vendors", "vendor_unknown", "medium"
            )
        ]
    out = [passed("vendor_known", f"Vendor {f.vendor.erp_no} {f.vendor.name}")]
    if f.vendor.is_blocked:
        out.append(failed("vendor_blocked", f"Vendor {f.vendor.erp_no} is blocked in BC", "other"))
    return out


def _gstin_checks(f: GstFacts) -> list[Result]:
    gstin = f.invoice.vendor_gstin
    if not gstin:
        return [
            failed("gstin_present", "No vendor GSTIN on the invoice: GST can't be claimed", "gst")
        ]
    if problem := gstin_problem(gstin):
        return [failed("gstin_format", f"Vendor GSTIN {gstin} is not valid: {problem}", "gst")]
    out = [passed("gstin_format", f"GSTIN {gstin} is well formed")]

    info = f.gstin_info
    if info is None:
        out.append(skipped("gstin_status", "GST portal not checked"))
    elif info.status == "active":
        out.append(passed("gstin_status", "GSTIN is active on the GST portal", status=info.status))
    else:
        when = f" on {info.cancellation_date:%d-%m-%Y}" if info.cancellation_date else ""
        out.append(
            failed(
                "gstin_status",
                f"GSTIN is {info.status.replace('_', ' ')} on the GST portal{when}: "
                "input tax credit is at risk",
                "gst",
                status=info.status,
                cancellation_date=str(info.cancellation_date or ""),
            )
        )

    if f.vendor is not None:
        if f.vendor.gstins and gstin not in f.vendor.gstins:
            out.append(
                failed(
                    "gstin_vendor",
                    f"GSTIN {gstin} is not a GSTIN of vendor {f.vendor.erp_no} in BC",
                    "gst",
                    expected=sorted(f.vendor.gstins),
                    actual=gstin,
                )
            )
        elif f.vendor.pan and gstin[2:12] != f.vendor.pan:
            out.append(
                failed(
                    "gstin_vendor",
                    f"PAN in the GSTIN ({gstin[2:12]}) is not the vendor's PAN ({f.vendor.pan})",
                    "gst",
                    expected=f.vendor.pan,
                    actual=gstin[2:12],
                )
            )
        else:
            out.append(passed("gstin_vendor", f"GSTIN belongs to vendor {f.vendor.erp_no}"))
        if info is not None and info.status != "not_found":
            portal_name = info.legal_name or info.trade_name or ""
            score = max(
                name_similarity(portal_name, f.vendor.name),
                name_similarity(info.trade_name or "", f.vendor.name),
            )
            if score >= NAME_MATCH:
                out.append(
                    passed(
                        "gstin_name",
                        "Name on the GST portal matches the vendor",
                        score=round(score, 2),
                    )
                )
            else:
                out.append(
                    warned(
                        "gstin_name",
                        f"Name on the GST portal ({portal_name}) differs from the vendor name "
                        f"({f.vendor.name})",
                        score=round(score, 2),
                    )
                )
    return out


def _buyer_check(f: GstFacts) -> Result:
    if f.invoice.buyer_gst_registration_id is None:
        return failed(
            "buyer_gstin",
            f"Buyer GSTIN {f.invoice.buyer_gstin or '(missing)'} is not one of our "
            "GST registrations",
            "gst",
        )
    return passed("buyer_gstin", f"Billed to our GSTIN {f.invoice.buyer_gstin}")


def _tax_type_check(f: GstFacts) -> Result:
    inv = f.invoice
    vendor_state = (
        inv.vendor_gstin[:2] if inv.vendor_gstin and not gstin_problem(inv.vendor_gstin) else None
    )
    place = inv.place_of_supply_state or (inv.buyer_gstin[:2] if inv.buyer_gstin else None)
    if not vendor_state or not place:
        return skipped("tax_type", "Vendor state or place of supply unknown")
    cgst, sgst, igst = inv.cgst_amount or 0, inv.sgst_amount or 0, inv.igst_amount or 0
    if vendor_type(f) == "sez":  # B4: supplies from an SEZ are inter-state: IGST only
        if cgst or sgst:
            return failed("tax_type", "Supply from an SEZ unit: needs IGST, not CGST + SGST", "gst")
        return passed("tax_type", "Supply from an SEZ unit with IGST")
    if not _taxes(inv) and f.rcm and rcm_lines(f):
        return passed("tax_type", "No GST charged: reverse charge")
    if vendor_state == place:
        if igst or cgst != sgst:
            return failed(
                "tax_type",
                f"Same-state supply ({vendor_state}): needs equal CGST + SGST, not IGST",
                "gst",
                cgst=str(cgst),
                sgst=str(sgst),
                igst=str(igst),
            )
        return passed("tax_type", "Same-state supply with CGST + SGST")
    if cgst or sgst:
        return failed(
            "tax_type",
            f"Inter-state supply ({vendor_state} to {place}): needs IGST, not CGST + SGST",
            "gst",
            cgst=str(cgst),
            sgst=str(sgst),
            igst=str(igst),
        )
    return passed("tax_type", "Inter-state supply with IGST")


def rate_for(hsn: str, on: date, rates: dict[str, list[RateRange]]) -> tuple[str, Decimal] | None:
    """The GST rate in force on a date, by the longest matching HSN/SAC code
    (an 8-digit code on the invoice uses the 6- or 4-digit entry)."""
    for length in range(len(hsn), 3, -1):
        for start, end, rate in rates.get(hsn[:length], []):
            if start <= on and (end is None or on <= end):
                return hsn[:length], rate
    return None


def _rate_checks(f: GstFacts) -> list[Result]:
    out: list[Result] = []
    on = f.invoice.invoice_date
    for line in f.lines:
        label = f"Line {line.line_no}"
        if str(line.hsn_sac_code or "")[:6] in f.rcm and not _taxes(line):
            continue  # B4: reverse charge, checked by _rcm_checks
        if not line.hsn_sac_code:
            out.append(
                Result("line_rate", "warn", f"{label}: no HSN/SAC code", "low", line_id=line.id)
            )
            continue
        found = rate_for(line.hsn_sac_code, on, f.rates) if on else None
        if found is None:
            out.append(
                Result(
                    "line_rate",
                    "skipped",
                    f"{label}: HSN/SAC {line.hsn_sac_code} not in the rate table",
                    line_id=line.id,
                )
            )
            continue
        code, rate = found
        if line.gst_rate is None or Decimal(line.gst_rate) != rate:
            out.append(
                Result(
                    "line_rate",
                    "fail",
                    f"{label}: GST {_pct(line.gst_rate)} charged, but HSN/SAC {code} "
                    f"is {_pct(rate)} on {on:%d-%m-%Y}",
                    "high",
                    "gst",
                    {"expected": str(rate), "actual": str(line.gst_rate), "hsn": code},
                    line.id,
                )
            )
            continue
        expected_tax = (line.taxable_amount * rate / 100).quantize(Decimal("0.01"))
        charged = (line.cgst_amount or 0) + (line.sgst_amount or 0) + (line.igst_amount or 0)
        if abs(charged - expected_tax) > TOLERANCE:
            out.append(
                Result(
                    "line_rate",
                    "warn",
                    f"{label}: tax {charged} should be {expected_tax} at {_pct(rate)}",
                    "low",
                    details={"expected": str(expected_tax), "actual": str(charged)},
                    line_id=line.id,
                )
            )
        else:
            out.append(
                Result(
                    "line_rate",
                    "pass",
                    f"{label}: GST {_pct(rate)} is right for {code}",
                    line_id=line.id,
                )
            )
    return out


def _totals_check(f: GstFacts) -> Result:
    inv = f.invoice
    taxable = inv.taxable_amount or 0
    expected = (
        taxable
        + (inv.cgst_amount or 0)
        + (inv.sgst_amount or 0)
        + (inv.igst_amount or 0)
        + (inv.cess_amount or 0)
        + (inv.round_off or 0)
    )
    if abs(expected - inv.grand_total) > TOLERANCE:
        return failed(
            "totals",
            f"Taxable value + taxes = {expected}, but grand total is {inv.grand_total}",
            "other",
            "medium",
            expected=str(expected),
            actual=str(inv.grand_total),
        )
    line_taxable = sum((line.taxable_amount or 0 for line in f.lines), Decimal(0))
    if f.lines and abs(line_taxable - taxable) > TOLERANCE:
        return failed(
            "totals",
            f"Lines add up to {line_taxable}, but taxable value is {taxable}",
            "other",
            "medium",
            expected=str(line_taxable),
            actual=str(taxable),
        )
    return passed("totals", "Lines, taxes and grand total add up")


def _irn_check(f: GstFacts) -> Result:
    """E-invoice: QR signature (read at extraction, B1) and the IRN where one is required.

    Required when BC marks the vendor "e-invoice applicable" (an exception if missing) or
    the GST portal says the vendor is e-invoice enabled (a warning: the portal's list is
    based on turnover and can lag).
    """
    qr = getattr(f.invoice, "irn_status", None)
    if qr == "invalid":
        return failed(
            "irn",
            "The e-invoice QR's signature doesn't match the IRP's key: the QR or the invoice "
            "may have been altered",
            "gst",
            "high",
        )
    in_bc = bool(f.vendor and f.vendor.e_invoice_applicable)
    on_portal = bool(f.gstin_info and f.gstin_info.e_invoice_enabled)
    if f.invoice.irn:
        if qr == "verified":
            return passed("irn", "E-invoice: IRN present, QR signature verified")
        return passed("irn", "E-invoice IRN present")
    if in_bc:
        return failed(
            "irn",
            "Vendor is marked 'e-invoice applicable' in BC, but the invoice has no IRN "
            "(no e-invoice QR found)",
            "gst",
            "medium",
        )
    if on_portal:
        return warned("irn", "Vendor must issue e-invoices, but there is no IRN on the invoice")
    return passed("irn", "E-invoice (IRN) not required for this vendor")


# ------------------------------------------------------------------ duplicates


# ------------------------------------------------------------------ PO, dates, place (B3)

MAX_AGE_DAYS = 180  # older invoices get a warning
ITC_WARN_DAYS = 30  # warn this long before the GST credit deadline
CLOSED_PO = ("closed", "cancelled")


@dataclass(frozen=True)
class PoFacts:
    po_no: str
    vendor_id: uuid.UUID
    vendor_no: str
    status: str
    order_date: date
    locations: frozenset[str] = frozenset()  # location codes on its lines
    states: frozenset[str] = frozenset()  # their GST states (27, 29 ...), where known


@dataclass(frozen=True)
class OrderFacts:
    invoice: Any  # pay.invoice row
    vendor: VendorFacts | None
    today: date
    referenced: tuple[str, ...] = ()  # PO numbers printed on the invoice
    pos: dict[str, PoFacts] = field(default_factory=dict)  # those found in BC
    open_pos: int = 0  # the vendor's open POs
    no_po_needed: bool = False  # set on the vendor in our app
    max_age_days: int = MAX_AGE_DAYS


def order_checks(f: OrderFacts) -> list[Result]:
    return [*_po_checks(f), *_date_checks(f), _itc_deadline_check(f), _place_check(f)]


def _po_checks(f: OrderFacts) -> list[Result]:
    if f.vendor is None:
        return [skipped("po", "Vendor unknown: PO not checked")]
    if f.no_po_needed:
        return [passed("po", f"{f.vendor.erp_no} may bill without a PO (set on the vendor)")]
    if not f.referenced:
        if f.open_pos == 0:
            return [
                failed(
                    "po",
                    f"No PO on the invoice, and {f.vendor.erp_no} has no open PO in BC",
                    "po_problem",
                    "medium",
                )
            ]
        return [
            passed(
                "po",
                f"No PO number printed: matched against the vendor's {f.open_pos} open PO(s)",
            )
        ]
    out = []
    for po_no in f.referenced:
        po = f.pos.get(po_no)
        if po is None:
            out.append(failed("po", f"{po_no} is not a PO in BC", "po_problem", "medium"))
        elif po.vendor_id != f.vendor.id:
            out.append(
                failed(
                    "po",
                    f"{po_no} is vendor {po.vendor_no}'s PO, not {f.vendor.erp_no}'s",
                    "po_problem",
                    "medium",
                )
            )
        elif po.status in CLOSED_PO:
            out.append(failed("po", f"{po_no} is {po.status} in BC", "po_problem", "medium"))
    if not out:
        out.append(passed("po", f"{', '.join(f.referenced)}: open, this vendor's"))
    return out


def _date_checks(f: OrderFacts) -> list[Result]:
    on = f.invoice.invoice_date
    if on is None:
        return [skipped("invoice_date", "No invoice date")]
    out = []
    if on > f.today:
        out.append(
            failed(
                "invoice_date",
                f"Invoice date {on:%d-%m-%Y} is in the future",
                "invoice_date",
                "medium",
            )
        )
    elif (f.today - on).days > f.max_age_days:
        out.append(
            warned(
                "invoice_age",
                f"Invoice is {(f.today - on).days} days old (over {f.max_age_days})",
            )
        )
    for po_no in f.referenced:
        po = f.pos.get(po_no)
        if po is not None and on < po.order_date:
            out.append(
                failed(
                    "po_date",
                    f"Invoice dated {on:%d-%m-%Y} is before {po_no}'s date "
                    f"{po.order_date:%d-%m-%Y}: the order was raised after the invoice",
                    "po_problem",
                    "medium",
                )
            )
    return out or [passed("invoice_date", f"Invoice date {on:%d-%m-%Y}")]


def itc_deadline(on: date) -> date:
    """Last day to claim the GST credit (section 16(4)): 30 November after the end of the
    invoice's financial year. 15-11-2026 (FY 2026-27) -> 30-11-2027."""
    year = on.year if on.month >= 4 else on.year - 1
    return date(year + 1, 11, 30)


def _itc_deadline_check(f: OrderFacts) -> Result:
    inv = f.invoice
    tax = sum((Decimal(getattr(inv, k, 0) or 0) for k in ("cgst_amount", "sgst_amount",
                                                          "igst_amount")), Decimal(0))  # fmt: skip
    if inv.invoice_date is None or tax == 0:
        return skipped("itc_deadline", "No GST on the invoice")
    last = itc_deadline(inv.invoice_date)
    if f.today > last:
        return failed(
            "itc_deadline",
            f"The GST credit on this invoice could only be claimed until {last:%d-%m-%Y}: "
            f"it can be paid, but the GST of Rs {tax} can't be claimed",
            "gst",
            "high",
            deadline=last,
        )
    if (last - f.today).days <= ITC_WARN_DAYS:
        return warned("itc_deadline", f"Claim the GST credit before {last:%d-%m-%Y}")
    return passed("itc_deadline", f"GST credit can be claimed until {last:%d-%m-%Y}")


def _place_check(f: OrderFacts) -> Result:
    """Goods delivered to a location in one state must be billed to our GSTIN of that state
    (and the place of supply printed must be that state), else the GST credit is at risk."""
    pos = [f.pos[n] for n in f.referenced if n in f.pos]
    states = frozenset().union(*(p.states for p in pos)) if pos else frozenset()
    if not states:
        return skipped("place_of_supply", "No PO location with a known GST state")
    where = ", ".join(sorted(frozenset().union(*(p.locations for p in pos))))
    named = "/".join(sorted(states))
    inv = f.invoice
    buyer = inv.buyer_gstin[:2] if inv.buyer_gstin and not gstin_problem(inv.buyer_gstin) else None
    problems = []
    if buyer and buyer not in states:
        problems.append(
            f"billed to our GSTIN {inv.buyer_gstin} (state {buyer}), but the PO delivers to "
            f"{where} (state {named})"
        )
    place = inv.place_of_supply_state
    if place and place not in states:
        problems.append(f"place of supply on the invoice is {place}, delivery is to state {named}")
    if problems:
        return failed(
            "place_of_supply",
            "Place of supply: " + "; ".join(problems) + ": GST credit at risk",
            "gst",
            "high",
        )
    return passed("place_of_supply", f"Billed to the GSTIN of the delivery state ({named})")


@dataclass(frozen=True)
class InvoiceKey:
    id: uuid.UUID
    invoice_no: str | None
    invoice_date: date | None
    grand_total: Decimal


DUPLICATE_THRESHOLD = 0.6
RECURRING_DAYS = 25  # same amount, similar number, a month apart: rent, AMC... not a duplicate


def fiscal_year(on: date | None) -> int | None:
    """Indian financial year by its starting year: 15-03-2027 -> 2026, 01-04-2027 -> 2027."""
    if on is None:
        return None
    return on.year if on.month >= 4 else on.year - 1


def duplicate_score(this: InvoiceKey, other: InvoiceKey) -> tuple[float, dict[str, Any]]:
    """How likely `this` repeats `other` (same vendor, or same PAN): 0.0 to 1.0, with reasons.

    The number is compared without punctuation ("INV-778" = "INV/778" = "inv 778"). The same
    number is only a duplicate within one financial year: many vendors restart at 1 in April
    (A9). Similar numbers with the same amount a month or more apart are recurring bills.
    """
    a, b = _fold(this.invoice_no), _fold(other.invoice_no)
    number = SequenceMatcher(None, a, b).ratio() if a and b else 0.0
    same_amount = this.grand_total == other.grand_total
    days = (
        abs((this.invoice_date - other.invoice_date).days)
        if this.invoice_date and other.invoice_date
        else None
    )
    fy_this, fy_other = fiscal_year(this.invoice_date), fiscal_year(other.invoice_date)
    same_year = fy_this is None or fy_other is None or fy_this == fy_other
    reasons = {
        "number_similarity": round(number, 2),
        "same_amount": same_amount,
        "days_apart": days,
        "same_financial_year": same_year,
    }
    if a and a == b and same_year:
        score = 1.0
    elif a and a == b:  # same number, another financial year: a restart, unless all agrees
        score = 0.7 if same_amount and days is not None and days <= 7 else 0.0
    elif number >= 0.85 and same_amount and (days is None or days <= RECURRING_DAYS):
        score = 0.95
    elif same_amount and days is not None and days <= 7:
        score = 0.9 if number >= 0.7 else 0.8
    else:  # (similar numbers alone are normal: vendors number invoices in sequence)
        score = 0.0
    return score, reasons


def _fold(number: str | None) -> str:
    """Invoice number for comparing: letters/digits only, and the usual OCR mix-ups folded
    (l/I -> 1, O -> 0), so "PF/26-27/1l87" equals "PF-26-27-1187"."""
    text = re.sub(r"[^A-Za-z0-9]", "", number or "").upper()
    return text.translate(str.maketrans("LIO", "110"))


# ------------------------------------------------------------------ helpers

_SUFFIXES = re.compile(r"\b(private|pvt|limited|ltd|llp|co|company|the|m/s|ms)\b\.?")


def name_similarity(a: str, b: str) -> float:
    """'APEX STEEL SUPPLIES PVT LTD' vs 'Apex Steel Supplies' -> 1.0."""

    def norm(name: str) -> str:
        return " ".join(_SUFFIXES.sub(" ", re.sub(r"[^a-z0-9/ ]", " ", name.lower())).split())

    left, right = norm(a), norm(b)
    return SequenceMatcher(None, left, right).ratio() if left and right else 0.0


def _pct(value: Any) -> str:
    if value is None:
        return "(none)"
    return f"{Decimal(value).normalize():f}%"
