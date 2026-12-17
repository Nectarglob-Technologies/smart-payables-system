"""B6a/B6b: creating purchase invoices and credit memos in a real BC (connector 1.4/1.5),
against a mocked BC."""

import json
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.integrations.bc.base import BcPostingError
from app.integrations.bc.http import HttpBcClient
from tests.test_bc_http import COMPANY_ID

PAYLOAD: dict[str, Any] = {
    "idempotency_key": "post_purchase_invoice:abc",
    "vendor_no": "SP-V001",
    "vendor_invoice_no": "INV/2026/778",
    "invoice_date": "2026-11-12",
    "posting_date": "2026-12-17",
    "due_date": "2027-01-11",
    "currency": "INR",
    "location_code": "PUNE",
    "payment_hold": True,
    "lines": [
        {"invoice_line_no": 1, "type": "item", "item_no": "SP-ROD12", "description": "Rod",
         "unit_cost": "60.00", "qty": "600", "receipt_no": "GRN-501", "receipt_line_no": 10000,
         "dimensions": {"location_code": "PUNE", "dimension_1_code": "AUTO", "manual": False}},
        {"invoice_line_no": 1, "type": "item", "item_no": "SP-ROD12", "description": "Rod",
         "unit_cost": "60.00", "qty": "400", "receipt_no": "GRN-502", "receipt_line_no": 10000,
         "dimensions": {"location_code": "BLR", "dimension_1_code": "PROJ", "manual": True}},
        {"invoice_line_no": 3, "type": "charge", "description": "Freight", "unit_cost": "5000",
         "qty": "1", "receipt_no": None, "dimensions": None,
         "assignments": [{"receipt_no": "GRN-501", "receipt_line_no": 10000, "share": "0.6"},
                         {"receipt_no": "GRN-501", "receipt_line_no": 20000, "share": "0.4"}]},
        {"invoice_line_no": 4, "type": "gl_account", "item_no": None, "gl_account_no": None,
         "description": "Loading", "unit_cost": "500", "qty": "1", "receipt_no": None,
         "hsn": "996719", "gst_group_code": None, "dimensions": None},
    ],
}  # fmt: skip


def _settings(**changes: Any) -> Settings:
    base: dict[str, Any] = dict(
        _env_file=None, bc_mode="sandbox", bc_tenant_id="contoso.onmicrosoft.com",
        bc_client_id="00000000-0000-0000-0000-00000000c1d0", bc_client_secret="secret",
        bc_environment="BC-Project2-Dev", bc_company_name="Smart Payables Test Co",
        bc_item_charge_no="P-FREIGHT", bc_charge_gl_account="5410",
    )  # fmt: skip
    return Settings(**(base | changes))


class PostingBc:
    """Answers like connector 1.4: postingRequests (create, process, read)."""

    def __init__(self, existing: list[dict[str, Any]] | None = None, fail: str = "") -> None:
        self.existing = existing or []
        self.fail = fail
        self.created: list[dict[str, Any]] = []
        self.processed = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "login.microsoftonline.com" in url:
            return httpx.Response(200, json={"access_token": "t"})
        if "/api/v2.0/companies" in url:
            return httpx.Response(200, json={"value": [{"id": COMPANY_ID}]})
        if url.endswith("/Microsoft.NAV.process"):
            self.processed += 1
            return httpx.Response(204)
        if "postingRequests(" in url:
            status = (
                "Failed" if self.fail else ("Posted" if self.created[-1]["post"] else "Created")
            )
            return httpx.Response(200, json={
                "id": "r1", "status": status, "documentNo": "PI-0042",
                "postedDocumentNo": "PPI-0042" if status == "Posted" else "",
                "gstAmount": 19440 if status == "Posted" else 0, "errorText": self.fail,
                "tdsAmount": 1200 if status == "Posted" else 0,
                "exchangeRate": 85.1234 if self.created[-1]["currency"] else 0,
            })  # fmt: skip
        if request.method == "POST":
            body = json.loads(request.content)
            sent = json.loads(body["payload"])
            self.created.append({**body, "post": sent["post"], "currency": sent["currencyCode"]})
            return httpx.Response(201, json={"id": "r1"})
        return httpx.Response(200, json={"value": self.existing})


def _client(bc: PostingBc, **settings: Any) -> HttpBcClient:
    return HttpBcClient(
        _settings(**settings), http=httpx.Client(transport=httpx.MockTransport(bc)),
        sleep=lambda _: None,
    )  # fmt: skip


def test_creates_the_invoice_in_bc() -> None:
    bc = PostingBc()
    doc = _client(bc).post_purchase_invoice(PAYLOAD)
    assert (doc.document_no, doc.posted_no, doc.posted) == ("PI-0042", "", False)
    sent = json.loads(bc.created[0]["payload"])
    assert bc.created[0]["idempotencyKey"] == "post_purchase_invoice:abc"
    assert bc.created[0]["requestType"] == "PurchaseInvoice" and bc.processed == 1
    assert sent["post"] is False and sent["onHold"] is True and sent["locationCode"] == "PUNE"
    kinds = [line["kind"] for line in sent["lines"]]
    assert kinds == ["receipt", "receipt", "charge", "gl"]
    first, second, charge, loading = sent["lines"]
    assert "dimension1" not in first  # BC takes the receipt's dimensions
    assert second["locationCode"] == "BLR" and second["dimension1"] == "PROJ"  # a person's choice
    assert charge["no"] == "P-FREIGHT" and [a["share"] for a in charge["assignments"]] == [
        "0.6",
        "0.4",
    ]
    assert loading["no"] == "5410" and loading["hsnSacCode"] == "996719"


def test_post_mode_returns_bcs_gst() -> None:
    doc = _client(PostingBc(), erp_post_mode="post").post_purchase_invoice(PAYLOAD)
    assert (doc.posted_no, doc.posted, str(doc.gst_amount)) == ("PPI-0042", True, "19440")


def test_already_done_in_bc_is_not_done_again() -> None:
    bc = PostingBc(existing=[{"id": "r0", "status": "Created", "documentNo": "PI-0007",
                              "postedDocumentNo": ""}])  # fmt: skip
    doc = _client(bc).post_purchase_invoice(PAYLOAD)
    assert doc.document_no == "PI-0007" and bc.created == []


def test_failed_earlier_is_tried_again_as_a_new_request() -> None:
    bc = PostingBc(existing=[{"id": "r0", "status": "Failed", "errorText": "x"}])
    _client(bc).post_purchase_invoice(PAYLOAD)
    assert bc.created[0]["idempotencyKey"] == "post_purchase_invoice:abc#2"


def test_bcs_refusal_is_a_posting_error() -> None:
    with pytest.raises(BcPostingError, match="Vendor SP-V001 is blocked"):
        _client(PostingBc(fail="Vendor SP-V001 is blocked")).post_purchase_invoice(PAYLOAD)


def test_missing_settings_are_refused_before_bc() -> None:
    with pytest.raises(BcPostingError, match="BC_ITEM_CHARGE_NO"):
        _client(PostingBc(), bc_item_charge_no="").post_purchase_invoice(PAYLOAD)
    with pytest.raises(BcPostingError, match="BC_CHARGE_GL_ACCOUNT"):
        _client(PostingBc(), bc_charge_gl_account="").post_purchase_invoice(PAYLOAD)
    with pytest.raises(BcPostingError, match="BC_CUSTOMS_VENDOR_NO and BC_CUSTOMS_CHARGE_NO"):
        _client(PostingBc()).post_customs_duty(CUSTOMS)


# ------------------------------------------------------------------ B6b

IMPORT: dict[str, Any] = PAYLOAD | {
    "idempotency_key": "post_purchase_invoice:imp",
    "vendor_no": "SP-V006",
    "currency": "USD",
    "payment_hold": False,
    "bill_of_entry": {"no": "2345678", "date": "2026-11-20", "value": "850000.00"},
    "lines": [
        {"invoice_line_no": 1, "type": "item", "item_no": "SP-PLATE", "description": "Plate",
         "unit_cost": "100.00", "qty": "100", "receipt_no": "GRN-809", "receipt_line_no": 10000,
         "gst_assessable_value": "850000.00", "custom_duty_amount": "93500.00",
         "dimensions": None},
    ],
}  # fmt: skip

CUSTOMS: dict[str, Any] = {
    "idempotency_key": "post_customs_duty:imp",
    "boe_no": "2345678",
    "boe_date": "2026-11-20",
    "posting_date": "2026-12-17",
    "location_code": "PUNE",
    "duty": "93500.00",
    "description": "Customs duty, Bill of Entry 2345678",
    "assignments": [{"receipt_no": "GRN-809", "receipt_line_no": 10000, "share": "1.00000"}],
}


def test_foreign_currency_uses_bcs_rate_and_sends_the_bill_of_entry() -> None:
    bc = PostingBc()
    doc = _client(bc).post_purchase_invoice(IMPORT)
    sent = json.loads(bc.created[0]["payload"])
    assert sent["currencyCode"] == "USD"
    assert sent["billOfEntry"] == {"no": "2345678", "date": "2026-11-20", "value": "850000.00"}
    line = sent["lines"][0]
    assert (line["gstAssessableValue"], line["customDutyAmount"]) == ("850000.00", "93500.00")
    assert str(doc.exchange_rate) == "85.1234"
    inr = json.loads(_sent(PAYLOAD)["payload"])
    assert inr["currencyCode"] == "" and "billOfEntry" not in inr  # '' = BC's local currency


def test_tds_section_goes_on_every_line_kind_and_tds_comes_back() -> None:
    lines = [line | {"tds_section": "1024"} for line in PAYLOAD["lines"]]
    bc = PostingBc()
    doc = _client(bc, erp_post_mode="post").post_purchase_invoice(PAYLOAD | {"lines": lines})
    sent = json.loads(bc.created[0]["payload"])
    assert [line.get("tdsSection") for line in sent["lines"]] == ["1024"] * 4
    assert str(doc.tds_amount) == "1200"


def test_credit_memo_is_applied_to_the_posted_invoice() -> None:
    bc = PostingBc()
    memo = {
        "idempotency_key": "create_credit_memo:dn1",
        "vendor_no": "SP-V001",
        "debit_note_no": "DN/26-27/0001",
        "vendor_invoice_no": "DN/26-27/0001",
        "invoice_date": "2026-12-17",
        "posting_date": "2026-12-17",
        "applies_to_posted_no": "PPI-0042",
        "currency": "INR",
        "location_code": "PUNE",
        "lines": [
            {"type": "charge", "description": "Price difference on Rod", "qty": "1",
             "unit_cost": "2000.00", "receipt_no": None, "item_no": "SP-ROD12",
             "assignments": [{"receipt_no": "GRN-501", "receipt_line_no": 10000,
                              "share": "1.00000"}]},
            {"type": "difference", "description": "Plate not received", "qty": "1",
             "unit_cost": "12000.00", "receipt_no": None, "item_no": "SP-PLATE",
             "hsn": "7208", "gst_group_code": "SP-G18"},
        ],
    }  # fmt: skip
    doc = _client(bc, bc_difference_gl_account="5420").create_credit_memo(memo)
    assert doc.document_no == "PI-0042" and not doc.posted
    assert bc.created[0]["requestType"] == "CreditMemo"
    sent = json.loads(bc.created[0]["payload"])
    assert sent["appliesToDocNo"] == "PPI-0042" and sent["vendorInvoiceNo"] == "DN/26-27/0001"
    charge, difference = sent["lines"]
    assert charge["kind"] == "charge" and charge["no"] == "P-FREIGHT"
    assert difference["kind"] == "gl" and difference["no"] == "5420"
    assert difference["gstGroupCode"] == "SP-G18"
    # without BC_DIFFERENCE_GL_ACCOUNT, the charges account
    bc2 = PostingBc()
    _client(bc2).create_credit_memo(memo)
    assert json.loads(bc2.created[0]["payload"])["lines"][1]["no"] == "5410"


def test_customs_duty_is_an_item_charge_on_the_customs_vendor() -> None:
    bc = PostingBc()
    client = _client(bc, bc_customs_vendor_no="SP-CUSTOMS", bc_customs_charge_no="P-CUSTOMS")
    client.post_customs_duty(CUSTOMS)
    sent = json.loads(bc.created[0]["payload"])
    assert sent["vendorNo"] == "SP-CUSTOMS" and sent["vendorInvoiceNo"] == "2345678"
    assert sent["currencyCode"] == "" and sent["post"] is False
    (line,) = sent["lines"]
    assert (line["kind"], line["no"], line["directUnitCost"]) == ("charge", "P-CUSTOMS", "93500.00")
    with pytest.raises(BcPostingError, match="no goods receipt"):
        client.post_customs_duty(CUSTOMS | {"assignments": []})


def test_posting_request_says_whether_a_created_document_was_posted() -> None:
    bc = PostingBc(existing=[{"id": "r0", "status": "Failed"},
                             {"id": "r1", "status": "Posted", "postedDocumentNo": "PCM-7"}])  # fmt: skip
    found = _client(bc).posting_request("create_credit_memo:dn1")
    assert found is not None and found["postedDocumentNo"] == "PCM-7"
    assert _client(PostingBc()).posting_request("x") is None


def _sent(payload: dict[str, Any]) -> dict[str, Any]:
    bc = PostingBc()
    _client(bc).post_purchase_invoice(payload)
    return bc.created[0]
