"""B6a: creating purchase invoices in a real BC (connector 1.4), against a mocked BC."""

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
            })  # fmt: skip
        if request.method == "POST":
            body = json.loads(request.content)
            self.created.append({**body, "post": json.loads(body["payload"])["post"]})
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


def test_missing_settings_and_foreign_currency_are_refused_before_bc() -> None:
    with pytest.raises(BcPostingError, match="BC_ITEM_CHARGE_NO"):
        _client(PostingBc(), bc_item_charge_no="").post_purchase_invoice(PAYLOAD)
    with pytest.raises(BcPostingError, match="BC_CHARGE_GL_ACCOUNT"):
        _client(PostingBc(), bc_charge_gl_account="").post_purchase_invoice(PAYLOAD)
    with pytest.raises(BcPostingError, match="USD"):
        _client(PostingBc()).post_purchase_invoice(PAYLOAD | {"currency": "USD"})
    with pytest.raises(BcPostingError, match="B6b"):
        _client(PostingBc()).create_credit_memo({"debit_note_no": "DN-1"})
