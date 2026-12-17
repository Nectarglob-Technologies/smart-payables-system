"""The sample invoices: one per test scenario, plus a few special cases.

Each sample is rendered as a real PDF (scripts\\make_samples.ps1 writes them to
samples\\invoices\\) and the fake AI returns exactly what is printed on it. A small marker in
the footer ("SP-SAMPLE:<code>") tells the fake which sample it is reading.

Vendors, GSTINs, bank accounts and POs come from the fake BC (app/integrations/bc/fake.py),
so uploads match the synced data. Everything is fictional.
"""

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.integrations.bc.fake import BANK_ACCOUNTS, VENDORS
from app.samples.pdf import A4_WIDTH, Page, build_pdf

MARKER_RE = re.compile(rb"SP-SAMPLE:([A-Z0-9-]+)(?:~([0-9]+))?")
CENT = Decimal("0.01")

STATE_NAMES = {"24": "Gujarat", "27": "Maharashtra", "29": "Karnataka"}
CITY = {"24": "Ahmedabad, Gujarat", "27": "Pune, Maharashtra", "29": "Bengaluru, Karnataka"}
BUYER_NAME = "Smart Payables Test Co"
BUYER_GSTIN_PUNE = "27AABCS1234K1ZG"
BUYER_GSTIN_BLR = "29AABCS1234K1ZC"

# How each vendor prints dates (Indian invoices vary a lot: good test for our date parsing).
DATE_STYLE = {
    "SP-V001": "%d-%m-%Y",  # 12-11-2026
    "SP-V002": "%d/%m/%Y",  # 12/11/2026
    "SP-V003": "%d %b %Y",  # 12 Nov 2026
    "SP-V004": "%d.%m.%Y",  # 12.11.2026
    "SP-V005": "%d-%b-%y",  # 12-Nov-26
    "SP-V006": "%d %B %Y",  # 18 November 2026 (B4: foreign supplier)
    "SP-V007": "%d/%m/%Y",
}
# B4: vendors that aren't on an Indian industrial estate
VENDOR_ADDRESS = {"SP-V006": "Hafenstrasse 14, 20457 Hamburg, Germany"}
FOREIGN_BANK = {"SP-V006": "IBAN DE89 3704 0044 0532 0130 00 · SWIFT COBADEFFXXX"}


@dataclass(frozen=True)
class SampleLine:
    description: str
    item_code: str
    hsn: str
    qty: str
    uom: str
    rate: str
    gst_rate: str = "18"


@dataclass(frozen=True)
class Sample:
    code: str
    filename: str
    vendor_no: str
    invoice_no: str
    invoice_date: date
    po_reference: str
    lines: tuple[SampleLine, ...]
    buyer_gstin: str = BUYER_GSTIN_PUNE
    title: str = "TAX INVOICE"
    due_days: int = 30
    bank_account: str | None = None  # None = the vendor's account from BC
    ifsc: str | None = None
    note: str = ""
    purpose: str = ""  # what it tests (shown in docs and the generator output)
    # How the fake AI "reads" it: confidence overrides, fields it misses, fields it misreads
    confidence: dict[str, float] = field(default_factory=dict)
    missing: frozenset[str] = frozenset()
    misread: dict[str, str] = field(default_factory=dict)
    # B4: currency printed (foreign suppliers), "Reverse charge: Yes", handwritten bill
    currency: str = "INR"
    reverse_charge: bool = False
    handwritten: bool = False

    @property
    def is_invoice(self) -> bool:
        return self.title != "QUOTATION"

    @property
    def is_import(self) -> bool:
        return self.currency != "INR"


def _l(
    desc: str, code: str, hsn: str, qty: str, uom: str, rate: str, gst: str = "18"
) -> SampleLine:
    return SampleLine(desc, code, hsn, qty, uom, rate, gst)


ROD = ("MS steel rod 12mm", "SP-ROD12", "7214")
PLATE = ("Steel plate 5mm", "SP-PLATE5", "7208")
BOLT = ("Hex bolt M10", "SP-BOLT10", "7318")
NUT = ("Hex nut M10", "SP-NUT10", "7318")
CARTON = ("Corrugated carton 5-ply", "SP-CARTON", "481910")  # GST 5% since 22-09-2025
D = date

SAMPLES: dict[str, Sample] = {
    s.code: s
    for s in (
        Sample("A", "A_Apex_INV-2026-778.pdf", "SP-V001", "INV/2026/778", D(2026, 11, 12), "PO-1001",
               (_l(*ROD, "1,000", "KG", "60.00"), _l(*PLATE, "40", "PCS", "1,200.00")),
               purpose="Worked example: Rs 1,27,440 for what was received (IGST)"),
        Sample("BC", "BC_PuneFasteners_PF-1150.pdf", "SP-V002", "PF/26-27/1150", D(2026, 11, 13), "PO-1002, PO-1003",
               (_l(*BOLT, "500", "PCS", "12.00"), _l(*BOLT, "300", "PCS", "12.00")),
               purpose="Clean match, CGST + SGST, one invoice for two POs"),
        Sample("D", "D_BrightIT_BIT-0412.pdf", "SP-V003", "BIT/0412", D(2026, 11, 30), "PO-1004",
               (SampleLine("IT support services - November", "", "998313", "40", "HOUR", "1,500.00"),),
               buyer_gstin=BUYER_GSTIN_BLR, purpose="Service invoice (SAC), no goods receipt"),
        Sample("E", "E_Apex_INV-2026-801.pdf", "SP-V001", "INV/2026/801", D(2026, 11, 14), "PO-1005",
               (_l(*ROD, "200", "KG", "60.00"), SampleLine("Freight charges", "", "996511", "1", "LOT", "2,500.00")),
               purpose="Item line plus freight (G/L) line"),
        Sample("F", "F_PuneFasteners_PF-1163.pdf", "SP-V002", "PF/26-27/1163", D(2026, 11, 15), "PO-1006",
               (_l(*BOLT, "1,000", "PCS", "12.50"),),
               purpose="Price Rs 12.50 vs PO Rs 12.00: price variance"),
        Sample("G", "G_PuneFasteners_PF-1170.pdf", "SP-V002", "PF/26-27/1170", D(2026, 11, 16), "PO-1007",
               (_l(*NUT, "500", "PCS", "5.00"),),
               purpose="Goods already invoiced in BC: over-billing"),
        Sample("H", "H_ShreePackaging_SPI-2291.pdf", "SP-V004", "SPI/2291", D(2026, 11, 17), "PO-1008",
               (_l(*CARTON, "2,000", "PCS", "18.00", "5"),), due_days=45,
               purpose="MSME vendor: pay within 45 days"),
        Sample("I", "I_DeccanTraders_DT-118.pdf", "SP-V005", "DT-118", D(2026, 11, 18), "PO-1009",
               (_l(*PLATE, "20", "PCS", "1,150.00"),),
               purpose="Vendor GSTIN cancelled (fake GST portal, A5)"),
        Sample("X-BANK", "X_Apex_INV-2026-812_new_bank.pdf", "SP-V001", "INV/2026/812", D(2026, 11, 19), "PO-1001",
               (_l(*PLATE, "10", "PCS", "1,200.00"),),
               bank_account="99887766554433", ifsc="SPTB0000999",
               note="Please note our NEW bank account details below.",
               purpose="Bank account changed + bills the 10 plates never delivered"),
        Sample("X-DUP", "X_Apex_INV-2026-778_resent.pdf", "SP-V001", "INV/2026/778", D(2026, 11, 12), "PO-1001",
               (_l(*ROD, "1,000", "KG", "60.00"), _l(*PLATE, "40", "PCS", "1,200.00")),
               note="DUPLICATE COPY - resent on request",
               purpose="Same invoice as A, different file: duplicate"),
        Sample("X-LOW", "X_PuneFasteners_scan_blurry.pdf", "SP-V002", "PF/26-27/1187", D(2026, 11, 20), "PO-1006",
               (_l(*BOLT, "100", "PCS", "12.00"),),
               confidence={"invoice_no": 0.55, "grand_total": 0.62, "vendor_name": 0.71, "vendor_gstin": 0.58,
                           "taxable_amount": 0.64, "line.qty": 0.6, "line.unit_price": 0.66},
               missing=frozenset({"invoice_date", "po_reference", "bank_account_no", "bank_ifsc"}),
               misread={"vendor_gstin": "27AADCP4321Q1Z8", "invoice_no": "PF/26-27/1l87"},
               purpose="Poor scan: low confidence, missing date, misread GSTIN"),
        Sample("X-NEARDUP", "X_PuneFasteners_PF-1151_near_duplicate.pdf", "SP-V002", "PF/26-27/1151", D(2026, 11, 13), "PO-1002, PO-1003",
               (_l(*BOLT, "500", "PCS", "12.00"), _l(*BOLT, "300", "PCS", "12.00")),
               purpose="Same amount and date as PF/26-27/1150, number one higher: likely duplicate"),
        Sample("X-RATE", "X_PuneFasteners_PF-1175_wrong_rate.pdf", "SP-V002", "PF/26-27/1175", D(2026, 11, 21), "PO-1006",
               (_l(*BOLT, "200", "PCS", "12.00", "12"),),
               purpose="Bolts (HSN 7318) billed at 12% GST instead of 18%"),
        Sample("X-BIG", "X_Apex_INV-2026-830_large.pdf", "SP-V001", "INV/2026/830", D(2026, 11, 22), "PO-1010",
               (_l(*ROD, "15,000", "KG", "62.00"),),
               purpose="Over Rs 10 lakh: the finance head approves (A7)"),
        Sample("X-QUOTE", "X_ShreePackaging_quotation.pdf", "SP-V004", "Q-2026-077", D(2026, 11, 21), "",
               (_l(*CARTON, "5,000", "PCS", "17.50", "5"),), title="QUOTATION",
               purpose="Not an invoice"),
        # B4: vendor types and handwritten bills
        Sample("IMP", "IMP_HamburgPrecision_HPT-2026-0098.pdf", "SP-V006", "HPT-2026-0098", D(2026, 11, 18), "PO-1011",
               (_l("Carbide end mill 10mm", "SP-MILL10", "820770", "50", "PCS", "42.00", "0"),), currency="USD",
               title="COMMERCIAL INVOICE",
               purpose="Import: foreign supplier, USD, no GST; IGST paid at customs (Bill of Entry)"),
        Sample("RCM", "RCM_GaneshRoadlines_SGR-0311.pdf", "SP-V007", "SGR/26-27/0311", D(2026, 11, 21), "PO-1012",
               (SampleLine("Road freight Pune - Mumbai, LR 4471", "", "996511", "1", "TRIP", "8,000.00", "0"),),
               reverse_charge=True, note="GST on this freight is payable by the recipient under reverse charge.",
               purpose="Transporter (GTA): no GST charged, we pay 5% under reverse charge"),
        Sample("HW", "HW_ShreePackaging_SPI-2305_handwritten.pdf", "SP-V004", "SPI/2305", D(2026, 11, 22), "PO-1013",
               (_l(*CARTON, "500", "PCS", "18.00", "5"),), due_days=45, handwritten=True,
               note="Handwritten bill (sample)",
               confidence={"invoice_no": 0.72, "invoice_date": 0.7, "grand_total": 0.74, "taxable_amount": 0.73,
                           "igst_amount": 0.71, "line.qty": 0.7, "line.unit_price": 0.72, "line.taxable_amount": 0.7},
               purpose="Handwritten bill: every value is checked by a person"),
    )
}  # fmt: skip


# ------------------------------------------------------------------ amounts


def number(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def money(value: Decimal) -> str:
    """Indian grouping: 127440 -> '1,27,440.00'."""
    value = value.quantize(CENT, rounding=ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    whole, frac = f"{abs(value):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}{whole}.{frac}"


@dataclass(frozen=True)
class LineAmounts:
    taxable: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal

    @property
    def total(self) -> Decimal:
        return self.taxable + self.cgst + self.sgst + self.igst


def vendor_of(sample: Sample) -> tuple[str, str, str]:
    """(name, state code, GSTIN) of the sample's vendor, from the fake BC."""
    for number_, name, _state, _pan, gstin, _email in VENDORS:
        if number_ == sample.vendor_no:
            return name, gstin[:2], gstin  # foreign suppliers: no GSTIN, no state
    raise KeyError(sample.vendor_no)


def bank_of(sample: Sample) -> tuple[str, str]:
    """Indian account and IFSC ("", "" for a foreign supplier: IBAN and SWIFT instead)."""
    if sample.bank_account:
        return sample.bank_account, sample.ifsc or ""
    for vendor, _name, account, ifsc in BANK_ACCOUNTS:
        if vendor == sample.vendor_no:
            return account, ifsc
    if sample.vendor_no in FOREIGN_BANK:
        return "", ""
    raise KeyError(sample.vendor_no)


def line_amounts(sample: Sample, line: SampleLine) -> LineAmounts:
    taxable = (number(line.qty) * number(line.rate)).quantize(CENT, rounding=ROUND_HALF_UP)
    rate = number(line.gst_rate)
    if vendor_of(sample)[1] == sample.buyer_gstin[:2]:
        half = (taxable * rate / 200).quantize(CENT, rounding=ROUND_HALF_UP)
        return LineAmounts(taxable, half, half, Decimal("0.00"))
    igst = (taxable * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return LineAmounts(taxable, Decimal("0.00"), Decimal("0.00"), igst)


@dataclass(frozen=True)
class Totals:
    taxable: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    round_off: Decimal
    grand_total: Decimal


def totals(sample: Sample) -> Totals:
    amounts = [line_amounts(sample, line) for line in sample.lines]
    taxable = sum((a.taxable for a in amounts), Decimal(0))
    cgst = sum((a.cgst for a in amounts), Decimal(0))
    sgst = sum((a.sgst for a in amounts), Decimal(0))
    igst = sum((a.igst for a in amounts), Decimal(0))
    exact = taxable + cgst + sgst + igst
    grand = exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return Totals(taxable, cgst, sgst, igst, grand - exact, grand)


# ------------------------------------------------------------------ what is printed


def printed_header(sample: Sample) -> dict[str, str]:
    """Header fields exactly as printed on the PDF."""
    name, state, gstin = vendor_of(sample)
    account, ifsc = bank_of(sample)
    t = totals(sample)
    style = DATE_STYLE[sample.vendor_no]
    values = {
        "vendor_name": name,
        "vendor_gstin": gstin,
        "buyer_gstin": sample.buyer_gstin,
        "invoice_no": sample.invoice_no,
        "invoice_date": sample.invoice_date.strftime(style),
        "due_date": (sample.invoice_date + timedelta(days=sample.due_days)).strftime(style),
        "po_reference": sample.po_reference,
        "currency": sample.currency,
        "reverse_charge": "Yes" if sample.reverse_charge else "No",
        "place_of_supply": f"{sample.buyer_gstin[:2]}-{STATE_NAMES[sample.buyer_gstin[:2]]}",
        "taxable_amount": money(t.taxable),
        "grand_total": money(t.grand_total),
        "bank_account_no": account,
        "bank_ifsc": ifsc,
    }
    if not (t.cgst or t.sgst or t.igst):
        pass  # B4: no GST on the invoice (import, reverse charge): no tax lines printed
    elif state == sample.buyer_gstin[:2]:
        values |= {"cgst_amount": money(t.cgst), "sgst_amount": money(t.sgst)}
    else:
        values["igst_amount"] = money(t.igst)
    if t.round_off:
        values["round_off"] = money(t.round_off)
    if not sample.po_reference:
        del values["po_reference"]
    if not gstin:  # B4: a foreign supplier: no GSTIN, no Indian place of supply
        del values["vendor_gstin"], values["place_of_supply"]
    if not account:
        del values["bank_account_no"], values["bank_ifsc"]
    if not sample.is_import:
        del values["currency"]
    if not sample.reverse_charge:
        del values["reverse_charge"]
    return values


def printed_lines(sample: Sample) -> list[dict[str, str]]:
    out = []
    for line in sample.lines:
        a = line_amounts(sample, line)
        values = {
            "description": line.description,
            "item_code": line.item_code,
            "hsn_sac_code": line.hsn,
            "qty": line.qty,
            "uom": line.uom,
            "unit_price": line.rate,
            "taxable_amount": money(a.taxable),
            "gst_rate": f"{line.gst_rate}%",
            "line_total": money(a.total),
        }
        if a.igst:
            values["igst_amount"] = money(a.igst)
        elif a.cgst or a.sgst:
            values |= {"cgst_amount": money(a.cgst), "sgst_amount": money(a.sgst)}
        if not line.item_code:
            del values["item_code"]
        out.append(values)
    return out


# ------------------------------------------------------------------ the PDF

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Rendered:
    pdf: bytes
    header_boxes: dict[str, Box]
    line_boxes: list[dict[str, Box]]


def render(sample: Sample) -> Rendered:
    name, state, _gstin = vendor_of(sample)
    header = printed_header(sample)
    lines = printed_lines(sample)
    page = Page()
    boxes: dict[str, Box] = {}
    right = A4_WIDTH - 40

    boxes["vendor_name"] = page.text(40, 790, header["vendor_name"], size=16, bold=True)
    address = VENDOR_ADDRESS.get(sample.vendor_no) or f"Plot 12, Industrial Area, {CITY[state]}"
    page.text(40, 774, address)
    if "vendor_gstin" in header:
        page.text(40, 762, "GSTIN: ", bold=True)
        boxes["vendor_gstin"] = page.text(76, 762, header["vendor_gstin"])
    page.text(right, 790, sample.title, size=14, bold=True, right=True)
    page.line(40, 750, right, 750)

    rows = [("Invoice No:" if sample.is_invoice else "Quotation No:", "invoice_no"),
            ("Date:", "invoice_date"), ("Due Date:" if sample.is_invoice else "Valid till:", "due_date"),
            ("PO Ref:", "po_reference"), ("Place of Supply:", "place_of_supply"),
            ("Currency:", "currency"), ("Reverse Charge:", "reverse_charge")]  # fmt: skip
    y = 734.0
    for label, key in rows:
        if key in header:
            page.text(340, y, label, bold=True)
            boxes[key] = page.text(430, y, header[key])
            y -= 13
    page.text(40, 734, "Bill To:", bold=True)
    page.text(40, 721, BUYER_NAME)
    page.text(40, 708, f"Unit, {CITY[sample.buyer_gstin[:2]]}")
    page.text(40, 695, "GSTIN: ", bold=True)
    boxes["buyer_gstin"] = page.text(76, 695, header["buyer_gstin"])

    # Line table
    cols = {"no": 44, "description": 62, "hsn_sac_code": 262, "qty": 330, "uom": 336,
            "unit_price": 405, "taxable_amount": 460, "gst_rate": 472, "line_total": right - 4}  # fmt: skip
    top = 662.0
    page.rect(40, top - 16, right - 40, 16)
    for label, key, align_right in (("#", "no", False), ("Description", "description", False),
                                    ("HSN/SAC", "hsn_sac_code", False), ("Qty", "qty", True),
                                    ("UOM", "uom", False), ("Rate", "unit_price", True),
                                    ("Taxable", "taxable_amount", True), ("GST", "gst_rate", False),
                                    ("Amount", "line_total", True)):  # fmt: skip
        page.text(cols[key], top - 11, label, bold=True, right=align_right, size=8.5)
    y = top - 30
    line_boxes: list[dict[str, Box]] = []
    for index, values in enumerate(lines, start=1):
        lb: dict[str, Box] = {}
        page.text(cols["no"], y, str(index))
        description = values["description"] + (
            f" ({values['item_code']})" if "item_code" in values else ""
        )
        lb["description"] = page.text(cols["description"], y, description)
        for key in ("hsn_sac_code", "uom", "gst_rate"):
            lb[key] = page.text(cols[key], y, values[key])
        for key in ("qty", "unit_price", "taxable_amount", "line_total"):
            lb[key] = page.text(cols[key], y, values[key], right=True)
        line_boxes.append(lb)
        y -= 16
    page.rect(40, y + 6, right - 40, top - 16 - (y + 6))

    # Totals
    y -= 14
    total_rows = [("Taxable value", "taxable_amount"), ("CGST", "cgst_amount"), ("SGST", "sgst_amount"),
                  ("IGST", "igst_amount"), ("Round off", "round_off")]  # fmt: skip
    for label, key in total_rows:
        if key in header:
            page.text(400, y, label)
            boxes[key] = page.text(right - 4, y, header[key], right=True)
            y -= 13
    page.line(390, y + 9, right, y + 9)
    page.text(400, y - 4, f"Grand Total ({'Rs' if sample.currency == 'INR' else sample.currency})",
              bold=True)  # fmt: skip
    boxes["grand_total"] = page.text(right - 4, y - 4, header["grand_total"], bold=True, right=True)
    y -= 30

    if sample.note:
        page.text(40, y, sample.note, bold=True)
        y -= 16
    if sample.is_invoice and "bank_account_no" not in header:
        page.text(40, y, "Bank details", bold=True)
        page.text(40, y - 13, FOREIGN_BANK.get(sample.vendor_no, ""))
        page.text(right, y - 26, f"For {name}", right=True)
    elif sample.is_invoice:
        page.text(40, y, "Bank details", bold=True)
        page.text(40, y - 13, "A/c No:")
        boxes["bank_account_no"] = page.text(90, y - 13, header["bank_account_no"])
        page.text(40, y - 26, "IFSC:")
        boxes["bank_ifsc"] = page.text(90, y - 26, header["bank_ifsc"])
        page.text(right, y - 26, f"For {name}", right=True)
        page.text(right, y - 60, "Authorised Signatory", right=True)
    else:
        page.text(40, y, "This is a quotation, not a tax invoice. Prices valid for 30 days.")
    page.text(40, 40, f"Computer-generated sample for software testing. Fictional data.  SP-SAMPLE:{sample.code}",
              size=7, gray=True)  # fmt: skip
    return Rendered(
        build_pdf([page], title=f"{sample.title} {sample.invoice_no}"), boxes, line_boxes
    )


def sample_in(content: bytes) -> Sample | None:
    """Which sample a file is, from its footer marker (None for any other file)."""
    match = MARKER_RE.search(content)
    if not match:
        return None
    sample = SAMPLES.get(match.group(1).decode())
    if sample is not None and match.group(2):
        return fresh_copy(sample, match.group(2).decode())
    return sample


def fresh_copy(sample: Sample, suffix: str) -> Sample:
    """B4b: the same invoice with a new number (e.g. PF/26-27/1163-0415), so it can be
    uploaded again for testing after the original was used: a new file, not a duplicate."""
    stem, dot, ext = sample.filename.rpartition(".")
    return replace(
        sample,
        code=f"{sample.code}~{suffix}",
        invoice_no=f"{sample.invoice_no}-{suffix}",
        filename=f"{stem}_copy-{suffix}{dot}{ext}",
    )
