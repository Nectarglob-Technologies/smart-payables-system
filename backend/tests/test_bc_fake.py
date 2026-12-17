"""The fake BC holds the documented scenarios and behaves like BC for delta reads."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.integrations.bc.base import BcEntity
from app.integrations.bc.contract import missing_fields
from app.integrations.bc.fake import FakeBcClient


def test_counts_match_docs() -> None:
    fake = FakeBcClient()
    counts = {e: len(list(fake.fetch(e))) for e in BcEntity}
    assert counts == {
        BcEntity.COMPANY_GST_REGISTRATIONS: 2,
        BcEntity.VENDORS: 7,  # + import supplier, transporter (B4)
        BcEntity.VENDOR_BANK_ACCOUNTS: 6,
        BcEntity.ITEMS: 7,
        BcEntity.ITEM_UNITS_OF_MEASURE: 10,  # each item's base unit + MT, BOX, BOX (B2)
        BcEntity.LOCATIONS: 2,  # PUNE, BLR (B3)
        BcEntity.PURCHASE_ORDERS: 13,  # + PO-1011..1013 (B4)
        BcEntity.PURCHASE_ORDER_LINES: 15,
        BcEntity.PURCHASE_RECEIPTS: 13,
        BcEntity.PURCHASE_RECEIPT_LINES: 15,
        BcEntity.POSTED_PURCHASE_INVOICES: 0,  # until something is posted (A7/A8)
        BcEntity.OPEN_PURCHASE_INVOICES: 0,
    }


def test_scenario_a_receipts_add_up_to_received_quantities() -> None:
    fake = FakeBcClient()
    po_lines = {
        r["lineNo"]: r
        for r in fake.fetch(BcEntity.PURCHASE_ORDER_LINES)
        if r["documentNumber"] == "PO-1001"
    }
    received: dict[int, Decimal] = {}
    for r in fake.fetch(BcEntity.PURCHASE_RECEIPT_LINES):
        if r["orderNumber"] == "PO-1001":
            received[r["orderLineNo"]] = received.get(r["orderLineNo"], Decimal(0)) + r["quantity"]
    assert received == {10000: Decimal(1000), 20000: Decimal(40)}  # rod in 2 GRNs, 10 plates short
    for line_no, qty in received.items():
        assert po_lines[line_no]["quantityReceived"] == qty


def test_delta_returns_only_changes() -> None:
    fake = FakeBcClient()
    newest = max(r["lastModifiedDateTime"] for e in BcEntity for r in fake.fetch(e))
    assert list(fake.fetch(BcEntity.VENDORS, newest)) == []
    fake.update(BcEntity.VENDORS, ("SP-V001",), displayName="Apex Steel Ltd")
    changed = list(fake.fetch(BcEntity.VENDORS, newest))
    assert [r["displayName"] for r in changed] == ["Apex Steel Ltd"]


def test_records_are_copies() -> None:
    fake = FakeBcClient()
    first = next(fake.fetch(BcEntity.VENDORS))
    first["displayName"] = "changed by caller"
    assert next(fake.fetch(BcEntity.VENDORS))["displayName"] != "changed by caller"


def test_fake_follows_the_api_contract() -> None:
    fake = FakeBcClient()
    for entity in BcEntity:
        for record in fake.fetch(entity):
            assert missing_fields(entity, record) == [], (entity, record)


def test_scenario_e_has_a_freight_gl_line() -> None:
    fake = FakeBcClient()
    lines = [
        r for r in fake.fetch(BcEntity.PURCHASE_ORDER_LINES) if r["documentNumber"] == "PO-1005"
    ]
    gl = [r for r in lines if r["lineType"] == "G/L Account"]
    assert len(gl) == 1 and gl[0]["glAccountNumber"] == "50200" and gl[0]["itemNumber"] == ""


def test_scenario_g_is_already_fully_invoiced() -> None:
    fake = FakeBcClient()
    line = next(
        r for r in fake.fetch(BcEntity.PURCHASE_ORDER_LINES) if r["documentNumber"] == "PO-1007"
    )
    assert line["quantityInvoiced"] == line["quantityReceived"] == Decimal(500)


def test_every_receipt_line_points_at_a_real_order_line() -> None:
    fake = FakeBcClient()
    po_keys = {
        (r["documentNumber"], r["lineNo"]) for r in fake.fetch(BcEntity.PURCHASE_ORDER_LINES)
    }
    for r in fake.fetch(BcEntity.PURCHASE_RECEIPT_LINES):
        assert (r["orderNumber"], r["orderLineNo"]) in po_keys


def test_receive_is_saved_and_seen_by_a_delta_sync(tmp_path: Path) -> None:
    changes = tmp_path / "fake_bc_changes.json"
    before = FakeBcClient(changes_file=changes)
    cursor = max(r["lastModifiedDateTime"] for entity in BcEntity for r in before.fetch(entity))
    assert before.receive("PO-1004", Decimal(40)) == "GRN-9001"
    after = FakeBcClient(changes_file=changes)  # a later sync: reads the saved change
    new_receipts = list(after.fetch(BcEntity.PURCHASE_RECEIPTS, cursor))
    assert [r["number"] for r in new_receipts] == ["GRN-9001"]
    line = next(
        r
        for r in after.fetch(BcEntity.PURCHASE_ORDER_LINES, cursor)
        if r["documentNumber"] == "PO-1004"
    )
    assert line["quantityReceived"] == Decimal(40)
    with pytest.raises(ValueError, match="left to receive"):
        after.receive("PO-1004", Decimal(1))


def test_posting_is_idempotent_and_marks_receipts_invoiced(tmp_path: Path) -> None:
    from app.integrations.bc.base import BcPostingError

    changes = tmp_path / "fake_bc_changes.json"
    bc = FakeBcClient(changes_file=changes)
    payload = {"idempotency_key": "post:1", "vendor_no": "SP-V002", "vendor_invoice_no": "PF/26-27/1150",
               "lines": [{"receipt_no": "GRN-611", "receipt_line_no": 10000, "qty": "500"}]}  # fmt: skip
    first = bc.post_purchase_invoice(payload)
    assert bc.post_purchase_invoice(payload) == first  # same key: not posted twice
    later = FakeBcClient(changes_file=changes)
    line = next(
        r for r in later.fetch(BcEntity.PURCHASE_RECEIPT_LINES) if r["documentNumber"] == "GRN-611"
    )
    assert line["quantityInvoiced"] == Decimal(500)
    with pytest.raises(BcPostingError, match="left to invoice"):
        later.post_purchase_invoice(payload | {"idempotency_key": "post:2"})
    later.fail_next_postings(1)
    with pytest.raises(BcPostingError, match="on purpose"):
        later.create_credit_memo(
            {"idempotency_key": "cm:1", "applies_to_posted_no": first.posted_no}
        )
    assert (
        later.create_credit_memo(
            {"idempotency_key": "cm:1", "applies_to_posted_no": first.posted_no}
        ).posted_no
        == "PPCM-0001"
    )


def test_open_invoices_view_shows_only_unpaid_invoices(tmp_path: Path) -> None:
    """B0: openPurchaseInvoices lists posted invoices with something still owed."""
    changes = tmp_path / "changes.json"
    fake = FakeBcClient(changes_file=changes)
    fake.post_purchase_invoice(
        {
            "idempotency_key": "post_purchase_invoice:test",
            "vendor_no": "SP-V004",
            "vendor_invoice_no": "SPI/TEST",
            "total": "1000.00",
            "lines": [],
        }
    )
    fake = FakeBcClient(changes_file=changes)
    assert [r["vendorInvoiceNo"] for r in fake.fetch(BcEntity.OPEN_PURCHASE_INVOICES)] == [
        "SPI/TEST"
    ]
    fake.pay("SPI/TEST")
    assert list(FakeBcClient(changes_file=changes).fetch(BcEntity.OPEN_PURCHASE_INVOICES)) == []
