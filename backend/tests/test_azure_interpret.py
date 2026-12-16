"""interpret.py turns an Azure Layout result into our fields (no Azure needed)."""

import base64
import json
from decimal import Decimal

from app.ai.interpret import (
    amount_field_for,
    column_field_for,
    decode_einvoice_qr,
    header_field_for,
    interpret,
    repair_gstin,
)
from app.services.invoices.normalize import parse_money
from tests.azure_layout import Layout, valid_gstin

APEX = valid_gstin("27AAPCA1234F1Z")  # vendor, Maharashtra
NECTAR = valid_gstin("27AABCN5678K1Z")  # us (buyer)
SAHYADRI = valid_gstin("29AAGCS7788Q1Z")  # vendor, Karnataka


def apex_invoice() -> Layout:
    """Like samples file 01: labelled header, item table, totals table, bank details."""
    doc = Layout()
    doc.line("TAX INVOICE", 0.5, 0.5)
    doc.line("Apex Steel Traders", 0.5, 0.8)
    doc.line("Plot 14, MIDC Bhosari, Pune 411026", 0.5, 1.0)
    doc.pair("GSTIN:", APEX, 0.5, 1.3)
    doc.pair("Invoice No:", "APX/2026-27/0042", 4.2, 0.8)
    doc.pair("Invoice Date:", "05-Dec-2026", 4.2, 1.0)
    doc.pair("Due Date:", "04-Jan-2027", 4.2, 1.2)
    doc.pair("PO Number:", "PO-NG-1187", 4.2, 1.4)
    doc.pair("Place of Supply:", "Maharashtra (27)", 4.2, 1.6)
    doc.pair("E-Way Bill No:", "2716 4455 8890", 4.2, 1.8)
    doc.line("Bill To: Nectar Engineering Works, Chakan, Pune 410501", 0.5, 2.2)
    doc.pair("Buyer GSTIN:", NECTAR, 0.5, 2.4)
    doc.table(
        [
            ["#", "Description", "HSN", "Qty", "Unit", "Rate (Rs)", "Amount (Rs)"],
            ["1", "MS Round Bar 12mm", "72142090", "1,200", "kg", "62.50", "75,000.00"],
            ["2", "MS Flat 40x6mm", "72163100", "850", "kg", "64.00", "54,400.00"],
            ["3", "GI Sheet 0.5mm", "72104900", "40", "nos", "1,150.00", "46,000.00"],
            ["4", "Hex Bolt M12x50", "73181500", "12", "box", "940.00", "11,280.00"],
            ["", "(box of 100)", "", "", "", "", ""],
        ],
        0.5,
        3.0,
    )
    doc.table(
        [
            ["Taxable Value:", "1,86,680.00"],
            ["CGST @ 9%:", "16,801.20"],
            ["SGST @ 9%:", "16,801.20"],
            ["Grand Total:", "2,20,282.40"],
        ],
        4.5,
        5.0,
        header_rows=0,
    )
    doc.pair("Account No:", "001234567890", 0.5, 6.5)
    doc.pair("IFSC:", "SMPL0000123", 0.5, 6.7)
    return doc


def test_reads_a_labelled_invoice() -> None:
    inv = interpret(apex_invoice().result())
    f = {name: fld.value for name, fld in inv.fields.items()}
    assert inv.document_kind == "invoice" and inv.provider == "azure_document_intelligence"
    assert f["invoice_no"] == "APX/2026-27/0042"  # not the e-way bill number
    assert f["invoice_date"] == "05-Dec-2026" and f["due_date"] == "04-Jan-2027"
    assert f["po_reference"] == "PO-NG-1187"
    assert f["place_of_supply"] == "Maharashtra (27)"
    assert f["vendor_gstin"] == APEX and f["buyer_gstin"] == NECTAR
    assert f["vendor_name"] == "Apex Steel Traders"
    assert f["taxable_amount"] == "1,86,680.00"
    assert f["cgst_amount"] == f["sgst_amount"] == "16,801.20"
    assert f["grand_total"] == "2,20,282.40"
    assert f["bank_account_no"] == "001234567890" and f["bank_ifsc"] == "SMPL0000123"
    assert "igst_amount" not in f
    assert inv.confidence >= 0.9


def test_reads_line_items_from_the_item_table() -> None:
    inv = interpret(apex_invoice().result())
    assert len(inv.lines) == 4
    first, last = inv.lines[0], inv.lines[3]
    assert first.get("description").value == "MS Round Bar 12mm"
    assert first.get("hsn_sac_code").value == "72142090"
    assert first.get("qty").value == "1,200" and first.get("uom").value == "kg"
    assert first.get("unit_price").value == "62.50"
    # No tax columns: "Amount" is the line's taxable value (line_total is worked out later)
    assert first.get("taxable_amount").value == "75,000.00"
    assert first.get("line_total").value is None
    assert last.get("description").value == "Hex Bolt M12x50 (box of 100)"  # wrapped row joined
    lines_total = sum((parse_money(x.get("taxable_amount").value) or Decimal(0) for x in inv.lines),
                      Decimal(0))  # fmt: skip
    assert lines_total == parse_money(inv.get("taxable_amount").value)


def test_boxes_are_pdf_points_from_the_bottom_left() -> None:
    inv = interpret(apex_invoice().result())
    no = inv.get("invoice_no")
    assert no.page == 1 and no.box is not None
    x, y, width, height = no.box
    # Value printed 0.8 in from the top of an 11.69 in page, starting after "Invoice No: "
    assert x == round((4.2 + len("Invoice No: ") * 0.08) * 72, 1)
    assert y == round((11.6944 - 0.8 - 0.16) * 72, 1)
    assert height == round(0.16 * 72, 1) and width > 0


def test_studio_download_wrapper_is_accepted() -> None:
    inv = interpret(apex_invoice().result(wrapped=True))
    assert inv.get("invoice_no").value == "APX/2026-27/0042"


def test_blurry_word_lowers_the_field_confidence() -> None:
    doc = apex_invoice()
    doc.low["APX/2026-27/0042"] = 0.41
    doc = apex_invoice_with(doc)
    inv = interpret(doc.result())
    assert inv.get("invoice_no").confidence == 0.41
    assert inv.confidence == 0.41  # the overall confidence follows the weakest key field


def apex_invoice_with(doc: Layout) -> Layout:
    """Rebuilds the Apex invoice on a Layout that already has low-confidence words set."""
    fresh = apex_invoice()
    rebuilt = Layout()
    rebuilt.low = doc.low
    for line in fresh.pages[0]["lines"]:
        rebuilt.line(line["content"], line["polygon"][0], line["polygon"][1])
    rebuilt.tables, rebuilt.pairs = fresh.tables, fresh.pairs
    return rebuilt


def test_gstins_found_in_plain_text_by_context() -> None:
    doc = Layout()
    doc.line("TAX INVOICE", 0.5, 0.5)
    doc.line("Kesar Metals and Fasteners Pvt Ltd", 0.5, 0.8)
    doc.line(f"GSTIN {SAHYADRI} PAN AAGCS7788Q", 0.5, 1.0)
    doc.line(f"Bill To: Nectar Engineering Works GSTIN {NECTAR}", 0.5, 1.4)
    inv = interpret(doc.result())
    assert inv.get("vendor_gstin").value == SAHYADRI
    assert inv.get("buyer_gstin").value == NECTAR
    assert inv.get("vendor_gstin").box is not None  # the printed line, for highlighting
    assert inv.get("vendor_name").value == "Kesar Metals and Fasteners Pvt Ltd"
    assert inv.get("vendor_name").confidence <= 0.7  # a guess: always reviewed


def test_buyer_gstin_printed_first_is_still_the_buyer() -> None:
    doc = Layout()
    doc.line(f"Bill To: Nectar Engineering Works GSTIN {NECTAR}", 0.5, 0.5)
    doc.line(f"Supplier: Sahyadri Rolling Ltd GSTIN {SAHYADRI}", 0.5, 1.0)
    inv = interpret(doc.result())
    assert inv.get("buyer_gstin").value == NECTAR
    assert inv.get("vendor_gstin").value == SAHYADRI


def test_gstin_with_wrong_check_digit_gets_low_confidence() -> None:
    doc = Layout()
    wrong = APEX[:14] + ("A" if APEX[14] != "A" else "B")
    doc.pair("GSTIN:", wrong, 0.5, 0.5)
    inv = interpret(doc.result())
    assert inv.get("vendor_gstin").value == wrong
    assert inv.get("vendor_gstin").confidence <= 0.5  # so it goes to review


def _jwt(data: dict[str, object]) -> str:
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    payload = json.dumps({"data": json.dumps(data), "iss": "NIC"}).encode()
    return f"{b64(b'{}')}.{b64(payload)}.c2lnbmF0dXJl"


QR_DATA = {
    "SellerGstin": SAHYADRI, "BuyerGstin": NECTAR, "DocNo": "SRL/2026/0915",
    "DocTyp": "INV", "DocDt": "10/12/2026", "TotInvVal": 206972.0, "ItemCnt": 3,
    "MainHsnCode": "72142090", "Irn": "8f3a1c9e" * 8, "IrnDt": "2026-12-10 11:42:07",
}  # fmt: skip


def e_invoice(printed_total: str, printed_no: str | None = "SRL/2026/0915") -> Layout:
    doc = Layout()
    doc.line("TAX INVOICE (e-Invoice)", 0.5, 0.5)
    doc.line("Sahyadri Rolling Ltd", 0.5, 0.8)
    doc.pair("GSTIN:", SAHYADRI, 0.5, 1.0)
    if printed_no:
        doc.pair("Invoice No:", printed_no, 0.5, 1.2)
    doc.pair("Date:", "10-Dec-2026", 0.5, 1.4)
    doc.table([["Total", printed_total]], 4.5, 4.0, header_rows=0)
    doc.qr(_jwt(QR_DATA))
    return doc


def test_e_invoice_qr_confirms_the_printed_values() -> None:
    inv = interpret(e_invoice("2,06,972.00").result())
    assert inv.get("grand_total").value == "2,06,972.00"  # printed text kept
    assert inv.get("grand_total").confidence == 0.99  # ...and confirmed by the QR
    assert inv.get("invoice_date").confidence == 0.99  # 10-Dec-2026 == 10/12/2026
    assert inv.get("buyer_gstin").value == NECTAR  # not printed: taken from the QR
    assert inv.get("irn").value == QR_DATA["Irn"]


def test_e_invoice_qr_wins_but_a_mismatch_goes_to_review() -> None:
    inv = interpret(e_invoice("2,09,672.00").result())  # digits swapped when printed/read
    total = inv.get("grand_total")
    assert total.value == "206972.00" and total.confidence == 0.6
    assert total.box is not None  # highlights the printed total


def test_qr_fills_a_missing_invoice_number() -> None:
    inv = interpret(e_invoice("2,06,972.00", printed_no=None).result())
    assert inv.get("invoice_no").value == "SRL/2026/0915"
    assert inv.get("invoice_no").confidence == 0.99


def test_qr_document_type_credit_note() -> None:
    doc = e_invoice("2,06,972.00")
    doc.page["barcodes"] = []
    doc.qr(_jwt({**QR_DATA, "DocTyp": "CRN"}))
    assert interpret(doc.result()).document_kind == "credit_note"


def test_decode_einvoice_qr_accepts_jwt_and_plain_json() -> None:
    assert decode_einvoice_qr(_jwt(QR_DATA)) == QR_DATA
    assert decode_einvoice_qr(json.dumps(QR_DATA)) == QR_DATA
    assert decode_einvoice_qr("https://example.com/pay") is None
    assert decode_einvoice_qr("not.a.jwt") is None


def test_quotation_is_not_an_invoice() -> None:
    doc = Layout()
    doc.line("QUOTATION", 0.5, 0.5)
    doc.line("Prices valid for 30 days", 0.5, 0.8)
    assert interpret(doc.result()).document_kind == "not_an_invoice"


def test_image_results_in_pixels_keep_pixel_boxes() -> None:
    doc = Layout(unit="pixel", width=1588, height=1200)
    doc.pair("Invoice No:", "OSH-778", 100, 280)
    box = interpret(doc.result()).get("invoice_no").box
    assert box is not None and box[1] == round(1200 - 280 - 0.16, 1)


def test_header_labels() -> None:
    assert header_field_for("Invoice No.:") == "invoice_no"
    assert header_field_for("Bill No") == "invoice_no"
    assert header_field_for("E-Way Bill No:") is None
    assert header_field_for("Ack No") is None
    assert header_field_for("Invoice Date") == "invoice_date"
    assert header_field_for("Dated") == "invoice_date"
    assert header_field_for("Ack Date") is None
    assert header_field_for("Buyer's Order No.") == "po_reference"
    assert header_field_for("PO Date") is None
    assert header_field_for("Place of Supply") == "place_of_supply"
    assert header_field_for("Bank A/c No.") == "bank_account_no"
    assert header_field_for("IFSC Code") == "bank_ifsc"


def test_amount_labels() -> None:
    assert amount_field_for("Taxable Value") == "taxable_amount"
    assert amount_field_for("CGST @ 9%") == "cgst_amount"
    assert amount_field_for("UTGST") == "sgst_amount"
    assert amount_field_for("IGST @ 18%") == "igst_amount"
    assert amount_field_for("Round Off") == "round_off"
    assert amount_field_for("Grand Total (Rs)") == "grand_total"
    assert amount_field_for("Total incl. GST 18%") == "grand_total"
    assert amount_field_for("Total Invoice Value") == "grand_total"
    assert amount_field_for("Total Qty") is None
    assert amount_field_for("Thank you") is None


def test_column_headers() -> None:
    expected = {
        "Description of Goods": "description", "Particulars": "description",
        "HSN/SAC": "hsn_sac_code", "Qty": "qty", "Quantity": "qty", "Unit": "uom",
        "UOM": "uom", "Rate (Rs)": "unit_price", "Unit Price": "unit_price",
        "GST %": "gst_rate", "GST": "gst_rate", "Taxable Value": "taxable_amount",
        "CGST Amount": "cgst_amount", "CGST Rate": None, "Amount (Rs)": "line_total",
        "Item Code": "item_code", "Sr. No.": None, "#": None,
    }  # fmt: skip
    for header, field in expected.items():
        assert column_field_for(header) == field, header


# ------------------------------------------------------------------ GST per line


def test_one_printed_rate_gives_every_line_its_rate_and_tax() -> None:
    """Apex prints 'CGST @ 9%' and 'SGST @ 9%' only in the totals, like many invoices."""
    inv = interpret(apex_invoice().result())
    first = inv.lines[0]
    assert first.get("gst_rate").value == "18%"
    assert first.get("cgst_amount").value == first.get("sgst_amount").value == "6750.00"
    assert first.get("igst_amount").value is None
    assert first.get("cgst_amount").box is None  # worked out, not read: nothing to highlight
    line_tax = sum((parse_money(x.get("cgst_amount").value) or Decimal(0) for x in inv.lines),
                   Decimal(0))  # fmt: skip
    assert line_tax == parse_money(inv.get("cgst_amount").value)


def test_igst_rate_gives_igst_per_line() -> None:
    doc = Layout()
    doc.table(
        [["Description", "Qty", "Rate", "Amount"], ["MS Round Bar", "1,200", "62.50", "75,000.00"]],
        0.5, 3.0,
    )  # fmt: skip
    doc.table([["IGST @ 18%", "13,500.00"], ["Grand Total", "88,500.00"]], 4.5, 5.0, header_rows=0)
    line = interpret(doc.result()).lines[0]
    assert line.get("gst_rate").value == "18%" and line.get("igst_amount").value == "13500.00"
    assert line.get("cgst_amount").value is None


def test_several_rates_are_left_for_a_person() -> None:
    doc = Layout()
    doc.table(
        [["Description", "Qty", "Rate", "Amount"], ["Rice", "10", "50.00", "500.00"],
         ["Soap", "10", "30.00", "300.00"]],
        0.5, 3.0,
    )  # fmt: skip
    doc.table(
        [["CGST @ 2.5%", "12.50"], ["SGST @ 2.5%", "12.50"], ["CGST @ 9%", "27.00"],
         ["SGST @ 9%", "27.00"]],
        4.5, 5.0, header_rows=0,
    )  # fmt: skip
    inv = interpret(doc.result())
    assert all(x.get("gst_rate").value is None for x in inv.lines)
    assert all(x.get("cgst_amount").value is None for x in inv.lines)


def test_printed_line_rate_and_tax_are_kept() -> None:
    doc = Layout()
    doc.table(
        [["Description", "Qty", "Rate", "Taxable Value", "GST %", "CGST Amt", "SGST Amt", "Amount"],
         ["Rice", "10", "50.00", "500.00", "5%", "12.50", "12.50", "525.00"]],
        0.5, 3.0,
    )  # fmt: skip
    line = interpret(doc.result()).lines[0]
    assert line.get("gst_rate").value == "5%" and line.get("cgst_amount").value == "12.50"
    assert line.get("line_total").value == "525.00"
    assert line.get("cgst_amount").box is not None  # read from the page


# ------------------------------------------------------------------ multi-page tables


def two_page_invoice(repeat_header: bool) -> Layout:
    header = ["#", "Description", "HSN", "Qty", "Unit", "Rate (Rs)", "Amount (Rs)"]
    doc = Layout()
    doc.line("Kesar Metals and Fasteners Pvt Ltd", 0.5, 0.5)
    doc.table([header, ["1", "MS Angle 50x5", "72162100", "10", "nos", "100.00", "1,000.00"],
               ["2", "Hex Nut M12", "73181600", "100", "nos", "5.00", "500.00"]], 0.5, 2.0)  # fmt: skip
    doc.new_page()
    rows = [["3", "Washer M12", "73182200", "200", "nos", "1.00", "200.00"],
            ["", "Taxable value", "", "", "", "", "1,700.00"]]  # fmt: skip
    doc.table([header, *rows] if repeat_header else rows, 0.5, 1.0)
    doc.table([["CGST @ 9%", "153.00"], ["SGST @ 9%", "153.00"]], 4.5, 3.0, header_rows=0)
    return doc


def test_item_table_continues_on_the_next_page_without_a_header() -> None:
    inv = interpret(two_page_invoice(repeat_header=False).result())
    assert [x.get("description").value for x in inv.lines] == [
        "MS Angle 50x5", "Hex Nut M12", "Washer M12",
    ]  # fmt: skip
    assert inv.lines[2].get("qty").value == "200" and inv.lines[2].get("qty").page == 2
    assert inv.get("taxable_amount").value == "1,700.00"  # total row under the continued part
    assert inv.pages == 2


def test_item_table_with_repeated_header_on_the_next_page() -> None:
    inv = interpret(two_page_invoice(repeat_header=True).result())
    assert len(inv.lines) == 3 and inv.lines[2].get("hsn_sac_code").value == "73182200"


def test_other_tables_on_later_pages_are_not_items() -> None:
    doc = two_page_invoice(repeat_header=False)
    doc.new_page()
    doc.table([["Bank", "Sample Bank"], ["IFSC", "SMPL0000123"]], 0.5, 1.0, header_rows=0)
    assert len(interpret(doc.result()).lines) == 3


# ------------------------------------------------------------------ OCR-damaged GSTINs


def test_repair_gstin_fixes_ocr_mixups_only_when_the_check_digit_agrees() -> None:
    assert repair_gstin(APEX) == APEX
    assert repair_gstin(APEX[:7] + "l" + APEX[8:]) == APEX  # "1" read as "l"
    assert repair_gstin(APEX[:2] + "AAPC4" + APEX[7:]) is None  # 4 is never a letter
    assert repair_gstin("27 AAPCA 1234 F") is None  # too short
    spaced = f"{APEX[:2]} {APEX[2:7]} {APEX[7:11]} {APEX[11:]}"
    assert repair_gstin(spaced) == APEX


def test_damaged_gstin_in_text_is_repaired_and_flagged() -> None:
    damaged = APEX[:7] + "l" + APEX[8:13] + "2" + APEX[14:]  # "1" -> "l", "Z" -> "2"
    doc = Layout()
    doc.line("Apex Steel Traders", 0.5, 0.5)
    doc.line(f"GSTIN {damaged}", 0.5, 0.8)
    fld = interpret(doc.result()).get("vendor_gstin")
    assert fld.value == APEX and fld.confidence == 0.8  # amber on the review screen


# ------------------------------------------------------------------ smaller checks


def test_vendor_name_is_never_the_bill_to_line() -> None:
    doc = Layout()
    doc.line("Bill To: Nectar Engineering Works", 0.5, 0.5)
    doc.line("Om Sai Hardware Stores", 0.5, 1.0)
    assert interpret(doc.result()).get("vendor_name").value == "Om Sai Hardware Stores"


def test_qr_only_value_is_highlighted_at_the_qr() -> None:
    fld = interpret(e_invoice("2,06,972.00", printed_no=None).result()).get("invoice_no")
    assert fld.page == 1 and fld.box is not None


# ------------------------------------------------------------------ fits the rest of the system


def test_output_uses_only_our_field_names_and_values_our_parsers_accept() -> None:
    """save_result, review, validation and matching read these names and parse these values."""
    from app.ai.base import HEADER_FIELDS, LINE_FIELDS
    from app.services.invoices import normalize as nz

    parsers = {
        "invoice_date": nz.parse_date, "due_date": nz.parse_date, "qty": nz.parse_number,
        "unit_price": nz.parse_number, "gst_rate": nz.parse_percent,
        "place_of_supply": nz.state_code, "vendor_gstin": nz.clean_code,
        "buyer_gstin": nz.clean_code,
    }  # fmt: skip
    samples = [apex_invoice(), e_invoice("2,06,972.00"), e_invoice("2,09,672.00", None),
               two_page_invoice(False), two_page_invoice(True)]  # fmt: skip
    for doc in samples:
        inv = interpret(doc.result())
        assert inv.document_kind in ("invoice", "credit_note", "debit_note", "not_an_invoice")
        for name, fld in inv.fields.items():
            assert name in HEADER_FIELDS, name
            assert 0.0 <= fld.confidence <= 1.0 and fld.value
            assert fld.box is None or (len(fld.box) == 4 and fld.page)
            parse = parsers.get(name) or (nz.parse_money if name.endswith(("_amount", "total",
                                                                          "round_off")) else None)  # fmt: skip
            if parse:
                assert parse(fld.value) is not None, (name, fld.value)
        for line in inv.lines:
            for name, fld in line.fields.items():
                assert name in LINE_FIELDS, name
                parse = parsers.get(name) or (nz.parse_money if name.endswith("_amount") else None)
                if parse:
                    assert parse(fld.value) is not None, (name, fld.value)
