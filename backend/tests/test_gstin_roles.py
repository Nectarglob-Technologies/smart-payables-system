"""Our own GSTIN always ends up as the buyer's, whatever the reader thought (no database)."""

import uuid

import pytest

from app.ai.base import ExtractedInvoice, Field
from app.services.invoices import extraction

OURS = "27AABCN5678K1ZX"
OURS_TOO = "29AABCN5678K1ZT"
VENDOR = "27AAPCA1234F1ZV"
COMPANY = uuid.uuid4()


@pytest.fixture(autouse=True)
def our_registrations(monkeypatch: pytest.MonkeyPatch) -> None:
    def find_buyer(_session: object, _company: uuid.UUID, gstin: str | None) -> uuid.UUID | None:
        return uuid.uuid4() if gstin in (OURS, OURS_TOO) else None

    monkeypatch.setattr(extraction, "find_buyer", find_buyer)


def _read(vendor: str | None, buyer: str | None) -> ExtractedInvoice:
    fields = {"invoice_no": Field("X/1", 0.99)}
    if vendor:
        fields["vendor_gstin"] = Field(vendor, 0.95, page=1, box=(1, 2, 3, 4))
    if buyer:
        fields["buyer_gstin"] = Field(buyer, 0.93, page=1, box=(5, 6, 7, 8))
    return ExtractedInvoice("invoice", fields, provider="azure_document_intelligence")


def _roles(result: ExtractedInvoice) -> tuple[str | None, str | None]:
    fixed = extraction.our_gstin_as_buyer(None, COMPANY, result)  # type: ignore[arg-type]
    return fixed.get("vendor_gstin").value, fixed.get("buyer_gstin").value


def test_swapped_gstins_are_put_back() -> None:
    assert _roles(_read(OURS, VENDOR)) == (VENDOR, OURS)


def test_only_our_gstin_printed_becomes_the_buyer() -> None:
    assert _roles(_read(OURS, None)) == (None, OURS)


def test_correct_roles_are_left_alone() -> None:
    assert _roles(_read(VENDOR, OURS)) == (VENDOR, OURS)
    assert _roles(_read(VENDOR, None)) == (VENDOR, None)


def test_transfer_between_our_own_registrations_is_left_alone() -> None:
    assert _roles(_read(OURS, OURS_TOO)) == (OURS, OURS_TOO)


def test_position_and_confidence_move_with_the_value() -> None:
    fixed = extraction.our_gstin_as_buyer(None, COMPANY, _read(OURS, VENDOR))  # type: ignore[arg-type]
    assert fixed.get("buyer_gstin") == Field(OURS, 0.95, page=1, box=(1, 2, 3, 4))
    assert fixed.get("invoice_no").value == "X/1"
