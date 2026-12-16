"""B1: Microsoft's fields as a second opinion, QR signatures, cost limits, the pilot report.

No Azure and no database: Azure answers are built with tests/azure_layout.py, the QR is
signed with a key made in the test.
"""

import base64
import io
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.ai import einvoice_qr, pilot
from app.ai.azure_di import AzureExtractionError, AzureInvoiceExtractor, count_pages, explain
from app.ai.base import ExtractedInvoice, ExtractedLine, Field
from app.ai.interpret import interpret
from app.core.config import Settings
from app.services.invoices import extraction
from app.services.validation import checks
from tests.azure_layout import Layout
from tests.test_azure_interpret import APEX, QR_DATA, apex_invoice, e_invoice

# ------------------------------------------------------------------ Microsoft's fields


def _with_microsoft(doc: Layout, fields: dict[str, Any]) -> dict[str, Any]:
    result = doc.result()
    result["modelId"] = "prebuilt-invoice"
    result["documents"] = [{"docType": "invoice", "fields": fields, "confidence": 0.97}]
    return result


def _ms(value: Any, kind: str = "valueString", confidence: float = 0.96) -> dict[str, Any]:
    return {"type": "x", kind: value, "content": str(value), "confidence": confidence}


def test_layout_result_has_no_second_opinion() -> None:
    inv = interpret(apex_invoice().result())
    assert inv.get("invoice_no").source == "page"
    assert inv.get("invoice_no").note is None


def test_microsoft_agreeing_keeps_our_value() -> None:
    inv = interpret(_with_microsoft(apex_invoice(), {
        "InvoiceId": _ms("APX/2026-27/0042"),
        "InvoiceTotal": _ms({"amount": 220282.4}, "valueCurrency"),
        "InvoiceDate": _ms("2026-12-05", "valueDate"),
    }))  # fmt: skip
    assert inv.get("invoice_no").value == "APX/2026-27/0042"
    assert inv.get("grand_total").value == "2,20,282.40"  # ours, as printed
    assert inv.get("grand_total").confidence >= 0.9
    assert inv.get("invoice_date").source == "page"


def test_microsoft_disagreeing_turns_ours_amber_with_a_note() -> None:
    inv = interpret(_with_microsoft(apex_invoice(), {
        "InvoiceTotal": _ms({"amount": 270282.4}, "valueCurrency"),
    }))  # fmt: skip
    total = inv.get("grand_total")
    assert total.value == "2,20,282.40"  # never replaced
    assert total.confidence <= 0.6
    assert total.note and "270282.40" in total.note


def test_microsoft_fills_what_our_rules_missed() -> None:
    doc = Layout()
    doc.line("TAX INVOICE", 0.5, 0.5)
    doc.line("Ref 7781 dated 3rd December", 0.5, 0.8)  # no label our rules know
    inv = interpret(_with_microsoft(doc, {"InvoiceId": _ms("7781")}))
    found = inv.get("invoice_no")
    assert found.value == "7781"
    assert found.source == "microsoft"
    assert found.confidence <= 0.85  # amber: a person glances at it


def test_microsoft_gstin_never_overrides_ours_and_bad_ones_are_ignored() -> None:
    inv = interpret(_with_microsoft(apex_invoice(), {"VendorTaxId": _ms("AAPCA1234F")}))
    assert inv.get("vendor_gstin").value == APEX
    assert inv.get("vendor_gstin").note is None


def test_microsoft_line_items_when_our_rules_found_none() -> None:
    doc = Layout()
    doc.line("TAX INVOICE", 0.5, 0.5)
    items = {"valueArray": [{"valueObject": {
        "Description": _ms("Steel rod"), "Quantity": _ms(200, "valueNumber"),
        "UnitPrice": _ms({"amount": 60}, "valueCurrency"),
        "Amount": _ms({"amount": 12000}, "valueCurrency"),
    }}]}  # fmt: skip
    inv = interpret(_with_microsoft(doc, {"Items": items}))
    assert len(inv.lines) == 1
    assert inv.lines[0].get("qty").value == "200"
    assert inv.lines[0].get("taxable_amount").value == "12000.00"
    assert "Microsoft" in " ".join(inv.notes)


def test_printed_pan_is_read() -> None:
    doc = apex_invoice()
    doc.pair("PAN:", "AAPCA1234F", 0.5, 1.5)
    assert interpret(doc.result()).get("vendor_pan").value == "AAPCA1234F"


def test_calculated_line_taxes_say_so() -> None:
    inv = interpret(apex_invoice().result())
    assert inv.lines[0].get("cgst_amount").source == "calculated"


# ------------------------------------------------------------------ QR signature

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def signed_qr(data: dict[str, Any], key: rsa.RSAPrivateKey = KEY) -> str:
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    payload = _b64(json.dumps({"data": json.dumps(data), "iss": "NIC"}).encode())
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(signature)}"


def test_signature_verified_invalid_or_not_checked() -> None:
    token = signed_qr(QR_DATA)
    public = [KEY.public_key()]
    assert einvoice_qr.verify(token, public) == "verified"
    assert einvoice_qr.verify(token, [OTHER_KEY.public_key()]) == "invalid"
    assert einvoice_qr.verify(token, []) == "not_checked"
    assert einvoice_qr.verify(json.dumps(QR_DATA), public) == "not_signed"
    header, payload, signature = token.split(".")
    changed = json.loads(base64.urlsafe_b64decode(payload + "=="))
    changed["data"] = json.dumps({**QR_DATA, "TotInvVal": 999999})
    forged = f"{header}.{_b64(json.dumps(changed).encode())}.{signature}"
    assert einvoice_qr.verify(forged, public) == "invalid"


def test_keys_load_from_pem_and_from_published_base64(tmp_path: Path) -> None:
    pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    der = KEY.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    (tmp_path / "irp1.pem").write_bytes(pem)
    (tmp_path / "irp2.txt").write_text(base64.b64encode(der).decode())
    (tmp_path / "readme.md").write_text("not a key")
    keys = einvoice_qr.load_keys(str(tmp_path))
    assert len(keys) == 2
    assert einvoice_qr.load_keys("") == []
    with pytest.raises(FileNotFoundError):
        einvoice_qr.load_keys(str(tmp_path / "missing"))


def _qr_invoice(key: rsa.RSAPrivateKey = KEY) -> ExtractedInvoice:
    doc = e_invoice("2,06,972.00")
    doc.page["barcodes"] = []
    doc.qr(signed_qr(QR_DATA, key))
    return interpret(doc.result())


def test_check_qr_verified_keeps_qr_values_trusted() -> None:
    result, status = extraction.check_qr(_qr_invoice(), [KEY.public_key()])
    assert status == "verified"
    assert result.get("grand_total").confidence == 0.99
    assert "verified" in (result.get("grand_total").note or "")


def test_check_qr_invalid_distrusts_qr_values() -> None:
    result, status = extraction.check_qr(_qr_invoice(OTHER_KEY), [KEY.public_key()])
    assert status == "invalid"
    assert result.get("irn").confidence <= 0.4
    assert result.get("invoice_no").confidence <= 0.4


def test_check_qr_without_keys_is_not_fully_trusted() -> None:
    result, status = extraction.check_qr(_qr_invoice(), [])
    assert status == "not_checked"
    assert result.get("grand_total").confidence == 0.9
    assert "not checked" in (result.get("grand_total").note or "")


def test_no_qr_nothing_changes() -> None:
    inv = interpret(apex_invoice().result())
    assert extraction.check_qr(inv, [KEY.public_key()]) == (inv, None)


# ------------------------------------------------------------------ e-invoice check


class _Invoice:
    irn: str | None = None
    irn_status = "not_checked"


def _facts(irn: str | None, status: str, in_bc: bool) -> checks.GstFacts:
    inv = _Invoice()
    inv.irn, inv.irn_status = irn, status
    vendor = checks.VendorFacts(uuid.uuid4(), "SP-V001", "Apex", None, frozenset(),
                                e_invoice_applicable=in_bc)  # fmt: skip
    return checks.GstFacts(inv, [], vendor, None)


def test_irn_missing_for_e_invoice_vendor_is_an_exception() -> None:
    result = checks._irn_check(_facts(None, "not_checked", in_bc=True))
    assert result.outcome == "fail" and result.exception_type == "gst"


def test_irn_not_needed_and_verified_qr_pass() -> None:
    assert checks._irn_check(_facts(None, "not_checked", in_bc=False)).outcome == "pass"
    verified = checks._irn_check(_facts("a" * 64, "verified", in_bc=True))
    assert verified.outcome == "pass" and "verified" in verified.message


def test_invalid_qr_signature_is_a_high_exception_even_when_not_required() -> None:
    result = checks._irn_check(_facts("a" * 64, "invalid", in_bc=False))
    assert result.outcome == "fail" and result.severity == "high"


# ------------------------------------------------------------------ Azure calls and limits


class _Client:
    def __init__(self, data: dict[str, Any], error: Exception | None = None) -> None:
        self.data, self.error = data, error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin_analyze_document(self, model_id: str, **kwargs: Any) -> Any:
        self.calls.append((model_id, kwargs))
        if self.error:
            raise self.error
        data = self.data
        result = type("R", (), {"as_dict": lambda _self: data})()
        return type("P", (), {"result": lambda _self: result})()


def _settings(**values: Any) -> Settings:
    base = {"ai_provider": "azure", "azure_di_endpoint": "https://x/", "azure_di_key": "k"}
    return Settings(**{**base, **values})


def _pdf(pages: int) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_answer_is_kept_and_features_are_the_free_ones() -> None:
    client = _Client(apex_invoice().result())
    inv = AzureInvoiceExtractor(_settings(), client=client).extract(_pdf(1), filename="a.pdf")
    _, options = client.calls[0]
    assert options["features"] == ["keyValuePairs", "barcodes"]
    assert "pages" not in options
    assert inv.raw is not None and inv.raw["content"]


def test_long_file_reads_only_the_first_pages() -> None:
    client = _Client(apex_invoice().result())
    extractor = AzureInvoiceExtractor(_settings(azure_di_max_pages=2), client=client)
    inv = extractor.extract(_pdf(5), filename="long.pdf")
    assert client.calls[0][1]["pages"] == "1-2"
    assert inv.notes[0].startswith("Only pages 1-2 of 5")
    assert count_pages(b"\x89PNG....", "photo.png") == 1


def test_azure_errors_are_explained() -> None:
    class Refused(Exception):
        status_code = 401

    client = _Client({}, error=Refused("nope"))
    with pytest.raises(AzureExtractionError, match="AZURE_DI_KEY"):
        AzureInvoiceExtractor(_settings(), client=client).extract(b"%PDF-x", filename="a.pdf")
    busy = type("Busy", (Exception,), {"status_code": 429})("slow down")
    assert "429" in explain(busy, "prebuilt-layout")


# ------------------------------------------------------------------ pilot report


def _read(**values: str) -> ExtractedInvoice:
    fields = {k: Field(v.split("|")[0], float(v.split("|")[1])) for k, v in values.items()}
    return ExtractedInvoice("invoice", fields, [ExtractedLine({})])


def test_pilot_outcomes() -> None:
    expected = {"invoice_no": "INV/778", "grand_total": "127440", "invoice_date": "12-11-2026",
                "irn": "", "line_count": "1", "po_reference": "PO-1001"}  # fmt: skip
    read = _read(invoice_no="INV/778|0.97", grand_total="1,27,440.00|0.6",
                 invoice_date="2026-11-13|0.95")  # fmt: skip
    got = {c.field: c.outcome for c in pilot.compare("a.pdf", "prebuilt-layout", expected, read)}
    assert got == {
        "invoice_no": "correct",
        "grand_total": "checked",  # right, but amber: a false alarm
        "invoice_date": "silent_error",  # wrong and green: the dangerous one
        "line_count": "correct",
        "po_reference": "caught",  # missing: a person types it
    }


def test_pilot_report_and_template(tmp_path: Path) -> None:
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "notes.txt").write_text("x")
    path = pilot.write_template(tmp_path)
    rows = pilot.read_expected(path)
    assert list(rows) == ["a.pdf"] and "grand_total" in rows["a.pdf"]
    with pytest.raises(FileExistsError):
        pilot.write_template(tmp_path)
    comparisons = pilot.compare("a.pdf", "prebuilt-layout", {"invoice_no": "X1"},
                                _read(invoice_no="X2|0.99"))  # fmt: skip
    lines = pilot.report(comparisons, ["prebuilt-layout", "prebuilt-invoice"])
    assert any("SILENT ERRORS 1" in line for line in lines)
    assert any("a.pdf: invoice_no read 'X2'" in line for line in lines)


# ------------------------------------------------------------------ practice pilot findings


def _totals(rows: list[list[str]]) -> Layout:
    doc = Layout()
    doc.line("TAX INVOICE", 0.5, 0.5)
    doc.pair("Invoice No.", "X/1", 0.5, 0.8)
    doc.table(rows, 4.5, 5.0, header_rows=0)
    return doc


def test_rate_label_is_not_an_amount() -> None:
    """P02: Azure paired the column header 'IGST %' with '18'."""
    doc = _totals([["Sub Total", "14,500.00"], ["IGST 18%", "2,610.00"],
                   ["Total Amount Payable (INR)", "17,110.00"]])  # fmt: skip
    doc.pair("IGST %", "18", 4.0, 3.0)
    inv = interpret(doc.result())
    assert inv.get("igst_amount").value == "2,610.00"


def test_cgst_and_sgst_must_be_equal() -> None:
    """P05: a shadow on the photo turned 1,080.00 into 080.00."""
    doc = _totals([["Taxable Value", "12,000.00"], ["CGST @ 9%", "080.00"],
                   ["SGST @ 9%", "1,080.00"], ["Grand Total", "14,160.00"]])  # fmt: skip
    inv = interpret(doc.result())
    assert inv.get("cgst_amount").confidence <= 0.6
    assert "should be equal" in (inv.get("cgst_amount").note or "")
    assert inv.get("grand_total").confidence <= 0.6  # the sum doesn't work either


def test_total_value_of_goods_is_the_taxable_value() -> None:
    """P07: 'Total Value of Goods' (before tax) was taken as the grand total."""
    doc = _totals([["Total Value of Goods", "36,000.00"], ["Add: IGST @ 5%", "1,800.00"],
                   ["Invoice Value", "37,800.00"]])  # fmt: skip
    inv = interpret(doc.result())
    assert inv.get("taxable_amount").value == "36,000.00"
    assert inv.get("grand_total").value == "37,800.00"
    assert inv.get("grand_total").confidence > 0.9  # adds up: stays green


def test_plain_total_gives_way_to_g_total() -> None:
    """P08: 'Total' (before tax) came before 'G. Total'."""
    doc = Layout()
    doc.line("Bill No. DT-118", 0.5, 0.5)
    for k, (label, amount) in enumerate(
        [
            ("Total", "23,000.00"),
            ("CGST 9%", "2,070.00"),
            ("SGST 9%", "2,070.00"),
            ("G. Total", "27,140.00"),
        ]
    ):
        doc.line(f"{label} {amount}", 4.0, 5.0 + k * 0.3)
    inv = interpret(doc.result())
    assert inv.get("grand_total").value == "27,140.00"


def test_wrong_total_without_a_known_label_turns_amber() -> None:
    doc = _totals([["Taxable Value", "23,000.00"], ["CGST 9%", "2,070.00"],
                   ["SGST 9%", "2,070.00"], ["Total", "23,000.00"]])  # fmt: skip
    inv = interpret(doc.result())
    assert inv.get("grand_total").confidence <= 0.6
    assert "27140.00" in (inv.get("grand_total").note or "")


def test_credit_note_number_not_the_original_invoice() -> None:
    """P10: 'Original Invoice No.' was taken as the credit note's own number."""
    doc = Layout()
    doc.line("CREDIT NOTE", 0.5, 0.5)
    doc.pair("Credit Note No.", "PF/CN/26-27/021", 4.0, 0.8)
    doc.pair("Original Invoice No.", "PF/2026-27/0418", 4.0, 1.2)
    inv = interpret(doc.result())
    assert inv.document_kind == "credit_note"
    assert inv.get("invoice_no").value == "PF/CN/26-27/021"


def test_original_invoice_no_alone_is_not_taken() -> None:
    doc = Layout()
    doc.line("CREDIT NOTE", 0.5, 0.5)
    doc.pair("Original Invoice No.", "PF/2026-27/0418", 4.0, 1.2)
    assert interpret(doc.result()).get("invoice_no").value is None
