"""Fake extractor: always returns the worked example (Apex Steel, INV/2026/778).

Free, offline and predictable: used for development and tests. The real providers
(Azure AI Document Intelligence + Azure OpenAI) arrive in A3 behind the same interface.
"""

from decimal import Decimal

from app.ai.base import ExtractedInvoice, ExtractedLine


class FakeInvoiceExtractor:
    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice:
        if not content:
            raise ValueError("Empty file")
        return ExtractedInvoice(
            vendor_name="Apex Steel Supplies",
            vendor_gstin="24AAACA5678M1ZD",
            buyer_gstin="27AABCS1234K1ZG",
            invoice_no="INV/2026/778",
            invoice_date="2026-11-12",
            po_reference="PO-1001",
            taxable_amount=Decimal("122000.00"),
            cgst_amount=Decimal("0.00"),
            sgst_amount=Decimal("0.00"),
            igst_amount=Decimal("21960.00"),
            grand_total=Decimal("143960.00"),
            bank_account_last4="4421",
            bank_ifsc="HDFC0001234",
            lines=[
                ExtractedLine(
                    line_no=1,
                    description="MS steel rod 12mm",
                    hsn_sac_code="7214",
                    qty=Decimal("1000"),
                    uom="KG",
                    unit_price=Decimal("62"),
                    taxable_amount=Decimal("62000.00"),
                    gst_rate=Decimal("18"),
                    igst_amount=Decimal("11160.00"),
                ),
                ExtractedLine(
                    line_no=2,
                    description="Steel plate 5mm",
                    hsn_sac_code="7208",
                    qty=Decimal("50"),
                    uom="PCS",
                    unit_price=Decimal("1200"),
                    taxable_amount=Decimal("60000.00"),
                    gst_rate=Decimal("18"),
                    igst_amount=Decimal("10800.00"),
                ),
            ],
            confidence=0.97,
            provider="fake",
        )
