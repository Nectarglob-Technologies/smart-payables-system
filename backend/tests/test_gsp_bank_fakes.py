"""The fake GST portal and fake bank verification answer for our test data."""

from app.integrations.bank.fake import FakeBankVerifier
from app.integrations.gsp.fake import FakeGstPortal


def test_gst_portal() -> None:
    portal = FakeGstPortal()
    assert portal.lookup("24AAACA5678M1ZD").status == "active"
    deccan = portal.lookup("27AAHFD2468L1Z3")
    assert deccan.status == "cancelled" and deccan.cancellation_date is not None
    assert portal.lookup("27AABCS1234K1ZG").status == "active"  # our own GSTIN
    assert portal.lookup("29AAAAA0000A1Z5").status == "not_found"


def test_bank_verification() -> None:
    bank = FakeBankVerifier()
    assert bank.verify("50100012349087", "SPTB0000101").name_at_bank == "APEX STEEL SUPPLIES"
    assert bank.verify("99887766554433", "sptb0000999").name_at_bank == "R K ENTERPRISES"
    missing = bank.verify("123", "SPTB0000101")
    assert missing.status == "failed" and missing.name_at_bank is None
