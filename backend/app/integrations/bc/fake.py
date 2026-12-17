"""Fake Business Central: the test scenarios from docs\\test_scenarios.md, no BC needed.

Same JSON shape as the real connector APIs. Tests can change records (update / add / remove);
each change gets a later lastModifiedDateTime, so delta syncs pick it up like in real BC.
"""

import copy
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.integrations.bc.base import BcEntity, BcPostingError, BcRecord, PostedDocument

_NAMESPACE = uuid.UUID("6f1d3c2a-5b8e-4a7d-9c3e-2a1b0c9d8e7f")
_START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

# Key field per entity, used to address records in update() / remove()
_KEYS: dict[BcEntity, tuple[str, ...]] = {
    BcEntity.COMPANY_GST_REGISTRATIONS: ("gstRegistrationNo",),
    BcEntity.VENDORS: ("number",),
    BcEntity.VENDOR_BANK_ACCOUNTS: ("vendorNumber", "code"),
    BcEntity.ITEMS: ("number",),
    BcEntity.ITEM_UNITS_OF_MEASURE: ("itemNumber", "code"),
    BcEntity.LOCATIONS: ("code",),
    BcEntity.PURCHASE_ORDERS: ("number",),
    BcEntity.PURCHASE_ORDER_LINES: ("documentNumber", "lineNo"),
    BcEntity.PURCHASE_RECEIPTS: ("number",),
    BcEntity.PURCHASE_RECEIPT_LINES: ("documentNumber", "lineNo"),
    BcEntity.POSTED_PURCHASE_INVOICES: ("number",),
    BcEntity.OPEN_PURCHASE_INVOICES: ("number",),
}

# Location and the two global dimensions on order/receipt lines (B0): Pune plant, Division AUTO.
_LINE_DIMENSIONS = {
    "locationCode": "PUNE",
    "shortcutDimension1Code": "AUTO",
    "shortcutDimension2Code": "",
}


def _d(value: str) -> Decimal:
    return Decimal(value)


# ---------------------------------------------------------------- the scenario data

# B3: our locations and the GST registration each one uses (place-of-supply check)
LOCATIONS = [
    ("PUNE", "Pune plant", "MH", "27AABCS1234K1ZG"),
    ("BLR", "Bengaluru office", "KA", "29AABCS1234K1ZC"),
]
# Orders delivered somewhere else than Pune: D's IT support is for the Bengaluru office
ORDER_LOCATION = {"PO-1004": "BLR"}

COMPANY_GSTINS = [("27AABCS1234K1ZG", "MH", "Pune (main)"), ("29AABCS1234K1ZC", "KA", "Bengaluru")]

# number, name, state, PAN, GSTIN, email
VENDORS = [
    (
        "SP-V001",
        "Apex Steel Supplies",
        "GJ",
        "AAACA5678M",
        "24AAACA5678M1ZD",
        "accounts@apexsteel.example",
    ),
    (
        "SP-V002",
        "Pune Fasteners Pvt Ltd",
        "MH",
        "AADCP4321Q",
        "27AADCP4321Q1Z3",
        "billing@punefasteners.example",
    ),
    (
        "SP-V003",
        "Bright IT Services Pvt Ltd",
        "KA",
        "AAFCB8765R",
        "29AAFCB8765R1ZL",
        "finance@brightit.example",
    ),
    (
        "SP-V004",
        "Shree Packaging Industries",
        "GJ",
        "AAKCS1357P",
        "24AAKCS1357P1ZV",
        "sales@shreepack.example",
    ),
    (
        "SP-V005",
        "Deccan Traders",
        "MH",
        "AAHFD2468L",
        "27AAHFD2468L1Z3",
        "accounts@deccantraders.example",
    ),
    # B4: a foreign supplier (no PAN, no GSTIN; billed in USD) and a goods transport agency
    # whose freight is under reverse charge
    ("SP-V006", "Hamburg Precision Tools GmbH", "", "", "", "export@hpt.example"),
    (
        "SP-V007",
        "Shree Ganesh Roadlines",
        "MH",
        "AAKFS7788N",
        "27AAKFS7788N1Z0",
        "office@ganeshroadlines.example",
    ),
]
# B4: BC's "GST Vendor Type" (blank = Registered)
VENDOR_GST_TYPES = {"SP-V006": "Import"}

# MSME details (A8): category, Udyam no., activity, written payment agreement, payment days.
# Shree Packaging: micro manufacturer (covered); Bright IT: small service provider (covered);
# Deccan Traders: micro, but a trader (not covered by the MSME payment rule).
VENDOR_MSME = {
    "SP-V003": ("Small", "UDYAM-KA-03-0067890", "Services", True, 30),
    "SP-V004": ("Micro", "UDYAM-GJ-01-0012345", "Manufacturing", True, 30),
    "SP-V005": ("Micro", "UDYAM-MH-26-0011122", "Trading", True, 45),
}
PAYMENT_TERMS = {"SP-V001": 60, "SP-V002": 30}

# vendor, bank name, account number, IFSC ("SPTB" = Smart Payables Test Bank: not a real bank)
BANK_ACCOUNTS = [
    ("SP-V001", "Apex Steel - Test Bank", "50100012349087", "SPTB0000101"),
    ("SP-V002", "Pune Fasteners - Test Bank", "000405012345", "SPTB0000202"),
    ("SP-V003", "Bright IT - Test Bank", "30123456789", "SPTB0000303"),
    ("SP-V004", "Shree Packaging - Test Bank", "20987654321100", "SPTB0000404"),
    ("SP-V005", "Deccan Traders - Test Bank", "112233445566", "SPTB0000505"),
    ("SP-V007", "Shree Ganesh Roadlines - Test Bank", "667788990011", "SPTB0000707"),
]

# B2: other units an item is bought in (item, unit, base units in it): rod by the tonne,
# bolts and nuts by the box of 100
ITEM_UNITS = [
    ("SP-ROD12", "MT", 1000),
    ("SP-BOLT10", "BOX", 100),
    ("SP-NUT10", "BOX", 100),
]

# number, description, unit, type, HSN/SAC, GST group
ITEMS = [
    ("SP-ROD12", "MS steel rod 12mm", "KG", "Inventory", "7214", "SP-G18"),
    ("SP-PLATE5", "Steel plate 5mm", "PCS", "Inventory", "7208", "SP-G18"),
    ("SP-BOLT10", "Hex bolt M10", "PCS", "Inventory", "7318", "SP-G18"),
    ("SP-NUT10", "Hex nut M10", "PCS", "Inventory", "7318", "SP-G18"),
    (
        "SP-CARTON",
        "Corrugated carton 5-ply",
        "PCS",
        "Inventory",
        "481910",
        "SP-G5",
    ),  # 5% since 22-09-2025
    ("SP-ITSUP", "IT support services", "HOUR", "Service", "998313", "SP-S18"),
    ("SP-MILL10", "Carbide end mill 10mm", "PCS", "Inventory", "820770", "SP-G18"),  # B4
]


@dataclass(frozen=True)
class Line:
    item: str = ""  # item number, or "" for a G/L account line
    qty: str = "0"
    received: str = "0"
    cost: str = "0"
    invoiced: str = "0"
    gl_account: str = ""  # for G/L lines
    description: str = ""  # for G/L lines
    hsn: str = ""  # for G/L lines


# number, vendor, scenario tag, order date, lines
ORDERS: list[tuple[str, str, str, str, list[Line]]] = [
    (
        "PO-1001",
        "SP-V001",
        "A",
        "2026-11-01",
        [Line("SP-ROD12", "1000", "1000", "60"), Line("SP-PLATE5", "50", "40", "1200")],
    ),
    ("PO-1002", "SP-V002", "B", "2026-11-02", [Line("SP-BOLT10", "500", "500", "12")]),
    ("PO-1003", "SP-V002", "C", "2026-11-03", [Line("SP-BOLT10", "300", "300", "12")]),
    ("PO-1004", "SP-V003", "D", "2026-11-04", [Line("SP-ITSUP", "40", "0", "1500")]),
    (
        "PO-1005",
        "SP-V001",
        "E",
        "2026-11-05",
        [
            Line("SP-ROD12", "200", "200", "60"),
            Line(
                gl_account="50200",
                qty="1",
                received="1",
                cost="2500",
                description="Freight charges",
                hsn="996511",
            ),
        ],
    ),
    ("PO-1006", "SP-V002", "F", "2026-11-06", [Line("SP-BOLT10", "1000", "1000", "12")]),
    (
        "PO-1007",
        "SP-V002",
        "G",
        "2026-11-07",
        [Line("SP-NUT10", "500", "500", "5", invoiced="500")],
    ),
    ("PO-1008", "SP-V004", "H", "2026-11-08", [Line("SP-CARTON", "2000", "2000", "18")]),
    ("PO-1009", "SP-V005", "I", "2026-11-09", [Line("SP-PLATE5", "20", "20", "1150")]),
    (
        "PO-1010",
        "SP-V001",
        "J",
        "2026-11-10",
        [Line("SP-ROD12", "15000", "15000", "62")],
    ),  # X-BIG: over 10 lakh
    # B4: imported end mills (in USD), road freight under reverse charge, cartons (handwritten)
    ("PO-1011", "SP-V006", "K", "2026-11-11", [Line("SP-MILL10", "50", "50", "42")]),
    (
        "PO-1012",
        "SP-V007",
        "L",
        "2026-11-12",
        [
            Line(
                gl_account="50200",
                qty="1",
                received="1",
                cost="8000",
                description="Road freight Pune - Mumbai",
                hsn="996511",
            )
        ],
    ),
    ("PO-1013", "SP-V004", "M", "2026-11-13", [Line("SP-CARTON", "500", "500", "18")]),
]
# B4: orders not in rupees
ORDER_CURRENCY = {"PO-1011": "USD"}

# receipt number, order, delivery challan, posting date, [(order line no, qty, qty invoiced)]
RECEIPTS: list[tuple[str, str, str, str, list[tuple[int, str, str]]]] = [
    ("GRN-501", "PO-1001", "DC-501", "2026-11-08", [(10000, "600", "0"), (20000, "40", "0")]),
    ("GRN-502", "PO-1001", "DC-502", "2026-11-10", [(10000, "400", "0")]),
    ("GRN-611", "PO-1002", "DC-611", "2026-11-09", [(10000, "500", "0")]),
    ("GRN-612", "PO-1003", "DC-612", "2026-11-11", [(10000, "300", "0")]),
    ("GRN-801", "PO-1005", "DC-801", "2026-11-12", [(10000, "200", "0"), (20000, "1", "0")]),
    ("GRN-802", "PO-1006", "DC-802", "2026-11-13", [(10000, "1000", "0")]),
    ("GRN-803", "PO-1007", "DC-803", "2026-11-14", [(10000, "500", "500")]),
    ("GRN-804", "PO-1008", "DC-804", "2026-11-15", [(10000, "2000", "0")]),
    ("GRN-805", "PO-1009", "DC-805", "2026-11-16", [(10000, "20", "0")]),
    ("GRN-806", "PO-1010", "DC-806", "2026-11-17", [(10000, "15000", "0")]),
    ("GRN-807", "PO-1011", "BOE-4471901", "2026-11-20", [(10000, "50", "0")]),
    ("GRN-808", "PO-1012", "LR-4471", "2026-11-20", [(10000, "1", "0")]),
    ("GRN-809", "PO-1013", "DC-809", "2026-11-21", [(10000, "500", "0")]),
]


class FakeBcClient:
    def __init__(self, changes_file: Path | None = None) -> None:
        self._clock = _START
        self._data: dict[BcEntity, list[BcRecord]] = {entity: [] for entity in BcEntity}
        self._load_scenarios()
        self.changes_file = changes_file
        if changes_file is not None and changes_file.exists():
            saved = json.loads(changes_file.read_text(encoding="utf-8"))
            for change in saved.get("receipts", []):
                self._apply_receipt(change)
            for posted in saved.get("posted_invoices", []):
                self._apply_invoiced(posted["lines"])
                self._add_posted_invoice(posted)
            for payment in saved.get("payments", []):
                self._apply_payment(payment)

    # ------------------------------------------------------------------ BcClient

    def local_currency(self) -> str:
        return "INR"

    def describe(self) -> str:
        return "fake (built-in test data)"

    def fetch(self, entity: BcEntity, modified_since: str | None = None) -> Iterator[BcRecord]:
        if entity == BcEntity.OPEN_PURCHASE_INVOICES:  # a filtered view, always read in full
            for record in self._data[BcEntity.POSTED_PURCHASE_INVOICES]:
                if not record["closed"]:
                    yield copy.deepcopy(record)
            return
        since = _parse(modified_since) if modified_since else None
        for record in self._data[entity]:
            if since is None or _parse(record["lastModifiedDateTime"]) > since:
                yield copy.deepcopy(record)

    # ------------------------------------------------------------------ test helpers

    def update(self, entity: BcEntity, key: tuple[Any, ...], **changes: Any) -> None:
        """Changes a record, as a user would in BC, e.g.
        update(BcEntity.VENDORS, ("SP-V001",), displayName="Apex Steel Ltd")."""
        record = self._find(entity, key)
        record.update(changes)
        record["lastModifiedDateTime"] = self._tick()

    def add(self, entity: BcEntity, record: BcRecord) -> None:
        key = tuple(record[k] for k in _KEYS[entity])
        record.setdefault("id", str(uuid.uuid5(_NAMESPACE, f"{entity}:{key}")))
        record["lastModifiedDateTime"] = self._tick()
        self._data[entity].append(record)

    def remove(self, entity: BcEntity, key: tuple[Any, ...]) -> None:
        self._data[entity].remove(self._find(entity, key))

    # ------------------------------------------------------------------ saved changes

    def receive(
        self, order_no: str, qty: Decimal, line_no: int = 10000, on: date | None = None
    ) -> str:
        """Pretends stores posted a goods receipt in BC (scripts\\fake_bc.ps1 receive).
        Saved to the changes file, so every later sync sees it. Returns the receipt number."""
        if self.changes_file is None:
            raise RuntimeError("No changes file: use get_bc_client(settings)")
        saved = (
            json.loads(self.changes_file.read_text(encoding="utf-8"))
            if self.changes_file.exists()
            else {}
        )
        receipts = saved.setdefault("receipts", [])
        change = {
            "number": f"GRN-9{len(receipts) + 1:03d}",
            "order": order_no,
            "line": line_no,
            "qty": str(qty),
            "date": (on or date.today()).isoformat(),
        }
        self._apply_receipt(change)  # checks the order and line exist before saving
        receipts.append(change)
        self.changes_file.parent.mkdir(parents=True, exist_ok=True)
        self.changes_file.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        return str(change["number"])

    # ------------------------------------------------------------------ BcWriter (A7)

    def post_purchase_invoice(self, payload: dict[str, Any]) -> PostedDocument:
        """Creates and posts a purchase invoice. The receipt lines it names become invoiced,
        so the next sync shows them as invoiced in BC."""
        saved = self._saved()
        for done in saved.get("posted_invoices", []):
            if done["idempotency_key"] == payload["idempotency_key"]:
                return PostedDocument(done["document_no"], done["posted_no"])
        self._maybe_fail(saved)
        lines = [line for line in payload["lines"] if line.get("receipt_no")]
        self._apply_invoiced(lines)  # checks the quantities are still invoiceable
        number = len(saved.get("posted_invoices", [])) + 1
        record = {
            "idempotency_key": payload["idempotency_key"],
            "document_no": f"PI-{number:04d}",
            "posted_no": f"PPI-{number:04d}",
            "vendor_no": payload["vendor_no"],
            "vendor_invoice_no": payload["vendor_invoice_no"],
            "lines": lines,
        }
        record |= {
            "total": str(payload.get("total", "0")),
            "posting_date": date.today().isoformat(),
            "due_date": payload.get("due_date"),
            "payment_hold": bool(payload.get("payment_hold")),
        }
        saved.setdefault("posted_invoices", []).append(record)
        self._save(saved)
        self._add_posted_invoice(record)
        return PostedDocument(record["document_no"], record["posted_no"])

    def set_payment_hold(self, payload: dict[str, Any]) -> PostedDocument:
        """Payment hold on a posted invoice (BC's "On Hold" on the vendor ledger entry)."""
        saved = self._saved()
        self._maybe_fail(saved)
        for posted in saved.get("posted_invoices", []):
            if posted["posted_no"] == payload["posted_no"]:
                posted["payment_hold"] = bool(payload["hold"])
                self._save(saved)
                self.update(
                    BcEntity.POSTED_PURCHASE_INVOICES,
                    (posted["posted_no"],),
                    onHold="X" if posted["payment_hold"] else "",
                )
                return PostedDocument(posted["document_no"], posted["posted_no"])
        raise BcPostingError(f"Posted invoice {payload['posted_no']} not found in BC")

    def pay(
        self, vendor_invoice_no: str, amount: Decimal | None = None, on: date | None = None
    ) -> str:
        """Pretends a payment was made in BC (scripts\\fake_bc.ps1 pay). Returns the posted no."""
        saved = self._saved()
        posted = next(
            (
                p
                for p in saved.get("posted_invoices", [])
                if p["vendor_invoice_no"] == vendor_invoice_no
            ),
            None,
        )
        if posted is None:
            raise ValueError(f"No posted invoice {vendor_invoice_no} in the fake BC")
        if posted.get("payment_hold"):
            raise ValueError(f"{vendor_invoice_no} is on payment hold in BC")
        record = self._find(BcEntity.POSTED_PURCHASE_INVOICES, (posted["posted_no"],))
        left = record["remainingAmount"]
        payment = {
            "posted_no": posted["posted_no"],
            "amount": str(amount if amount is not None else left),
            "date": (on or date.today()).isoformat(),
        }
        if Decimal(payment["amount"]) <= 0 or Decimal(payment["amount"]) > left:
            raise ValueError(f"Amount must be between 0 and {left}")
        self._apply_payment(payment)
        saved.setdefault("payments", []).append(payment)
        self._save(saved)
        return str(posted["posted_no"])

    def _add_posted_invoice(self, posted: dict[str, Any]) -> None:
        total = Decimal(str(posted.get("total") or "0")) or _total_of_lines(posted)
        self.add(
            BcEntity.POSTED_PURCHASE_INVOICES,
            {
                "number": posted["posted_no"],
                "vendorNumber": posted.get("vendor_no"),
                "vendorInvoiceNo": posted["vendor_invoice_no"],
                "postingDate": posted.get("posting_date", ""),
                "amountIncludingTax": total,
                "remainingAmount": total,
                "closed": False,
                "lastPaymentDate": "",
                "onHold": "X" if posted.get("payment_hold") else "",
            },
        )

    def _apply_payment(self, payment: dict[str, Any]) -> None:
        record = self._find(BcEntity.POSTED_PURCHASE_INVOICES, (payment["posted_no"],))
        left = record["remainingAmount"] - Decimal(payment["amount"])
        self.update(
            BcEntity.POSTED_PURCHASE_INVOICES,
            (payment["posted_no"],),
            remainingAmount=left,
            closed=left <= 0,
            lastPaymentDate=payment["date"],
        )

    def create_credit_memo(self, payload: dict[str, Any]) -> PostedDocument:
        """Posts a purchase credit memo (our debit note) against a posted invoice."""
        saved = self._saved()
        for done in saved.get("credit_memos", []):
            if done["idempotency_key"] == payload["idempotency_key"]:
                return PostedDocument(done["document_no"], done["posted_no"])
        self._maybe_fail(saved)
        posted = {p["posted_no"] for p in saved.get("posted_invoices", [])}
        if payload.get("applies_to_posted_no") not in posted:
            raise BcPostingError(
                f"Posted invoice {payload.get('applies_to_posted_no')} not found in BC"
            )
        number = len(saved.get("credit_memos", [])) + 1
        record = {
            "idempotency_key": payload["idempotency_key"],
            "document_no": f"PCM-{number:04d}",
            "posted_no": f"PPCM-{number:04d}",
            "applies_to": payload["applies_to_posted_no"],
            "total": str(payload.get("total", "")),
        }
        saved.setdefault("credit_memos", []).append(record)
        self._save(saved)
        return PostedDocument(record["document_no"], record["posted_no"])

    def post_customs_duty(self, payload: dict[str, Any]) -> PostedDocument:
        """B6b: the customs duty of an import (a purchase invoice to the customs vendor)."""
        saved = self._saved()
        for done in saved.get("customs_invoices", []):
            if done["idempotency_key"] == payload["idempotency_key"]:
                return PostedDocument(done["document_no"], done["posted_no"])
        self._maybe_fail(saved)
        number = len(saved.get("customs_invoices", [])) + 1
        record = {
            "idempotency_key": payload["idempotency_key"],
            "document_no": f"PI-CD-{number:04d}",
            "posted_no": f"PPI-CD-{number:04d}",
            "boe_no": payload.get("boe_no"),
            "duty": str(payload.get("duty")),
        }
        saved.setdefault("customs_invoices", []).append(record)
        self._save(saved)
        return PostedDocument(record["document_no"], record["posted_no"])

    def fail_next_postings(self, count: int = 1) -> None:
        """Test helper (scripts\\fake_bc.ps1 fail-next-posting): the next postings fail."""
        saved = self._saved()
        saved["fail_next_postings"] = count
        self._save(saved)

    def _maybe_fail(self, saved: dict[str, Any]) -> None:
        if saved.get("fail_next_postings", 0) > 0:
            saved["fail_next_postings"] -= 1
            self._save(saved)
            raise BcPostingError("Fake BC: posting refused on purpose (fail-next-posting)")

    def _apply_invoiced(self, lines: list[dict[str, Any]]) -> None:
        for line in lines:
            qty = Decimal(str(line["qty"]))
            receipt_line = self._find(
                BcEntity.PURCHASE_RECEIPT_LINES, (line["receipt_no"], int(line["receipt_line_no"]))
            )
            left = receipt_line["quantity"] - receipt_line["quantityInvoiced"]
            if qty > left:
                raise BcPostingError(
                    f"Receipt {line['receipt_no']} line {line['receipt_line_no']}: only {left} left to invoice"
                )
        for line in lines:
            qty = Decimal(str(line["qty"]))
            key = (line["receipt_no"], int(line["receipt_line_no"]))
            receipt_line = self._find(BcEntity.PURCHASE_RECEIPT_LINES, key)
            self.update(
                BcEntity.PURCHASE_RECEIPT_LINES,
                key,
                quantityInvoiced=receipt_line["quantityInvoiced"] + qty,
            )
            po_key = (receipt_line["orderNumber"], int(receipt_line["orderLineNo"]))
            po_line = self._find(BcEntity.PURCHASE_ORDER_LINES, po_key)
            self.update(
                BcEntity.PURCHASE_ORDER_LINES,
                po_key,
                quantityInvoiced=po_line["quantityInvoiced"] + qty,
            )

    def _saved(self) -> dict[str, Any]:
        if self.changes_file is None:
            raise RuntimeError("No changes file: use get_bc_writer(settings)")
        if not self.changes_file.exists():
            return {}
        data: dict[str, Any] = json.loads(self.changes_file.read_text(encoding="utf-8"))
        return data

    def _save(self, saved: dict[str, Any]) -> None:
        if self.changes_file is None:
            raise RuntimeError("No changes file")
        self.changes_file.parent.mkdir(parents=True, exist_ok=True)
        self.changes_file.write_text(json.dumps(saved, indent=2), encoding="utf-8")

    def _apply_receipt(self, change: dict[str, Any]) -> None:
        order_no, line_no, qty = change["order"], int(change["line"]), Decimal(change["qty"])
        if qty <= 0:
            raise ValueError("Quantity must be more than 0")
        order = self._find(BcEntity.PURCHASE_ORDERS, (order_no,))
        po_line = self._find(BcEntity.PURCHASE_ORDER_LINES, (order_no, line_no))
        if po_line["quantityReceived"] + qty > po_line["quantity"]:
            raise ValueError(
                f"{order_no} line {line_no}: only {po_line['quantity'] - po_line['quantityReceived']} left to receive"
            )
        self.add(
            BcEntity.PURCHASE_RECEIPTS,
            {
                "number": change["number"],
                "vendorNumber": order["vendorNumber"],
                "orderNumber": order_no,
                "postingDate": change["date"],
                "vendorShipmentNo": f"DC-{change['number'][4:]}",
            },
        )
        self.add(
            BcEntity.PURCHASE_RECEIPT_LINES,
            {
                "documentNumber": change["number"],
                "lineNo": 10000,
                "orderNumber": order_no,
                "orderLineNo": line_no,
                "itemNumber": po_line["itemNumber"],
                "description": po_line["description"],
                "unitOfMeasure": po_line["unitOfMeasure"],
                "quantity": qty,
                "quantityInvoiced": Decimal(0),
                "directUnitCost": po_line["directUnitCost"],
                "locationCode": po_line["locationCode"],
                "shortcutDimension1Code": po_line["shortcutDimension1Code"],
                "shortcutDimension2Code": po_line["shortcutDimension2Code"],
            },
        )
        self.update(
            BcEntity.PURCHASE_ORDER_LINES,
            (order_no, line_no),
            quantityReceived=po_line["quantityReceived"] + qty,
        )

    def _find(self, entity: BcEntity, key: tuple[Any, ...]) -> BcRecord:
        for record in self._data[entity]:
            if tuple(record[k] for k in _KEYS[entity]) == key:
                return record
        raise KeyError(f"{entity} {key} not found")

    def _tick(self) -> str:
        self._clock += timedelta(minutes=1)
        return self._clock.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    # ------------------------------------------------------------------ loading

    def _load_scenarios(self) -> None:
        e = BcEntity
        for gstin, state, description in COMPANY_GSTINS:
            self.add(
                e.COMPANY_GST_REGISTRATIONS,
                {
                    "gstRegistrationNo": gstin,
                    "stateCode": state,
                    "gstStateCode": gstin[:2],
                    "description": description,
                },
            )
        for code, name, state, gstin in LOCATIONS:
            self.add(
                e.LOCATIONS,
                {"code": code, "name": name, "stateCode": state, "gstRegistrationNo": gstin},
            )
        for number, name, state, pan, gstin, email in VENDORS:
            category, udyam, activity, agreement, days = VENDOR_MSME.get(
                number, ("", "", "", False, PAYMENT_TERMS.get(number, 30))
            )
            self.add(
                e.VENDORS,
                {
                    "msmeCategory": category,
                    "udyamNo": udyam,
                    "msmeActivity": activity,
                    "msmeWrittenAgreement": agreement,
                    "paymentTermsDays": days,
                    "eInvoiceApplicable": False,  # none of the fake vendors (samples have no IRN)
                    "number": number,
                    "displayName": name,
                    "panNo": pan,
                    "gstRegistrationNo": gstin,
                    "gstVendorType": VENDOR_GST_TYPES.get(number, "Registered"),
                    "stateCode": state,
                    "email": email,
                    "phoneNumber": "+91 20 0000 0000",
                    "blocked": " ",
                },
            )
        for vendor, bank_name, account, ifsc in BANK_ACCOUNTS:
            self.add(
                e.VENDOR_BANK_ACCOUNTS,
                {
                    "vendorNumber": vendor,
                    "code": "MAIN",
                    "name": bank_name,
                    "bankAccountNo": account,
                    "ifscCode": ifsc,
                },
            )
        items = {}
        for number, description, uom, item_type, hsn, group in ITEMS:
            items[number] = {
                "number": number,
                "displayName": description,
                "type": item_type,
                "baseUnitOfMeasure": uom,
                "hsnSacCode": hsn,
                "gstGroupCode": group,
                "blocked": False,
            }
            self.add(e.ITEMS, items[number])
            self.add(e.ITEM_UNITS_OF_MEASURE,
                     {"itemNumber": number, "code": uom, "qtyPerUnitOfMeasure": 1})  # fmt: skip
        for number, code, per_base in ITEM_UNITS:
            self.add(e.ITEM_UNITS_OF_MEASURE,
                     {"itemNumber": number, "code": code, "qtyPerUnitOfMeasure": per_base})  # fmt: skip

        order_lines: dict[tuple[str, int], BcRecord] = {}
        for number, vendor, tag, order_date, lines in ORDERS:
            amount = sum((_d(line.qty) * _d(line.cost) for line in lines), Decimal(0))
            self.add(
                e.PURCHASE_ORDERS,
                {
                    "number": number,
                    "vendorNumber": vendor,
                    "vendorOrderNo": f"SP-TEST-{tag}",
                    "orderDate": order_date,
                    "status": "Released",
                    "currencyCode": ORDER_CURRENCY.get(number, ""),
                    "amountExcludingTax": amount,
                },
            )
            for index, line in enumerate(lines, start=1):
                item = items.get(line.item)
                record = {
                    "documentNumber": number,
                    "lineNo": 10000 * index,
                    "lineType": "Item" if item else "G/L Account",
                    "itemNumber": line.item,
                    "glAccountNumber": line.gl_account,
                    "description": item["displayName"] if item else line.description,
                    "unitOfMeasure": item["baseUnitOfMeasure"] if item else "",
                    "quantity": _d(line.qty),
                    "quantityReceived": _d(line.received),
                    "quantityInvoiced": _d(line.invoiced),
                    "directUnitCost": _d(line.cost),
                    "lineDiscountPercent": Decimal(0),
                    "hsnSacCode": item["hsnSacCode"] if item else line.hsn,
                    "gstGroupCode": item["gstGroupCode"] if item else "SP-S18",
                    "expectedReceiptDate": order_date,
                    **_LINE_DIMENSIONS,
                    "locationCode": ORDER_LOCATION.get(number, _LINE_DIMENSIONS["locationCode"]),
                }
                self.add(e.PURCHASE_ORDER_LINES, record)
                order_lines[(number, 10000 * index)] = record

        orders = {o[0]: o for o in ORDERS}
        for number, order_no, challan, posting_date, receipt_lines in RECEIPTS:
            self.add(
                e.PURCHASE_RECEIPTS,
                {
                    "number": number,
                    "vendorNumber": orders[order_no][1],
                    "orderNumber": order_no,
                    "postingDate": posting_date,
                    "vendorShipmentNo": challan,
                },
            )
            for index, (order_line_no, qty, invoiced) in enumerate(receipt_lines, start=1):
                po_line = order_lines[(order_no, order_line_no)]
                self.add(
                    e.PURCHASE_RECEIPT_LINES,
                    {
                        "documentNumber": number,
                        "lineNo": 10000 * index,
                        "orderNumber": order_no,
                        "orderLineNo": order_line_no,
                        "itemNumber": po_line["itemNumber"],
                        "description": po_line["description"],
                        "unitOfMeasure": po_line["unitOfMeasure"],
                        "quantity": _d(qty),
                        "quantityInvoiced": _d(invoiced),
                        "directUnitCost": po_line["directUnitCost"],
                        **_LINE_DIMENSIONS,
                        "locationCode": po_line["locationCode"],
                    },
                )


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _total_of_lines(posted: dict[str, Any]) -> Decimal:
    """Invoices posted before A8 didn't save their total: worked out from the lines."""
    total = Decimal(0)
    for line in posted.get("lines", []):
        net = Decimal(str(line.get("qty") or 0)) * Decimal(str(line.get("unit_cost") or 0))
        total += net * (1 + Decimal(str(line.get("gst_rate") or 0)) / 100)
    return total.quantize(Decimal("0.01"))
