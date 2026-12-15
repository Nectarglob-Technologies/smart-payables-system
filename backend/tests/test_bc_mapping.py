"""BC records -> table rows (no database, no HTTP)."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.integrations.bc.base import BcEntity
from app.integrations.bc.fake import FakeBcClient
from app.services.bc_sync import mapping

KEY = b"test-key"
VENDOR = {
    "id": "6a1e8a52-6a5f-4d1e-9a52-1b7e4f0c2d11",
    "number": "SP-V001",
    "displayName": "Apex Steel Supplies",
    "panNo": "AAACA5678M",
    "gstRegistrationNo": "24AAACA5678M1ZD",
    "email": "a@example.com",
    "phoneNumber": "",
    "blocked": " ",
    "lastModifiedDateTime": "2026-12-01T09:01:00.12Z",
}


@pytest.mark.parametrize(
    "gstin",
    ["24AAACA5678M1ZD", "27AABCS1234K1ZG", "29AABCS1234K1ZC", "27AADCP4321Q1Z3", "29AAFCB8765R1ZL"],
)
def test_test_data_gstins_are_valid(gstin: str) -> None:
    assert mapping.gstin_problem(gstin) is None


def test_gstin_with_wrong_check_digit_is_rejected() -> None:
    assert mapping.gstin_problem("24AAACA5678M1Z9") == "wrong check digit"
    assert mapping.gstin_problem("24AAACA5678M") == "not a valid GSTIN format"


def test_map_vendor() -> None:
    row, warnings = mapping.map_vendor(VENDOR)
    assert warnings == []
    assert row is not None
    assert row["erp_no"] == "SP-V001"
    assert row["gstin"] == "24AAACA5678M1ZD"
    assert row["gstin_state"] == "24"
    assert row["pan"] == "AAACA5678M"
    assert row["phone_on_file"] is None
    assert row["is_blocked"] is False
    assert row["erp_modified_at"] == datetime(2026, 12, 1, 9, 1, 0, 120000, tzinfo=UTC)


def test_vendor_with_bad_gstin_is_kept_without_gstin() -> None:
    row, warnings = mapping.map_vendor({**VENDOR, "gstRegistrationNo": "24AAACA5678M1Z9"})
    assert row is not None and row["gstin"] is None
    assert "wrong check digit" in warnings[0]


def test_vendor_gstin_must_contain_pan() -> None:
    _, warnings = mapping.map_vendor({**VENDOR, "panNo": "AADCP4321Q"})
    assert any("doesn't contain PAN" in w for w in warnings)


def test_vendor_blocked_options() -> None:
    for value, expected in [(" ", False), ("", False), ("Payment", True), ("All", True)]:
        row, _ = mapping.map_vendor({**VENDOR, "blocked": value})
        assert row is not None and row["is_blocked"] is expected


def test_bank_fingerprint_hides_the_number() -> None:
    record = {"id": VENDOR["id"], "vendorNumber": "SP-V001", "code": "MAIN",
              "bankAccountNo": "5010 0012 3490 87", "ifscCode": "SPTB0000101"}  # fmt: skip
    row, warnings = mapping.map_vendor_bank_account(record, KEY)
    assert warnings == [] and row is not None
    assert row["account_last4"] == "9087"
    assert "50100012349087" not in str(row)
    # Spaces don't change the fingerprint; another key does.
    same, _ = mapping.map_vendor_bank_account({**record, "bankAccountNo": "50100012349087"}, KEY)
    other_key, _ = mapping.map_vendor_bank_account(record, b"other-key")
    assert same is not None and other_key is not None
    assert same["account_hash"] == row["account_hash"] != other_key["account_hash"]


def test_bank_account_with_bad_ifsc_is_skipped() -> None:
    record = {"id": VENDOR["id"], "vendorNumber": "SP-V001", "code": "MAIN",
              "bankAccountNo": "123456", "ifscCode": "BAD"}  # fmt: skip
    row, warnings = mapping.map_vendor_bank_account(record, KEY)
    assert row is None and "IFSC" in warnings[0]


def test_purchase_order_and_line() -> None:
    order, _ = mapping.map_purchase_order(
        {
            "id": VENDOR["id"],
            "number": "PO-1001",
            "vendorNumber": "SP-V001",
            "orderDate": "2026-11-01",
            "status": "Pending Approval",
            "currencyCode": "",
            "amountExcludingTax": Decimal("120000"),
        }  # fmt: skip
    )
    assert order is not None
    assert (order["status"], order["currency"], order["order_date"]) == (
        "pending_approval",
        "INR",
        date(2026, 11, 1),
    )
    line, _ = mapping.map_purchase_order_line(
        {
            "documentNumber": "PO-1001",
            "lineNo": 10000,
            "lineType": "Item",
            "itemNumber": "SP-ROD12",
            "quantity": 1000.0,
            "quantityReceived": "600",
            "directUnitCost": 60.1,
        }  # fmt: skip
    )
    assert line is not None
    assert line["qty_ordered"] == Decimal("1000.0")
    assert line["unit_cost"] == Decimal("60.1")  # a float goes through str(): no 60.0999…
    assert line["qty_invoiced"] == Decimal(0)


def test_comment_lines_are_ignored() -> None:
    row, warnings = mapping.map_purchase_order_line({"documentNumber": "PO-1", "lineType": " "})
    assert row is None and warnings == []


def test_bc_empty_dates_become_none() -> None:
    assert mapping.bc_date("0001-01-01") is None
    assert mapping.bc_datetime("0001-01-01T00:00:00Z") is None


def test_every_fake_record_maps_without_warnings() -> None:
    fake = FakeBcClient()
    mappers = {
        BcEntity.COMPANY_GST_REGISTRATIONS: mapping.map_company_gst_registration,
        BcEntity.VENDORS: mapping.map_vendor,
        BcEntity.VENDOR_BANK_ACCOUNTS: lambda r: mapping.map_vendor_bank_account(r, KEY),
        BcEntity.ITEMS: mapping.map_item,
        BcEntity.PURCHASE_ORDERS: mapping.map_purchase_order,
        BcEntity.PURCHASE_ORDER_LINES: mapping.map_purchase_order_line,
        BcEntity.PURCHASE_RECEIPTS: mapping.map_purchase_receipt,
        BcEntity.PURCHASE_RECEIPT_LINES: mapping.map_purchase_receipt_line,
    }
    for entity, mapper in mappers.items():
        for record in fake.fetch(entity):
            row, warnings = mapper(record)
            assert row is not None, (entity, record)
            assert warnings == [], (entity, warnings)


def test_odata_encoded_option_names_are_decoded() -> None:
    assert mapping.text("Pending_x0020_Approval") == "Pending Approval"
    assert mapping.text("G_x002F_L_x0020_Account") == "G/L Account"
    row, _ = mapping.map_vendor({**VENDOR, "blocked": "_x0020_"})
    assert row is not None and row["is_blocked"] is False
    line, _ = mapping.map_purchase_order_line(
        {"documentNumber": "PO-1", "lineNo": 10000, "lineType": "G_x002F_L_x0020_Account"}
    )
    assert line is not None and line["line_type"] == "gl_account"


def test_order_and_receipt_lines_carry_location_and_dimensions() -> None:
    """B0: Division/Location come from BC's order and receipt lines."""
    fake = FakeBcClient()
    po_line = next(iter(fake.fetch(BcEntity.PURCHASE_ORDER_LINES)))
    row, _ = mapping.map_purchase_order_line(po_line)
    assert row is not None
    assert (row["location_code"], row["dimension_1_code"], row["dimension_2_code"]) == (
        "PUNE",
        "AUTO",
        None,
    )
    receipt_line = next(iter(fake.fetch(BcEntity.PURCHASE_RECEIPT_LINES)))
    row, _ = mapping.map_purchase_receipt_line(receipt_line)
    assert row is not None and row["location_code"] == "PUNE"
