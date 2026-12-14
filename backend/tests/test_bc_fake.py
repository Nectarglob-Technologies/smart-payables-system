"""The fake BC holds the documented scenarios and behaves like BC for delta reads."""

from decimal import Decimal

from app.integrations.bc.base import BcEntity
from app.integrations.bc.contract import missing_fields
from app.integrations.bc.fake import FakeBcClient


def test_counts_match_docs() -> None:
    fake = FakeBcClient()
    counts = {e: len(list(fake.fetch(e))) for e in BcEntity}
    assert counts == {
        BcEntity.COMPANY_GST_REGISTRATIONS: 2,
        BcEntity.VENDORS: 3,
        BcEntity.VENDOR_BANK_ACCOUNTS: 3,
        BcEntity.ITEMS: 4,
        BcEntity.PURCHASE_ORDERS: 4,
        BcEntity.PURCHASE_ORDER_LINES: 5,
        BcEntity.PURCHASE_RECEIPTS: 4,
        BcEntity.PURCHASE_RECEIPT_LINES: 5,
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
