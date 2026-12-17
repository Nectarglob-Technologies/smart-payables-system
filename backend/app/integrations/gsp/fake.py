"""Fake GST portal: answers for the GSTINs in our fake BC data (docs\\test_scenarios.md).

GSTIN lookups: all active, except Deccan Traders (cancelled on 31-10-2026: scenario I). Any
other GSTIN is "not found".

GSTR-2B (A8): what the vendors "reported" for the sample invoices, with deliberate gaps
(see FILED, CHANGED and EXTRA below). Real GSP providers follow the same interface.
"""

from datetime import date
from decimal import Decimal

from app.integrations.bc.fake import COMPANY_GSTINS, VENDORS
from app.integrations.gsp.base import GstinInfo, Gstr2bEntry, Gstr2bReturn

CANCELLED = {"27AAHFD2468L1Z3": date(2026, 10, 31)}  # Deccan Traders
E_INVOICE = frozenset[str]()  # none of our fake vendors must issue e-invoices


class FakeGstPortal:
    provider = "fake"

    def __init__(self) -> None:
        self._known: dict[str, str] = {gstin: name for _, name, _, _, gstin, _ in VENDORS if gstin}
        for gstin, _state, _desc in COMPANY_GSTINS:
            self._known[gstin] = "Smart Payables Test Co"

    def gstr2b(self, gstin: str, period: str) -> Gstr2bReturn:
        """Our GSTR-2B for one GSTIN and month (YYYYMM)."""
        return _gstr2b(gstin, period)

    def lookup(self, gstin: str) -> GstinInfo:
        name = self._known.get(gstin)
        if name is None:
            return GstinInfo(gstin, "not_found", raw={"fake": True, "message": "GSTIN not found"})
        cancelled = CANCELLED.get(gstin)
        return GstinInfo(
            gstin=gstin,
            status="cancelled" if cancelled else "active",
            legal_name=name.upper(),
            trade_name=name,
            taxpayer_type="Regular",
            state_code=gstin[:2],
            registration_date=date(2018, 4, 1),
            cancellation_date=cancelled,
            e_invoice_enabled=gstin in E_INVOICE,
            raw={"fake": True},
        )


# ------------------------------------------------------------------ GSTR-2B (A8)

# Which sample invoices the vendors reported, and in which month's GSTR-2B (YYYYMM).
# Not reported: I (Deccan's GSTIN is cancelled), X-BANK (not Apex's invoice), X-DUP (a copy
# of A), X-NEARDUP, X-QUOTE (not an invoice).
FILED = {
    "A": "202611",
    "BC": "202611",
    "E": "202611",
    "F": "202611",
    "G": "202611",
    "H": "202611",
    "X-BIG": "202611",
    "X-LOW": "202611",
    "X-RATE": "202611",
    "D": "202612",  # Bright IT reports late: missing in November, there in December
    "RCM": "202611",  # B4 (the import IMP has no GSTR-2B entry: its credit is the Bill of Entry)
    "HW": "202611",
}
# E: Apex reported a lower taxable value than its invoice (amount mismatch).
CHANGED = {"E": (Decimal("14000.00"), Decimal("0.00"), Decimal("0.00"), Decimal("2520.00"))}
# Reported, but never received by us (missing in our books); and Pune Fasteners' credit note
# for our debit note on invoice F.
EXTRA = [
    (
        "202611",
        Gstr2bEntry(
            "B2B",
            "27AADCP4321Q1Z3",
            "PUNE FASTENERS PVT LTD",
            "invoice",
            "PF/26-27/1199",
            date(2026, 11, 25),
            Decimal("4800.00"),
            Decimal(0),
            Decimal("432.00"),
            Decimal("432.00"),
            place_of_supply="27",
        ),
        "27AABCS1234K1ZG",
    ),
    (
        "202612",
        Gstr2bEntry(
            "CDNR",
            "27AADCP4321Q1Z3",
            "PUNE FASTENERS PVT LTD",
            "credit_note",
            "PF/CN/26-27/014",
            date(2026, 12, 2),
            Decimal("500.00"),
            Decimal(0),
            Decimal("45.00"),
            Decimal("45.00"),
            place_of_supply="27",
        ),
        "27AABCS1234K1ZG",
    ),
]


def _gstr2b(gstin: str, period: str) -> Gstr2bReturn:
    from app.samples.invoices import SAMPLES, totals, vendor_of  # (samples import the fake BC)

    year, month = int(period[:4]), int(period[4:])
    next_month = (year + month // 12, month % 12 + 1)
    entries = []
    for code, filed_in in FILED.items():
        sample = SAMPLES[code]
        if filed_in != period or sample.buyer_gstin != gstin:
            continue
        name, _state, vendor_gstin = vendor_of(sample)
        t = totals(sample)
        taxable, cgst, sgst, igst = CHANGED.get(code, (t.taxable, t.cgst, t.sgst, t.igst))
        entries.append(
            Gstr2bEntry(
                "B2B",
                vendor_gstin,
                name.upper(),
                "invoice",
                sample.invoice_no,
                sample.invoice_date,
                taxable,
                igst,
                cgst,
                sgst,
                place_of_supply=gstin[:2],
                supplier_filing_date=date(next_month[0], next_month[1], 11),
            )
        )
    entries += [entry for filed_in, entry, buyer in EXTRA if filed_in == period and buyer == gstin]
    return Gstr2bReturn(gstin, period, date(next_month[0], next_month[1], 14), entries)
