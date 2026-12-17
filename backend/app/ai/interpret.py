"""Turns an Azure Document Intelligence Layout result into our fields (A4d).

Layout reads the page (text, tables, key-value pairs, QR codes, positions) but doesn't know
what anything means. This module decides which value is the invoice number, the GSTINs,
the totals and the line items, using Indian invoice conventions.

It works on the result as JSON: what Studio's "Result" tab shows, and what the SDK's
result.as_dict() returns. So it runs, and is tested, without Azure:

    python -m app.ai.interpret result.json      (a result saved from Studio)

Where a header value comes from, most trusted first:
1. the e-invoice QR code (signed by the IRP). If the printed value disagrees with it, the
   QR value is used but its confidence is lowered, so a person looks at it
2. a labelled value: key-value pairs ("Invoice No: X"), table rows ("CGST @ 9% | 16,801.20")
   and single lines ("Grand Total 2,20,282.40")
3. a pattern anywhere in the text (GSTINs)

Values are returned as printed; normalize.py turns them into dates and Decimals later,
exactly as for the fake extractor. Boxes are in PDF points, origin bottom-left, like the
fake's (see Field in base.py).

B1: every value says where it came from (Field.source: page, qr, microsoft, calculated). With
AZURE_DI_MODEL=prebuilt-invoice, Microsoft's own invoice fields are a second opinion
(cross_check below): they fill a value our rules didn't find, confirm one they did, or turn
it amber when they disagree. They never replace a value our rules read.
"""

import base64
import binascii
import json
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from app.ai.base import DocumentKind, ExtractedInvoice, ExtractedLine, Field, FieldSource
from app.services.bc_sync.mapping import gstin_problem
from app.services.invoices import normalize as n

PROVIDER = "azure_document_intelligence"

QR_CONFIDENCE = 0.99  # the e-invoice QR is signed by the government portal
DISAGREES_CONFIDENCE = 0.6  # printed value and QR disagree: a person must look
BAD_GSTIN_CONFIDENCE = 0.5  # looks like a GSTIN but the check digit is wrong
VENDOR_NAME_CONFIDENCE = 0.7  # a guess from the top of the page: always worth a look
REPAIRED_GSTIN_CONFIDENCE = 0.8  # OCR mixed up O/0, I/1, S/5...; the check digit confirms the fix
MICROSOFT_FILL_CONFIDENCE = 0.85  # only Microsoft's model found it: amber, worth a look
AGREED_CONFIDENCE = 0.9  # our rules and Microsoft's model read the same value
PAN_IN_TEXT = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")

# Same shape as GSTIN_RE in bc_sync/mapping.py (which also checks the check digit)
GSTIN_IN_TEXT = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
# 15 letters/digits, maybe with spaces or dashes, starting with 2 digit-like characters:
# "27 AAPCA 1234 F1Z5", "27AAPCAl234FlZ5". Kept only if it repairs into a valid GSTIN.
GSTIN_NOISY = re.compile(r"(?<![A-Za-z0-9])[0-9OoIlSB]{2}(?:[ \-]?[A-Za-z0-9]){13}(?![A-Za-z0-9])")
TO_DIGIT = str.maketrans("OQDILSBZG", "000115826")  # applied after upper()
TO_LETTER = str.maketrans("015826", "OISBZG")
DIGIT_POSITIONS = (0, 1, 7, 8, 9, 10)
LETTER_POSITIONS = (2, 3, 4, 5, 6, 11)
TAX_FIELDS = ("cgst_amount", "sgst_amount", "igst_amount")
RATE_IN_LABEL = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")
NUMBER = re.compile(r"\(?-?(?:rs\.?|inr|₹)?\s*\d[\d,]*(?:\.\d+)?\)?(?:/-)?", re.I)
AMOUNT_AT_END = re.compile(r"(\(?-?(?:rs\.?|inr|₹)?\s*\d[\d,]*\.\d{2}\)?(?:/-)?)\s*$", re.I)

Json = dict[str, Any]

# ------------------------------------------------------------------ labels

# (field, label pattern, labels that must NOT match). First match wins, so order matters.
HEADER_LABELS: tuple[tuple[str, str, str | None], ...] = (
    # B4: "Currency: USD"; "Tax payable on reverse charge: Yes"
    ("currency", r"^currency(\s*code)?$|^invoice\s*currency$", None),
    ("reverse_charge", r"\breverse\s*charge\b", None),
    ("due_date", r"\bdue\s*date\b|\bpayment\s*due\b", None),
    ("invoice_date",
     r"\b(invoice|inv|bill|document|doc)\.?\s*(date|dt)\b|^dated?$|^dt$",
     r"way|ack|challan|po\b|order"),
    ("invoice_no",
     r"\b(invoice|inv|bill|document|doc)\.?\s*(no|number|#|num)\b"
     r"|\b(credit|debit)\s*note\s*(no|number|#|num)\b",
     # B1 pilot: "Original Invoice No." on a credit note is the OTHER document's number
     r"way|ewb|ack|challan|vehicle|\blr\b|transport|irn|original|\borig\b|against"),
    ("po_reference",
     r"\b(po|p\.\s*o|purchase\s*order|buyer'?s?\s*order|order)\.?\s*(no|number|ref|reference|#)?\b",
     r"date"),
    ("place_of_supply", r"\bplace\s*of\s*supply\b|\bpos\b", None),
    ("irn", r"^irn\b|\birn\s*(no|number)?$", None),
    ("bank_ifsc", r"\bifsc\b|\bifs\s*code\b", None),
    ("bank_account_no", r"\b(a/?c|account)\.?\s*(no|number|#)?\b", r"ifsc|name|type|holder"),
    ("vendor_pan", r"\bpan\b|\bp\.\s*a\.\s*n\b",
     r"buyer|customer|bill(ed)?\s*to|ship|recipient|consignee"),
)  # fmt: skip

AMOUNT_LABELS: tuple[tuple[str, str], ...] = (
    ("round_off", r"round(ing|ed)?\s*off|\brounding\b"),
    ("taxable_amount",
     r"taxable\s*(value|amount|amt)|sub\s*-?\s*total|total\s*before\s*tax"
     # B1 pilot: "Total Value of Goods 36,000" is before tax, not the grand total
     r"|(total\s*)?value\s*of\s*goods|goods\s*value|assessable\s*value"),
    ("cess_amount", r"\bcess\b"),
    ("cgst_amount", r"\bcgst\b"),
    ("sgst_amount", r"\b(sgst|utgst)\b"),
    ("igst_amount", r"\bigst\b"),
    ("grand_total",
     r"grand\s*total|\bg\.?\s*total|\bgr\.?\s*total|invoice\s*(total|value)"
     r"|total\s*invoice\s*value|net\s*(payable|amount)|amount\s*payable|total\s*amount"
     r"|^total\b(?!.*\b(qty|quantity|tax)\b)"),
)  # fmt: skip

# A plain "Total" is only a guess for the grand total (often the total before tax): a clearer
# label anywhere on the page ("G. Total", "Invoice Value", "Net Payable") replaces it.
WEAK_TOTAL = re.compile(r"^total\b")
STRONG_TOTAL = re.compile(
    r"grand|\bg\.?\s*total|\bgr\.?\s*total|invoice\s*(total|value)|net\s*(payable|amount)"
    r"|amount\s*payable|total\s*amount|total\s*invoice"
)
TOTALS_TOLERANCE = 1  # rupees: round-off differences
BUYER_WORDS = (
    r"bill(ed)?\s*to|buyer|customer|recipient|ship(ped)?\s*to|consignee|sold\s*to|party|receiver"
)
SELLER_WORDS = r"seller|supplier|vendor|from\b|our\s*gstin"

# Item-table columns: (field, header pattern). First match wins per header, so order matters.
COLUMNS: tuple[tuple[str | None, str], ...] = (
    (None, r"^(#|s\.?\s*no\.?|sr\.?\s*no\.?|sl\.?\s*no\.?|no\.?|sr\.?|sl\.?)$"),  # serial number
    ("hsn_sac_code", r"\b(hsn|sac)\b"),
    ("item_code", r"\b(item|part|product|material)\s*(code|no)\b|\bsku\b|^code$"),
    # a per-tax rate column ("CGST Rate"): we keep only the line's total GST rate
    (None, r"\b(cgst|sgst|utgst|igst)\b.*(rate|%)|(rate|%).*\b(cgst|sgst|utgst|igst)\b"),
    ("gst_rate", r"(gst|tax)\s*(rate|%)|^gst$|^rate\s*%$|^%$|^tax\s*%$"),
    ("cgst_amount", r"\bcgst\b"),
    ("sgst_amount", r"\b(sgst|utgst)\b"),
    ("igst_amount", r"\bigst\b"),
    ("cess_amount", r"\bcess\b"),
    ("taxable_amount", r"\btaxable\b"),
    ("qty", r"\b(qty|quantity|nos)\b"),
    ("unit_price", r"unit\s*price|\brate\b|\bprice\b"),
    ("uom", r"\b(unit|uom|per)\b"),
    ("line_total", r"\b(amount|amt|total|value)\b"),
    ("description", r"descr|particular|\bitem|goods|product|material|service"),
)  # fmt: skip

NUMERIC_LINE_FIELDS = ("qty", "unit_price", "taxable_amount", "line_total")
AMOUNT_FIELDS = ("taxable_amount", "cgst_amount", "sgst_amount", "igst_amount", "cess_amount",
                 "round_off", "grand_total")  # fmt: skip


def _label(text: str) -> str:
    """'Invoice No.:' -> 'invoice no.'; used only for matching labels."""
    return " ".join(text.lower().replace(":", " ").replace("_", " ").split()).strip(" .-")


def header_field_for(label: str) -> str | None:
    text = _label(label)
    for name, pattern, never in HEADER_LABELS:
        if re.search(pattern, text) and not (never and re.search(never, text)):
            return name
    return None


def is_rate_label(label: str) -> bool:
    """'IGST %', 'CGST Rate': a column or label holding the tax rate, not the amount."""
    text = _label(label)
    return bool(re.search(r"%|\brate\b", text)) and not RATE_IN_LABEL.search(text)


def is_weak_total(label: str) -> bool:
    text = _label(label)
    return bool(WEAK_TOTAL.search(text)) and not STRONG_TOTAL.search(text)


def amount_field_for(label: str) -> str | None:
    text = _label(label)
    for name, pattern in AMOUNT_LABELS:
        if re.search(pattern, text):
            return name
    return None


def column_field_for(header: str) -> str | None:
    text = _label(header)
    for name, pattern in COLUMNS:
        if re.search(pattern, text):
            return name
    return None


# ------------------------------------------------------------------ words and positions


@dataclass(frozen=True)
class _Word:
    offset: int
    length: int
    confidence: float
    page: int


@dataclass(frozen=True)
class _Page:
    number: int
    width: float
    height: float
    unit: str  # "inch" (PDF) or "pixel" (images)


class _Doc:
    """The Layout result plus quick lookups: words by text position, page sizes."""

    def __init__(self, result: Json) -> None:
        self.r = result.get("analyzeResult", result)  # Studio's download wraps it
        self.content: str = self.r.get("content") or ""
        self.pages: dict[int, _Page] = {}
        self.words: list[_Word] = []
        for p in self.r.get("pages") or []:
            number = int(p.get("pageNumber", 1))
            self.pages[number] = _Page(
                number, float(p.get("width") or 0), float(p.get("height") or 0),
                str(p.get("unit") or "inch"),
            )  # fmt: skip
            for w in p.get("words") or []:
                span = w.get("span") or {}
                self.words.append(
                    _Word(int(span.get("offset", -1)), int(span.get("length", 0)),
                          float(w.get("confidence", 0.0)), number)
                )  # fmt: skip
        self.words.sort(key=lambda w: w.offset)

    def confidence(self, spans: Iterable[Json] | None) -> float | None:
        """Weakest word confidence inside the spans (None if no words found)."""
        found = [w.confidence for w in self._words_in(spans)]
        return min(found) if found else None

    def _words_in(self, spans: Iterable[Json] | None) -> Iterator[_Word]:
        for s in spans or []:
            start, end = int(s.get("offset", 0)), int(s.get("offset", 0)) + int(s.get("length", 0))
            for w in self.words:
                if w.offset >= end:
                    break
                if w.offset >= start and w.offset + w.length <= end:
                    yield w

    def box(
        self, region: Json | None
    ) -> tuple[int | None, tuple[float, float, float, float] | None]:
        """(page, x/y/width/height in PDF points from the bottom-left) for a bounding region.

        PDFs come back in inches (x 72 = points). Images come back in pixels; those are kept
        in pixels (also from the bottom-left), since an image has no point size.
        """
        if not region:
            return None, None
        number = int(region.get("pageNumber", 1))
        polygon = [float(v) for v in region.get("polygon") or []]
        page = self.pages.get(number)
        if len(polygon) < 4 or page is None:
            return number, None
        xs, ys = polygon[0::2], polygon[1::2]
        scale = 72.0 if page.unit == "inch" else 1.0
        x0, x1, top, bottom = min(xs), max(xs), min(ys), max(ys)
        return number, (
            round(x0 * scale, 1),
            round((page.height - bottom) * scale, 1),
            round((x1 - x0) * scale, 1),
            round((bottom - top) * scale, 1),
        )

    def field(self, value: str | None, element: Json, *, fallback: float = 0.0,
              cap: float = 1.0, source: FieldSource = "page") -> Field:  # fmt: skip
        """A Field for a Layout element (cell, key-value value, line, paragraph)."""
        regions = element.get("boundingRegions") or (
            [{"pageNumber": element["pageNumber"], "polygon": element["polygon"]}]
            if "polygon" in element and "pageNumber" in element
            else []
        )
        page, box = self.box(regions[0] if regions else None)
        spans = element.get("spans") or ([element["span"]] if "span" in element else [])
        found = self.confidence(spans)
        confidence = min(found if found is not None else fallback, cap)
        return Field(value, round(confidence, 3), page=page, box=box, source=source)


def _text(value: str | None) -> str | None:
    """Cell text without Layout's checkbox markers; None when empty."""
    if value is None:
        return None
    return n.clean(value.replace(":selected:", "").replace(":unselected:", ""))


def _is_number(value: str | None) -> bool:
    return value is not None and n.parse_number(value) is not None


# ------------------------------------------------------------------ the interpreter


class _Interpreter:
    def __init__(self, result: Json) -> None:
        self.doc = _Doc(result)
        self.fields: dict[str, Field] = {}
        self.lines: list[ExtractedLine] = []
        self.kind_from_qr: DocumentKind | None = None
        self.tax_rates: dict[str, set[str]] = {}  # "cgst_amount" -> {"9"} from "CGST @ 9%"
        self.item_columns: tuple[dict[int, str], int, int] | None = None  # columns, count, page
        self.qr_token: str | None = None
        self.notes: list[str] = []
        self.weak: set[str] = set()

    def offer(self, name: str, fld: Field, *, weak: bool = False) -> None:
        """Keeps the first value found for a field (sources are tried most trusted first).

        A weak value (a plain "Total" for the grand total) is replaced by a later clear one.
        """
        if not fld.value:
            return
        if name not in self.fields:
            self.fields[name] = fld
            if weak:
                self.weak.add(name)
        elif name in self.weak and not weak:
            self.fields[name] = fld
            self.weak.discard(name)

    def run(self) -> ExtractedInvoice:
        self.key_value_pairs()
        self.tables()
        self.single_lines()
        self.gstins()
        self.vendor_name()
        kind = self.document_kind()
        self.cross_check()  # Microsoft's invoice fields, if the model returned them
        self.qr_code()  # it checks (and may correct) what the page says
        self.line_taxes()  # needs the header taxes and the lines
        self.consistency()  # last: do the numbers add up?
        kind = self.kind_from_qr or kind
        handwritten = handwritten_share(self.doc.r) >= HANDWRITTEN_SHARE
        if handwritten:
            self.notes.append("Mostly handwritten: check every value")
        return ExtractedInvoice(
            kind, self.fields, self.lines, provider=PROVIDER,
            model_id=self.doc.r.get("modelId"), pages=len(self.doc.pages) or None,
            qr_token=self.qr_token, notes=tuple(self.notes), handwritten=handwritten,
        )  # fmt: skip

    # --- labelled values

    def key_value_pairs(self) -> None:
        for kv in self.doc.r.get("keyValuePairs") or []:
            key, value = kv.get("key") or {}, kv.get("value") or {}
            label, text = key.get("content") or "", _text(value.get("content"))
            if not text:
                continue
            pair_conf = float(kv.get("confidence", 1.0))
            if re.search(r"gstin|gst\s*(no|number|reg)", _label(label)):
                party = "buyer_gstin" if re.search(BUYER_WORDS, _label(label)) else "vendor_gstin"
                match = GSTIN_IN_TEXT.search(n.clean_code(text) or "")
                if match:
                    self.offer(party, self._gstin_field(match.group(0), value, cap=pair_conf))
                continue
            name = header_field_for(label) or amount_field_for(label)
            if name == "vendor_pan":
                pan = PAN_IN_TEXT.search(n.clean_code(text) or "")
                if pan:
                    self.offer(name, self.doc.field(pan.group(0), value, cap=pair_conf))
                continue
            if name in ("taxable_amount", "cgst_amount", "sgst_amount", "igst_amount",
                        "cess_amount", "round_off", "grand_total"):  # fmt: skip
                if is_rate_label(label) and not AMOUNT_AT_END.search(text):
                    continue  # B1 pilot: "IGST %" -> "18" is the rate, not the amount
                match = AMOUNT_AT_END.search(text) or NUMBER.search(text)
                text = match.group(0).strip() if match else None
            if name and text:
                self.note_rate(name, label)
                weak = name == "grand_total" and is_weak_total(label)
                self.offer(name, self.doc.field(text, value, cap=pair_conf), weak=weak)

    def tables(self) -> None:
        """Item tables give the lines; other tables may hold totals.

        Azure returns a table that runs over several pages as one table per page. A part
        with its own header row is read normally. A part without one (same number of
        columns, on a later page) continues the item table above it with the same columns.
        """
        for table in self.doc.r.get("tables") or []:
            rows = _rows(table)
            columns, header_rows = _columns(rows)
            count, page = int(table.get("columnCount") or 0), _table_page(table)
            if _is_item_table(columns):
                self._item_rows(rows, columns, header_rows)
                self.item_columns = (columns, count, page)
            elif (
                self.item_columns and count == self.item_columns[1] and page > self.item_columns[2]
            ):
                self._item_rows(rows, self.item_columns[0], set())
                self.item_columns = (self.item_columns[0], count, page)
            else:
                for cells in rows.values():
                    self._total_row(cells)

    def _item_rows(self, rows: dict[int, list[Json]], columns: dict[int, str],
                   header_rows: set[int]) -> None:  # fmt: skip
        amount_is_taxable = "taxable_amount" not in columns.values() and not any(
            v in columns.values() for v in ("cgst_amount", "sgst_amount", "igst_amount")
        )
        for index in sorted(rows):
            if index in header_rows:
                continue
            values: dict[str, Field] = {}
            for cell in rows[index]:
                name = columns.get(int(cell.get("columnIndex", -1)))
                text = _text(cell.get("content"))
                if name and text and name not in values:
                    values[name] = self.doc.field(text, cell)
            if amount_is_taxable and "line_total" in values:
                # No tax columns: "Amount" is qty x rate before GST. line_total is after GST,
                # so it's left for save_result to work out (taxable + line taxes).
                values["taxable_amount"] = values.pop("line_total")
            has_numbers = any(
                _is_number(values[k].value) for k in NUMERIC_LINE_FIELDS if k in values
            )
            description = values.get("description")
            if description and _is_number(description.value):
                description = None
            if description and has_numbers and ("qty" in values or "unit_price" in values):
                self.lines.append(ExtractedLine(values))
            elif description and not has_numbers and self.lines:
                self._continue_description(description)  # a description wrapped onto a new row
            else:
                self._total_row(rows[index])  # "Taxable value | 1,86,680.00" under the items

    def _continue_description(self, more: Field) -> None:
        last = self.lines[-1]
        before = last.get("description")
        joined = Field(f"{before.value} {more.value}" if before.value else more.value,
                       min(before.confidence, more.confidence) if before.value else more.confidence,
                       page=before.page or more.page, box=before.box or more.box)  # fmt: skip
        self.lines[-1] = ExtractedLine({**last.fields, "description": joined})

    def _total_row(self, cells: list[Json]) -> None:
        """A row like 'CGST @ 9% | 16,801.20': label from the text cells, amount from the last."""
        ordered = sorted(cells, key=lambda c: int(c.get("columnIndex", 0)))
        amounts = [c for c in ordered if _is_number(_text(c.get("content"))) and
                   AMOUNT_AT_END.search(_text(c.get("content")) or "")]  # fmt: skip
        label = " ".join(_text(c.get("content")) or "" for c in ordered if c not in amounts)
        name = amount_field_for(label) if label.strip() else None
        if name and amounts:
            cell = amounts[-1]
            self.note_rate(name, label)
            weak = name == "grand_total" and is_weak_total(label)
            self.offer(name, self.doc.field(_text(cell.get("content")), cell), weak=weak)

    def single_lines(self) -> None:
        """'Grand Total 2,20,282.40' on one printed line (when not in a table or pair)."""
        for page in self.doc.r.get("pages") or []:
            for line in page.get("lines") or []:
                text = line.get("content") or ""
                match = AMOUNT_AT_END.search(text)
                if not match:
                    continue
                name = amount_field_for(text[: match.start()])
                if name:
                    self.note_rate(name, text[: match.start()])
                    line_with_page = {**line, "pageNumber": page.get("pageNumber", 1)}
                    weak = name == "grand_total" and is_weak_total(text[: match.start()])
                    self.offer(name, self.doc.field(match.group(1).strip(), line_with_page),
                               weak=weak)  # fmt: skip

    def note_rate(self, name: str, label: str) -> None:
        """Remembers the rate in a tax label: 'CGST @ 9%' -> cgst_amount 9."""
        match = RATE_IN_LABEL.search(label)
        rate = n.parse_number(match.group(1)) if match else None
        if name in TAX_FIELDS and rate is not None:  # "9", "9.0" and "9.00" are one rate
            self.tax_rates.setdefault(name, set()).add(format(rate.normalize(), "f"))

    def line_taxes(self) -> None:
        """GST rate and tax per line, when the invoice prints them only in its totals.

        Many invoices print "CGST @ 9%" once under the items instead of a GST column. Our
        GST check (validation/checks.py) needs a rate on every line, so when the invoice
        uses ONE rate, every line gets it, and its tax is worked out from its taxable value.
        These values are calculated, not read: they carry no box. With several rates on one
        invoice we can't tell which line has which, so the lines are left for a person.
        """
        if not self.lines:
            return
        inter = "igst_amount" in self.fields and "cgst_amount" not in self.fields
        intra = "cgst_amount" in self.fields or "sgst_amount" in self.fields
        rate = self._single_rate(inter)
        for i, line in enumerate(self.lines):
            values = dict(line.fields)
            if "gst_rate" not in values and rate is not None:
                source = self.fields.get("igst_amount" if inter else "cgst_amount")
                values["gst_rate"] = Field(
                    f"{rate}%", source.confidence if source else 0.8, source="calculated",
                    note="The invoice prints one GST rate, in its totals: used for every line",
                )  # fmt: skip
            line_rate = n.parse_percent(values["gst_rate"].value) if "gst_rate" in values else None
            taxable = values.get("taxable_amount")
            amount = n.parse_money(taxable.value) if taxable else None
            printed_tax = any(k in values for k in TAX_FIELDS)
            if taxable is None or line_rate is None or amount is None or printed_tax:
                self.lines[i] = ExtractedLine(values)
                continue
            confidence = min(taxable.confidence, values["gst_rate"].confidence)
            worked_out = "Worked out: taxable value x GST rate"
            if inter:
                values["igst_amount"] = Field(_money(amount * line_rate / 100), confidence,
                                              source="calculated", note=worked_out)  # fmt: skip
            elif intra:
                half = _money(amount * line_rate / 200)
                values["cgst_amount"] = Field(half, confidence, source="calculated",
                                              note=worked_out)  # fmt: skip
                values["sgst_amount"] = Field(half, confidence, source="calculated",
                                              note=worked_out)  # fmt: skip
            self.lines[i] = ExtractedLine(values)

    def _single_rate(self, inter: bool) -> str | None:
        """The invoice's one GST rate ('18'), or None if it shows none or several."""
        if inter:
            rates = self.tax_rates.get("igst_amount", set())
            return next(iter(rates)) if len(rates) == 1 else None
        cgst, sgst = (
            self.tax_rates.get("cgst_amount", set()),
            self.tax_rates.get("sgst_amount", set()),
        )
        if len(cgst) != 1 or len(sgst) > 1:
            return None
        half = n.parse_number(next(iter(cgst)))
        other = n.parse_number(next(iter(sgst))) if sgst else half
        if half is None or other is None:
            return None
        return format((half + other).normalize(), "f")

    # --- do the numbers add up? (B1 pilot: catches misreads whatever the label)

    def consistency(self) -> None:
        """Amber, with a note, when the amounts read can't all be right.

        - CGST and SGST must be equal (same rate on both)
        - the lines must add up to the taxable value
        - taxable + taxes + cess + round-off must equal the grand total (within Rs 1)
        Values confirmed by the e-invoice QR are left as they are.
        """
        money = {k: n.parse_money(f.value) for k, f in self.fields.items()
                 if k in AMOUNT_FIELDS and f.value}  # fmt: skip
        cgst, sgst = money.get("cgst_amount"), money.get("sgst_amount")
        if cgst is not None and sgst is not None and cgst != sgst:
            self._doubt(("cgst_amount", "sgst_amount"),
                        f"CGST ({cgst}) and SGST ({sgst}) should be equal")  # fmt: skip
        taxable = money.get("taxable_amount")
        line_amounts = [n.parse_money(line.get("taxable_amount").value) for line in self.lines]
        if taxable is not None and self.lines and all(a is not None for a in line_amounts):
            lines_total = sum(a for a in line_amounts if a is not None)
            if abs(lines_total - taxable) > TOTALS_TOLERANCE:
                self._doubt(("taxable_amount",),
                            f"The lines add up to {lines_total}, not {taxable}")  # fmt: skip
        total = money.get("grand_total")
        if taxable is None or total is None:
            return
        parts = [money.get(k) for k in ("cgst_amount", "sgst_amount", "igst_amount",
                                         "cess_amount", "round_off")]  # fmt: skip
        expected = taxable + sum(p for p in parts if p is not None)
        if abs(expected - total) > TOTALS_TOLERANCE:
            names = [k for k in ("grand_total", "taxable_amount", *TAX_FIELDS, "cess_amount",
                                 "round_off") if k in money]  # fmt: skip
            self._doubt(tuple(names),
                        f"Taxable + taxes = {expected}, but the total reads {total}")  # fmt: skip

    def _doubt(self, names: tuple[str, ...], note: str) -> None:
        for name in names:
            fld = self.fields.get(name)
            if fld is None or fld.source == "qr":
                continue
            joined = f"{fld.note}; {note}" if fld.note else note
            self.fields[name] = Field(fld.value, min(fld.confidence, DISAGREES_CONFIDENCE),
                                      page=fld.page, box=fld.box, source=fld.source,
                                      note=joined)  # fmt: skip

    # --- patterns

    def gstins(self) -> None:
        """Every GSTIN in the text. The one after 'Bill to'/'Buyer' is the buyer's.

        Which one is really ours is settled later against our GST registrations
        (extraction.py), since the printed layout can mislead.
        """
        content = self.doc.content
        for start, length, gstin, repaired in _gstins_in(content):
            if any(f.value == gstin for f in self.fields.values()):
                continue
            before = content[max(0, start - 250) : start].lower()
            buyer = [m.end() for m in re.finditer(BUYER_WORDS, before)]
            seller = [m.end() for m in re.finditer(SELLER_WORDS, before)]
            is_buyer = bool(buyer) and (not seller or max(buyer) > max(seller))
            if "vendor_gstin" in self.fields and not is_buyer:
                is_buyer = "buyer_gstin" not in self.fields  # second GSTIN on the page
            span = {"offset": start, "length": length}
            element = {"spans": [span], **self._region_for(span)}
            cap = REPAIRED_GSTIN_CONFIDENCE if repaired else 1.0
            self.offer("buyer_gstin" if is_buyer else "vendor_gstin",
                       self._gstin_field(gstin, element, cap=cap))  # fmt: skip

    def _gstin_field(self, gstin: str, element: Json, cap: float = 1.0) -> Field:
        if gstin_problem(gstin):
            cap = min(cap, BAD_GSTIN_CONFIDENCE)
        return self.doc.field(gstin, element, cap=cap)

    def _region_for(self, span: Json) -> Json:
        """The bounding region of the printed line holding a text position."""
        offset = int(span["offset"])
        for page in self.doc.r.get("pages") or []:
            for line in page.get("lines") or []:
                for s in line.get("spans") or []:
                    if int(s["offset"]) <= offset < int(s["offset"]) + int(s["length"]):
                        polygon = line.get("polygon")
                        if polygon:
                            region = {"pageNumber": page.get("pageNumber", 1), "polygon": polygon}
                            return {"boundingRegions": [region]}
        return {}

    def vendor_name(self) -> None:
        """A guess: the first line near the top of page 1 that looks like a business name."""
        pages = self.doc.r.get("pages") or []
        if not pages:
            return
        suffix = (
            r"\b(ltd|limited|pvt|private|llp|co\.?|company|corporation|corp|industries|"
            r"enterprises?|traders?|trading|works|stores?|agencies|agency|mills?|metals?|"
            r"steels?|exports?|imports?|solutions|services|& sons|brothers|bros)\b"
        )
        for line in (pages[0].get("lines") or [])[:12]:
            text = n.clean(line.get("content"))
            if (
                not text
                or GSTIN_IN_TEXT.search(text)
                or re.search(r"invoice|bill\s*of|gstin", text, re.I)
                or re.search(BUYER_WORDS, text, re.I)
            ):
                continue
            if re.search(suffix, text, re.I):
                element = {**line, "pageNumber": pages[0].get("pageNumber", 1)}
                self.offer("vendor_name", self.doc.field(text, element, cap=VENDOR_NAME_CONFIDENCE))
                return

    def document_kind(self) -> DocumentKind:
        top = self.doc.content[:600].lower()
        if "credit note" in top:
            return "credit_note"
        if "debit note" in top:
            return "debit_note"
        if re.search(r"quotation|pro\s*-?forma|estimate|purchase\s*order", top) and not re.search(
            r"tax\s*invoice|\binvoice\s*(no|number|date)", top
        ):
            return "not_an_invoice"
        return "invoice"

    # --- Microsoft's invoice fields (AZURE_DI_MODEL=prebuilt-invoice only)

    def cross_check(self) -> None:
        """A second opinion from Microsoft's invoice model, on the fields it knows.

        - our rules found nothing: Microsoft's value is used, amber (a person glances at it)
        - same value: ours stays, a bit more trusted
        - different value: ours stays, turned amber, with Microsoft's reading as a note
        GSTINs, GST amounts, HSN and place of supply have no proper Microsoft field: they're
        left to our rules (a missing GSTIN is filled only if Microsoft's is a valid GSTIN).
        """
        documents = self.doc.r.get("documents") or []
        if not documents:
            return
        theirs: Json = documents[0].get("fields") or {}
        for name, key in MICROSOFT_FIELDS:
            item = theirs.get(key)
            value = _microsoft_value(name, item) if item else None
            if not value:
                continue
            fallback = float((item or {}).get("confidence") or 0)
            ms = self.doc.field(value, item or {}, fallback=fallback,
                                cap=MICROSOFT_FILL_CONFIDENCE, source="microsoft")  # fmt: skip
            ours = self.fields.get(name)
            if ours is None:
                if name in ("vendor_gstin", "buyer_gstin") and gstin_problem(value):
                    continue
                self.fields[name] = Field(
                    ms.value,
                    ms.confidence,
                    page=ms.page,
                    box=ms.box,
                    source="microsoft",
                    note="Found only by Microsoft's invoice model",
                )
            elif name in ("vendor_gstin", "buyer_gstin", "vendor_name"):
                continue  # filled only: Microsoft often prints a PAN or an address here
            elif _same(name, ours.value, value):
                if ours.confidence < AGREED_CONFIDENCE:
                    self.fields[name] = Field(
                        ours.value,
                        AGREED_CONFIDENCE,
                        page=ours.page,
                        box=ours.box,
                        source=ours.source,
                        note="Microsoft's invoice model read the same",
                    )
            else:
                self.fields[name] = Field(
                    ours.value, min(ours.confidence, DISAGREES_CONFIDENCE), page=ours.page,
                    box=ours.box, source=ours.source,
                    note=f"Microsoft's invoice model read {value!r}",
                )  # fmt: skip
        items = (theirs.get("Items") or {}).get("valueArray") or []
        if items and not self.lines:
            self.lines = [line for item in items if (line := self._microsoft_line(item))]
            if self.lines:
                self.notes.append("Line items taken from Microsoft's invoice model")
        elif items and len(items) != len(self.lines):
            self.notes.append(
                f"Line items: our rules found {len(self.lines)}, "
                f"Microsoft's invoice model {len(items)}"
            )

    def _microsoft_line(self, item: Json) -> ExtractedLine | None:
        parts: Json = item.get("valueObject") or {}
        values: dict[str, Field] = {}
        for name, key in MICROSOFT_LINE_FIELDS:
            part = parts.get(key)
            value = _microsoft_value(name, part) if part else None
            if value:
                values[name] = self.doc.field(
                    value, part or {}, fallback=float((part or {}).get("confidence") or 0),
                    cap=MICROSOFT_FILL_CONFIDENCE, source="microsoft",
                )  # fmt: skip
        return ExtractedLine(values) if "description" in values else None

    # --- e-invoice QR

    def qr_code(self) -> None:
        for page in self.doc.r.get("pages") or []:
            for code in page.get("barcodes") or []:
                if "qr" not in str(code.get("kind", "")).lower():
                    continue
                data = decode_einvoice_qr(code.get("value") or "")
                if data:
                    self.qr_token = (code.get("value") or "").strip()
                    self._apply_qr(data, {**code, "pageNumber": page.get("pageNumber", 1)})
                    return

    def _apply_qr(self, data: Json, code: Json) -> None:
        values = {
            "vendor_gstin": data.get("SellerGstin"),
            "buyer_gstin": data.get("BuyerGstin"),
            "invoice_no": data.get("DocNo"),
            "invoice_date": data.get("DocDt"),
            "grand_total": _qr_money(data.get("TotInvVal")),
            "irn": data.get("Irn"),
        }
        for name, raw in values.items():
            if not raw:
                continue
            value = str(raw)
            printed = self.fields.get(name)
            if printed is None:  # not found on the page: the QR's own position
                page, box = self.doc.box({"pageNumber": code["pageNumber"],
                                          "polygon": code.get("polygon") or []})  # fmt: skip
                self.fields[name] = Field(
                    value,
                    QR_CONFIDENCE,
                    page=page,
                    box=box,
                    source="qr",
                    note="Not printed legibly: taken from the e-invoice QR",
                )
            elif _same(name, printed.value, value):
                self.fields[name] = Field(
                    printed.value,
                    max(printed.confidence, QR_CONFIDENCE),
                    page=printed.page,
                    box=printed.box,
                    source="qr",
                    note="The e-invoice QR shows the same value",
                )
            else:
                self.fields[name] = Field(
                    value, DISAGREES_CONFIDENCE, page=printed.page, box=printed.box, source="qr",
                    note=f"Printed {printed.value!r}, but the e-invoice QR says {value!r}",
                )  # fmt: skip
        kinds: dict[str, DocumentKind] = {
            "CRN": "credit_note",
            "DBN": "debit_note",
            "INV": "invoice",
        }
        self.kind_from_qr = kinds.get(str(data.get("DocTyp")))


# Microsoft's invoice model: our field <- its field (prebuilt-invoice, API 2024-11-30)
MICROSOFT_FIELDS: tuple[tuple[str, str], ...] = (
    ("invoice_no", "InvoiceId"),
    ("invoice_date", "InvoiceDate"),
    ("due_date", "DueDate"),
    ("po_reference", "PurchaseOrder"),
    ("taxable_amount", "SubTotal"),
    ("grand_total", "InvoiceTotal"),
    ("vendor_name", "VendorName"),
    ("vendor_gstin", "VendorTaxId"),
    ("buyer_gstin", "CustomerTaxId"),
)
MICROSOFT_LINE_FIELDS: tuple[tuple[str, str], ...] = (
    ("description", "Description"),
    ("item_code", "ProductCode"),
    ("qty", "Quantity"),
    ("uom", "Unit"),
    ("unit_price", "UnitPrice"),
    ("taxable_amount", "Amount"),
)


def _microsoft_value(name: str, item: Json | None) -> str | None:
    """A Microsoft field as text in the form our normalize.py reads."""
    if not item:
        return None
    if "valueCurrency" in item and isinstance(item["valueCurrency"], dict):
        amount = item["valueCurrency"].get("amount")
        return None if amount is None else _money(amount)
    if "valueNumber" in item and item["valueNumber"] is not None:
        return str(item["valueNumber"])
    if "valueDate" in item and item["valueDate"]:
        return str(item["valueDate"])  # yyyy-mm-dd
    value = item.get("valueString") or item.get("content")
    if value is None:
        return None
    text = n.clean(str(value))
    if name in ("vendor_gstin", "buyer_gstin"):
        match = GSTIN_IN_TEXT.search(n.clean_code(text) or "")
        return match.group(0) if match else None
    return text


def _same(name: str, a: str | None, b: str | None) -> bool:
    if name == "invoice_date":
        return n.parse_date(a) is not None and n.parse_date(a) == n.parse_date(b)
    if name in ("grand_total", "taxable_amount", "due_date"):
        if name == "due_date":
            return n.parse_date(a) is not None and n.parse_date(a) == n.parse_date(b)
        return n.parse_money(a) is not None and n.parse_money(a) == n.parse_money(b)
    return (n.clean_code(a) or "") == (n.clean_code(b) or "")


def decode_einvoice_qr(value: str) -> Json | None:
    """The e-invoice QR: a signed JWT whose payload has 'data' (a JSON string).

    Plain JSON (test samples) is accepted too. None if it isn't an e-invoice QR.
    """
    text = value.strip()
    candidates: list[str] = [text]
    parts = text.split(".")
    if len(parts) == 3:
        try:
            payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode(
                "utf-8"
            )
            candidates.insert(0, payload)
        except (binascii.Error, UnicodeDecodeError, ValueError):
            pass
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("data"), str):
            try:
                data = json.loads(data["data"])
            except json.JSONDecodeError:
                continue
        if isinstance(data, dict) and ("SellerGstin" in data or "Irn" in data):
            return data
    return None


def _qr_money(value: Any) -> str | None:
    if value is None:
        return None
    amount = n.parse_money(str(value))
    return None if amount is None else str(amount)


def _money(value: Any) -> str:
    return str(n.parse_money(str(value)))


def repair_gstin(raw: str) -> str | None:
    """OCR fixes by position (digits where digits belong, letters where letters belong).

    Only returned if the result passes the GSTIN check digit, so a guess is never kept.
    """
    chars = list(raw.replace(" ", "").replace("-", "").upper())
    if len(chars) != 15:
        return None
    for i in DIGIT_POSITIONS:
        chars[i] = chars[i].translate(TO_DIGIT)
    for i in LETTER_POSITIONS:
        chars[i] = chars[i].translate(TO_LETTER)
    if chars[13] == "2":
        chars[13] = "Z"
    fixed = "".join(chars)
    return fixed if not gstin_problem(fixed) else None


def _gstins_in(content: str) -> list[tuple[int, int, str, bool]]:
    """(offset, length, GSTIN, repaired?) for every GSTIN in the text, in reading order."""
    found = {m.start(): (m.start(), len(m.group(0)), m.group(0), False)
             for m in GSTIN_IN_TEXT.finditer(content)}  # fmt: skip
    for m in GSTIN_NOISY.finditer(content):
        if any(start <= m.start() < start + length for start, length, *_ in found.values()):
            continue
        fixed = repair_gstin(m.group(0))
        if fixed:
            found[m.start()] = (m.start(), len(m.group(0)), fixed, fixed != m.group(0))
    return [found[k] for k in sorted(found)]


def _table_page(table: Json) -> int:
    regions = table.get("boundingRegions") or []
    if regions:
        return int(regions[0].get("pageNumber", 1))
    for cell in table.get("cells") or []:
        for region in cell.get("boundingRegions") or []:
            return int(region.get("pageNumber", 1))
    return 1


# ------------------------------------------------------------------ tables


def _rows(table: Json) -> dict[int, list[Json]]:
    rows: dict[int, list[Json]] = {}
    for cell in table.get("cells") or []:
        rows.setdefault(int(cell.get("rowIndex", 0)), []).append(cell)
    return rows


def _columns(rows: dict[int, list[Json]]) -> tuple[dict[int, str], set[int]]:
    """Which of our line fields each column holds, from the header row(s)."""
    header_rows = {
        index for index, cells in rows.items()
        if any(c.get("kind") == "columnHeader" for c in cells)
    }  # fmt: skip
    if not header_rows and rows:
        header_rows = {min(rows)}
    headers: dict[int, str] = {}
    for index in sorted(header_rows):
        for cell in rows[index]:
            span = int(cell.get("columnSpan", 1))
            for col in range(
                int(cell.get("columnIndex", 0)), int(cell.get("columnIndex", 0)) + span
            ):
                headers[col] = f"{headers.get(col, '')} {_text(cell.get('content')) or ''}".strip()
    columns: dict[int, str] = {}
    for col in sorted(headers):
        name = column_field_for(headers[col])
        if name and name not in columns.values():
            columns[col] = name
    return columns, header_rows


def _is_item_table(columns: dict[int, str]) -> bool:
    found = set(columns.values())
    return bool(found & {"description", "hsn_sac_code"}) and bool(
        found & {"qty", "unit_price", "line_total", "taxable_amount"}
    )


# ------------------------------------------------------------------ entry points


def interpret(result: Json) -> ExtractedInvoice:
    """Azure Layout result (JSON) -> ExtractedInvoice, the same shape the fake returns."""
    return _Interpreter(result).run()


def main(argv: list[str]) -> int:
    """Prints what we'd read from a result saved from Studio (Result tab -> Download)."""
    if len(argv) != 2:
        print("usage: python -m app.ai.interpret result.json")
        return 2
    with open(argv[1], encoding="utf-8") as f:
        inv = interpret(json.load(f))
    print(f"kind: {inv.document_kind}   overall confidence: {inv.confidence:.2f}")
    for name, fld in inv.fields.items():
        print(f"  {name:<16} {fld.value!s:<40} {fld.confidence:.2f}  page {fld.page} box {fld.box}")
    for i, line in enumerate(inv.lines, 1):
        print(f"  line {i}: " + " | ".join(f"{k}={v.value}" for k, v in line.fields.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))


# ------------------------------------------------------------------ handwriting (B4)

HANDWRITTEN_SHARE = 0.3  # this much of the text handwritten -> a handwritten bill


def handwritten_share(result: dict[str, Any]) -> float:
    """Share of the text Azure marked as handwritten (styles[].isHandwritten)."""
    total = len(result.get("content") or "")
    if not total:
        return 0.0
    written = 0
    for style in result.get("styles") or []:
        if style.get("isHandwritten"):
            written += sum(int(span.get("length") or 0) for span in style.get("spans") or [])
    return min(written / total, 1.0)
