"""Turns BC records into row values for the pay tables. Pure Python: no database, no HTTP.

Every map_* function returns (row, warnings). row is None when the record can't be stored
(the warnings say why); the sync then skips it and reports the warnings in sync_run.
The checks mirror the database rules (pay.gstin, pay.pan, pay.ifsc), so a bad value from
BC becomes a warning instead of failing the whole sync.
"""

import hashlib
import hmac
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.integrations.bc.base import BcRecord

Row = dict[str, Any]
Mapped = tuple[Row | None, list[str]]

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

PO_STATUS = {"open": "open", "released": "released", "pending approval": "pending_approval"}
LINE_TYPE = {
    "item": "item",
    "g/l account": "gl_account",
    "fixed asset": "fixed_asset",
    "charge (item)": "charge",
    "resource": "resource",
}


# ---------------------------------------------------------------- value helpers


ODATA_ESCAPE_RE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def text(value: Any, max_len: int | None = None) -> str:
    """Trimmed text. Decodes OData's escapes in option names: 'Pending_x0020_Approval' ->
    'Pending Approval', '_x0020_' (BC's blank option) -> ''."""
    raw = "" if value is None else str(value)
    result = ODATA_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), raw).strip()
    return result[:max_len] if max_len else result


def optional_text(value: Any) -> str | None:
    return text(value) or None


def decimal(value: Any) -> Decimal:
    """BC numbers as Decimal. A float is converted through str() so 0.1 stays 0.1."""
    if value is None or value == "":
        return Decimal(0)
    if isinstance(value, float):
        value = str(value)
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"Not a number: {value!r}") from exc


def bc_datetime(value: Any) -> datetime | None:
    """BC timestamps like '2026-12-03T10:15:30.123Z'; BC's empty date (year 1) becomes None."""
    if not value or str(value).startswith("0001-01-01"):
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def bc_date(value: Any) -> date | None:
    if not value or str(value).startswith("0001-01-01"):
        return None
    return date.fromisoformat(str(value)[:10])


def cursor_text(moment: datetime) -> str:
    """How a moment is stored in sync_cursor and sent back in BC's $filter."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def record_id(record: BcRecord) -> uuid.UUID:
    return uuid.UUID(str(record["id"]))


def is_blocked(value: Any) -> bool:
    """BC 'blocked' is a boolean (items) or an option text: ' ', 'Payment', 'All' (vendors)."""
    if isinstance(value, bool):
        return value
    return text(value) not in ("", "_blank_")


# ---------------------------------------------------------------- Indian identifiers


def gstin_check_char(first14: str) -> str:
    total = 0
    for index, char in enumerate(first14):
        product = GSTIN_CHARS.index(char) * (1 if index % 2 == 0 else 2)
        total += product // 36 + product % 36
    return GSTIN_CHARS[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    """None if the GSTIN is valid, else what's wrong with it."""
    if not GSTIN_RE.match(gstin):
        return "not a valid GSTIN format"
    if gstin_check_char(gstin[:14]) != gstin[14]:
        return "wrong check digit"
    return None


def bank_fingerprint(account_no: str, key: bytes) -> tuple[str, str]:
    """(salted SHA-256 fingerprint, last 4 characters). The full number is never stored."""
    normalized = re.sub(r"[^A-Za-z0-9]", "", account_no).upper()
    digest = hmac.new(key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest, normalized[-4:].rjust(4, "0")


# ---------------------------------------------------------------- entities


def map_company_gst_registration(record: BcRecord) -> Mapped:
    gstin = text(record.get("gstRegistrationNo")).upper()
    problem = gstin_problem(gstin)
    if problem:
        return None, [f"company GST registration {gstin!r} skipped: {problem}"]
    return {
        "gstin": gstin,
        "state_code": gstin[:2],
        "trade_name": optional_text(record.get("description")),
    }, []


def map_location(record: BcRecord, gst_states: dict[str, str]) -> Mapped:
    """B3: a BC location and its GST state: from its GSTIN, else from BC's state code via our
    GST registrations (MH -> 27). Empty when BC has neither (not India, or not set up)."""
    code = text(record.get("code")).upper()
    if not code:
        return None, []
    gstin = text(record.get("gstRegistrationNo")).upper() or None
    state = text(record.get("stateCode")).upper() or None
    gst_state = None
    if gstin and not gstin_problem(gstin):
        gst_state = gstin[:2]
    elif state:
        gst_state = gst_states.get(state)
    return {
        "code": code,
        "name": optional_text(record.get("name")),
        "state_code": state,
        "gst_state_code": gst_state,
        "gst_registration_no": gstin,
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_vendor(record: BcRecord) -> Mapped:
    warnings: list[str] = []
    number = text(record.get("number"))
    if not number:
        return None, ["vendor without a number skipped"]

    pan = text(record.get("panNo")).upper() or None
    if pan and not PAN_RE.match(pan):
        warnings.append(f"vendor {number}: PAN {pan!r} is not valid, stored empty")
        pan = None

    gstin = text(record.get("gstRegistrationNo")).upper() or None
    if gstin:
        problem = gstin_problem(gstin)
        if problem:
            warnings.append(f"vendor {number}: GSTIN {gstin!r} not stored ({problem})")
            gstin = None
        elif pan and gstin[2:12] != pan:
            warnings.append(f"vendor {number}: GSTIN {gstin} doesn't contain PAN {pan}")

    return {
        "erp_id": record_id(record),
        "erp_no": number,
        "gst_vendor_type": gst_vendor_type(record.get("gstVendorType"), gstin),
        "name": text(record.get("displayName")) or number,
        "pan": pan,
        "email": optional_text(record.get("email")),
        "phone_on_file": optional_text(record.get("phoneNumber")),
        "is_blocked": is_blocked(record.get("blocked")),
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
        **msme_fields(record),
        "gstin": gstin,
        "gstin_state": gstin[:2] if gstin else None,
    }, warnings


GST_VENDOR_TYPES = {
    "registered": "registered",
    "composite": "composite",
    "composition": "composite",
    "unregistered": "unregistered",
    "import": "import",
    "exempted": "exempted",
    "exempt": "exempted",
    "sez": "sez",
}


def gst_vendor_type(value: Any, gstin: str | None) -> str:
    """B4: BC's "GST Vendor Type"; blank (or unknown) = registered when the vendor has a
    GSTIN, else unregistered."""
    found = GST_VENDOR_TYPES.get(text(value).lower().replace(" ", ""))
    if found:
        return found
    return "registered" if gstin else "unregistered"


MSME_CATEGORIES = {"micro": "micro", "small": "small", "medium": "medium"}
MSME_ACTIVITIES = {
    "manufacturing": "manufacturing",
    "services": "services",
    "service": "services",
    "trading": "trading",
    "trader": "trading",
}


def msme_fields(record: BcRecord) -> dict[str, Any]:
    """MSME details (optional fields: absent in older connector versions = not MSME)."""
    category = MSME_CATEGORIES.get(text(record.get("msmeCategory")).lower(), "none")
    days = record.get("paymentTermsDays")
    return {
        "msme_category": category,
        "udyam_no": optional_text(record.get("udyamNo")) if category != "none" else None,
        "msme_activity": MSME_ACTIVITIES.get(text(record.get("msmeActivity")).lower())
        if category != "none"
        else None,
        "msme_written_agreement": bool(record.get("msmeWrittenAgreement")),
        "payment_terms_days": int(days) if days not in (None, "") else None,
        "e_invoice_applicable": bool(record.get("eInvoiceApplicable")),
    }


def map_posted_invoice(record: BcRecord) -> Mapped:
    """A posted purchase invoice and what's still unpaid (A8: payments for MSME)."""
    number = text(record.get("number"))
    if not number:
        return None, ["posted invoice without a number skipped"]
    total = decimal(record.get("amountIncludingTax"))
    remaining = decimal(record.get("remainingAmount"))
    paid = max(total - remaining, Decimal(0))
    status = "paid" if remaining <= 0 and total > 0 else "partially_paid" if paid > 0 else "unpaid"
    gst, tds = record.get("gstAmount"), record.get("tdsAmount")
    return {
        "posted_no": number,
        "amount_paid": paid,
        "payment_status": status,
        "last_paid_at": bc_date(record.get("lastPaymentDate")),
        # B6a (connector 1.4): the draft it was posted from (ours, if we created it) and BC's GST
        "pre_assigned_no": optional_text(record.get("preAssignedNo")),
        "gst_amount": decimal(gst) if gst not in (None, "") else None,
        "tds_amount": decimal(tds) if tds not in (None, "") else None,  # connector 1.5 (B6b)
    }, []


def map_vendor_bank_account(record: BcRecord, key: bytes) -> Mapped:
    vendor_no = text(record.get("vendorNumber"))
    code = text(record.get("code"))
    account_no = text(record.get("bankAccountNo"))
    ifsc = text(record.get("ifscCode")).upper()
    label = f"bank account {vendor_no}/{code}"
    if not account_no:
        return None, [f"{label} skipped: no account number"]
    if not IFSC_RE.match(ifsc):
        return None, [f"{label} skipped: IFSC {ifsc!r} is not valid"]
    fingerprint, last4 = bank_fingerprint(account_no, key)
    return {
        "vendor_no": vendor_no,
        "erp_id": record_id(record),
        "account_hash": fingerprint,
        "account_last4": last4,
        "ifsc": ifsc,
        "bank_name": optional_text(record.get("name")),
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_item(record: BcRecord) -> Mapped:
    number = text(record.get("number"))
    if not number:
        return None, ["item without a number skipped"]
    return {
        "erp_id": record_id(record),
        "erp_no": number,
        "description": text(record.get("displayName")) or number,
        "base_uom": text(record.get("baseUnitOfMeasure")),
        "hsn_sac_code": text(record.get("hsnSacCode"), 8) or None,
        "gst_group_code": optional_text(record.get("gstGroupCode")),
        "is_blocked": is_blocked(record.get("blocked")),
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_item_unit(record: BcRecord) -> Mapped:
    """B2: one unit of an item and how many base units it holds (MT = 1000 KG)."""
    item_no, code = text(record.get("itemNumber")), text(record.get("code")).upper()
    per_base = decimal(record.get("qtyPerUnitOfMeasure"))
    if not item_no or not code:
        return None, []
    if per_base <= 0:
        return None, [f"unit {code} of item {item_no} skipped: quantity per unit is {per_base}"]
    return {
        "item_no": item_no,
        "uom_code": code,
        "qty_per_base": per_base,
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_purchase_order(record: BcRecord) -> Mapped:
    number = text(record.get("number"))
    order_date = bc_date(record.get("orderDate"))
    if not number or order_date is None:
        return None, [f"purchase order {number!r} skipped: no number or order date"]
    status = PO_STATUS.get(text(record.get("status")).lower(), "open")
    return {
        "erp_id": record_id(record),
        "po_no": number,
        "vendor_no": text(record.get("vendorNumber")),
        "order_date": order_date,
        "status": status,
        "currency": text(record.get("currencyCode"))[:3].upper() or "INR",
        "amount_excl_tax": decimal(record.get("amountExcludingTax")),
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_purchase_order_line(record: BcRecord) -> Mapped:
    order_no = text(record.get("documentNumber"))
    line_no = int(record.get("lineNo") or 0)
    line_type = LINE_TYPE.get(text(record.get("lineType")).lower())
    if line_type is None:
        return None, []  # comment lines and other non-purchase lines are ignored silently
    return {
        "po_no": order_no,
        "erp_line_no": line_no,
        "line_type": line_type,
        "item_no": optional_text(record.get("itemNumber")),
        "gl_account_no": optional_text(record.get("glAccountNumber")),
        "description": text(record.get("description")) or f"{order_no} line {line_no}",
        "uom": optional_text(record.get("unitOfMeasure")),
        "qty_ordered": decimal(record.get("quantity")),
        "qty_received": decimal(record.get("quantityReceived")),
        "qty_invoiced": decimal(record.get("quantityInvoiced")),
        "unit_cost": decimal(record.get("directUnitCost")),
        "line_discount_pct": decimal(record.get("lineDiscountPercent")),
        "hsn_sac_code": text(record.get("hsnSacCode"), 8) or None,
        "gst_group_code": optional_text(record.get("gstGroupCode")),
        "expected_receipt_date": bc_date(record.get("expectedReceiptDate")),
        **dimensions(record),
    }, []


def map_purchase_receipt(record: BcRecord) -> Mapped:
    number = text(record.get("number"))
    posting_date = bc_date(record.get("postingDate"))
    if not number or posting_date is None:
        return None, [f"receipt {number!r} skipped: no number or posting date"]
    return {
        "erp_id": record_id(record),
        "receipt_no": number,
        "vendor_no": text(record.get("vendorNumber")),
        "po_no": optional_text(record.get("orderNumber")),
        "receipt_date": posting_date,
        "vendor_shipment_no": optional_text(record.get("vendorShipmentNo")),
        "erp_modified_at": bc_datetime(record.get("lastModifiedDateTime")),
    }, []


def map_purchase_receipt_line(record: BcRecord) -> Mapped:
    receipt_no = text(record.get("documentNumber"))
    line_no = int(record.get("lineNo") or 0)
    quantity = decimal(record.get("quantity"))
    if quantity == 0:
        return None, []  # description-only lines carry no quantity
    order_line = record.get("orderLineNo")
    return {
        "receipt_no": receipt_no,
        "erp_line_no": line_no,
        "po_no": optional_text(record.get("orderNumber")),
        "po_line_no": int(order_line) if order_line else None,
        "item_no": optional_text(record.get("itemNumber")),
        "description": text(record.get("description")) or f"{receipt_no} line {line_no}",
        "uom": optional_text(record.get("unitOfMeasure")),
        "qty_received": quantity,
        "qty_invoiced": decimal(record.get("quantityInvoiced")),
        "unit_cost": decimal(record.get("directUnitCost")),
        **dimensions(record),
    }, []


def dimensions(record: BcRecord) -> dict[str, str | None]:
    """BC location code and the two global dimensions of an order or receipt line (B0)."""
    return {
        "location_code": optional_text(record.get("locationCode")),
        "dimension_1_code": optional_text(record.get("shortcutDimension1Code")),
        "dimension_2_code": optional_text(record.get("shortcutDimension2Code")),
    }
