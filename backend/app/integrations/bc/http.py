"""Real Business Central client: the connector extension's APIs in a BC online environment.

Logs in as an app (Microsoft Entra client credentials, no user), finds the company by name,
reads page by page (@odata.nextLink) and waits and retries when BC is busy (429/5xx).
Numbers are parsed as Decimal, never float.
"""

import json
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.integrations.bc.base import BcEntity, BcPostingError, BcRecord
from app.integrations.erp.base import PostedDocument

LOGIN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
API_ROOT = "https://api.businesscentral.dynamics.com/v2.0/{tenant}/{environment}"
SCOPE = "https://api.businesscentral.dynamics.com/.default"
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5


class BcError(RuntimeError):
    """A BC call failed; the message says what to check."""


class HttpBcClient:
    def __init__(
        self,
        settings: Settings,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        missing = [
            name
            for name, value in (
                ("BC_TENANT_ID", settings.bc_tenant_id),
                ("BC_CLIENT_ID", settings.bc_client_id),
                ("BC_CLIENT_SECRET", settings.bc_client_secret.get_secret_value()),
                ("BC_ENVIRONMENT", settings.bc_environment),
                ("BC_COMPANY_NAME", settings.bc_company_name),
            )
            if not value
        ]
        if missing:
            raise BcError(f"Missing in backend\\.env for BC_MODE=sandbox: {', '.join(missing)}")
        self._settings = settings
        self._http = http or httpx.Client(timeout=60)
        self._sleep = sleep
        self._token: str | None = None
        self._company_id: str | None = None
        self._root = API_ROOT.format(
            tenant=settings.bc_tenant_id, environment=quote(settings.bc_environment)
        )

    # ------------------------------------------------------------------ BcClient

    def describe(self) -> str:
        return f"sandbox {self._settings.bc_environment} / {self._settings.bc_company_name}"

    def fetch(self, entity: BcEntity, modified_since: str | None = None) -> Iterator[BcRecord]:
        s = self._settings
        url: str | None = (
            f"{self._root}/api/{s.bc_api_publisher}/{s.bc_api_group}/{s.bc_api_version}"
            f"/companies({self.company_id()})/{entity}"
        )
        params: dict[str, str] | None = (
            {"$filter": f"lastModifiedDateTime gt {modified_since}"} if modified_since else None
        )
        while url:
            body = self._get(url, params)
            yield from body.get("value", [])
            url = body.get("@odata.nextLink")
            params = None  # the next link already carries the filter

    def local_currency(self) -> str | None:
        """BC's local currency code (standard API v2.0 companyInformation.currencyCode)."""
        url = f"{self._root}/api/v2.0/companies({self.company_id()})/companyInformation"
        values = self._get(url, None).get("value", [])
        code = str(values[0].get("currencyCode") or "") if values else ""
        return code or None

    # ------------------------------------------------------------------ helpers

    def company_id(self) -> str:
        """BC company SystemId, looked up once by name (standard API v2.0)."""
        if self._company_id is None:
            name = self._settings.bc_company_name.replace("'", "''")
            body = self._get(f"{self._root}/api/v2.0/companies", {"$filter": f"name eq '{name}'"})
            companies = body.get("value", [])
            if not companies:
                raise BcError(
                    f"Company '{self._settings.bc_company_name}' not found in environment "
                    f"{self._settings.bc_environment}: check BC_COMPANY_NAME"
                )
            self._company_id = str(companies[0]["id"])
        return self._company_id

    def _get(self, url: str, params: dict[str, str] | None) -> dict[str, Any]:
        return self._request("GET", url, params=params)

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        refreshed = False
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = self._http.request(
                method,
                url,
                params=params,
                json=json_body,
                headers={**self._headers(), **(headers or {})},
            )
            if response.status_code == 401 and not refreshed:
                self._token = None  # expired token: log in again once
                refreshed = True
                continue
            if response.status_code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                self._sleep(_retry_delay(response, attempt))
                continue
            if response.status_code >= 400:
                raise BcError(_describe_error(response))
            if not response.text:
                return {}
            body: dict[str, Any] = json.loads(response.text, parse_float=Decimal)
            return body
        raise BcError(f"BC kept answering busy after {MAX_ATTEMPTS} attempts: {url}")

    # ------------------------------------------------------------------ posting (B6a)

    def post_purchase_invoice(self, payload: dict[str, Any]) -> PostedDocument:
        """Creates the purchase invoice in BC (connector 1.4, postingRequests), and posts it
        when ERP_POST_MODE=post. GST and TDS are calculated by BC's India tax engine; a
        foreign-currency invoice uses BC's exchange rate (B6b)."""
        request = self._posting_request(
            payload["idempotency_key"], "PurchaseInvoice", self._bc_document(payload)
        )
        return _posted_document(request)

    def create_credit_memo(self, payload: dict[str, Any]) -> PostedDocument:
        """B6b: our debit note as a purchase credit memo applied to the posted invoice
        (connector 1.5)."""
        body = self._bc_document(payload) | {
            "vendorInvoiceNo": payload.get("vendor_invoice_no") or payload["debit_note_no"],
            "appliesToDocNo": payload["applies_to_posted_no"],
            "dueDate": "",
            "onHold": False,
        }
        request = self._posting_request(payload["idempotency_key"], "CreditMemo", body)
        return _posted_document(request)

    def post_customs_duty(self, payload: dict[str, Any]) -> PostedDocument:
        """B6b: the customs duty of an import: a purchase invoice to the customs vendor with
        an item charge spread over the goods received."""
        s = self._settings
        missing = [
            name
            for name, value in (
                ("BC_CUSTOMS_VENDOR_NO", s.bc_customs_vendor_no),
                ("BC_CUSTOMS_CHARGE_NO", s.bc_customs_charge_no),
            )
            if not value
        ]
        if missing:
            raise BcPostingError(
                f"Customs duty of Bill of Entry {payload.get('boe_no')}: set "
                f"{' and '.join(missing)} in backend\\.env"
            )
        if not payload.get("assignments"):
            raise BcPostingError(
                f"Customs duty of Bill of Entry {payload.get('boe_no')}: no goods receipt to "
                "spread it over; post it in BC by hand"
            )
        body = {
            "vendorNo": s.bc_customs_vendor_no,
            "vendorInvoiceNo": f"{payload['boe_no']}",
            "documentDate": payload.get("boe_date") or "",
            "postingDate": payload.get("posting_date") or "",
            "dueDate": "",
            "currencyCode": "",
            "locationCode": payload.get("location_code") or "",
            "onHold": False,
            "post": s.erp_post_mode == "post",
            "lines": [
                {"kind": "charge", "no": s.bc_customs_charge_no,
                 "description": payload.get("description") or "Customs duty",
                 "directUnitCost": payload["duty"],
                 "assignments": [{"receiptNo": a["receipt_no"],
                                  "receiptLineNo": a["receipt_line_no"], "share": a["share"]}
                                 for a in payload["assignments"]]}
            ],
        }  # fmt: skip
        request = self._posting_request(payload["idempotency_key"], "PurchaseInvoice", body)
        return _posted_document(request)

    def posting_request(self, key: str) -> dict[str, Any] | None:
        """B6b: the latest request with this key (a credit memo created in BC shows as Posted
        once an accountant has posted it)."""
        escaped = key.replace("'", "''")
        found = self._get(
            self._posting_url(), {"$filter": f"startswith(idempotencyKey,'{escaped}')"}
        )
        rows: list[dict[str, Any]] = [
            r for r in found.get("value", []) if r.get("status") != "Failed"
        ]
        return rows[-1] if rows else None

    def set_payment_hold(self, payload: dict[str, Any]) -> PostedDocument:
        """On Hold on the posted invoice's vendor ledger entry (or lifted)."""
        request = self._posting_request(
            payload["idempotency_key"],
            "PaymentHold",
            {"postedNo": payload["posted_no"], "vendorNo": payload.get("vendor_no") or "",
             "hold": bool(payload.get("hold"))},
        )  # fmt: skip
        posted = str(request.get("postedDocumentNo") or payload["posted_no"])
        return PostedDocument(posted, posted)

    def _bc_document(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Our neutral payload as the connector's purchase invoice (or credit memo) request."""
        s = self._settings
        lines: list[dict[str, Any]] = []
        for line in payload.get("lines", []):
            dims = line.get("dimensions") or {}
            place = {
                "locationCode": dims.get("location_code") or "",
                "dimension1": dims.get("dimension_1_code") or "",
                "dimension2": dims.get("dimension_2_code") or "",
            }
            no = line.get("invoice_line_no") or line.get("description")
            place |= _india(line)  # B6b: TDS section; Bill of Entry values of an import
            if line.get("receipt_no"):
                lines.append(
                    {"kind": "receipt", "receiptNo": line["receipt_no"],
                     "receiptLineNo": line["receipt_line_no"], "quantity": line["qty"],
                     "directUnitCost": line["unit_cost"], **_india(line),
                     # BC copies location and dimensions from the receipt; a person's choice wins
                     **(place if dims.get("manual") else {})}
                )  # fmt: skip
            elif line.get("type") == "charge":
                if not s.bc_item_charge_no:
                    raise BcPostingError(
                        f"Line {no} is a charge spread over receipts: set BC_ITEM_CHARGE_NO "
                        "(e.g. P-FREIGHT) in backend\\.env"
                    )
                lines.append(
                    {"kind": "charge", "no": s.bc_item_charge_no,
                     "description": line["description"], "directUnitCost": line["unit_cost"],
                     **place,
                     "assignments": [{"receiptNo": a["receipt_no"],
                                      "receiptLineNo": a["receipt_line_no"], "share": a["share"]}
                                     for a in line.get("assignments", [])]}
                )  # fmt: skip
            elif line.get("type") == "difference":  # B6b: billed, not received, recovered
                account = s.bc_difference_gl_account or s.bc_charge_gl_account
                if not account:
                    raise BcPostingError(
                        f"Line {no}: quantity not received (recovered by a debit note): set "
                        "BC_DIFFERENCE_GL_ACCOUNT in backend\\.env"
                    )
                lines.append(
                    {"kind": "gl", "no": account, "description": line["description"],
                     "quantity": line["qty"], "directUnitCost": line["unit_cost"],
                     "gstGroupCode": line.get("gst_group_code") or "",
                     "hsnSacCode": line.get("hsn") or "", **place}
                )  # fmt: skip
            elif line.get("item_no"):
                lines.append(
                    {"kind": "item", "no": line["item_no"], "description": line["description"],
                     "quantity": line["qty"], "directUnitCost": line["unit_cost"], **place}
                )  # fmt: skip
            else:
                account = line.get("gl_account_no") or s.bc_charge_gl_account
                if not account:
                    raise BcPostingError(
                        f"Line {no} ({line.get('description')}) has no PO line and no G/L account: "
                        "set BC_CHARGE_GL_ACCOUNT in backend\\.env"
                    )
                lines.append(
                    {"kind": "gl", "no": account, "description": line["description"],
                     "quantity": line["qty"], "directUnitCost": line["unit_cost"],
                     "gstGroupCode": line.get("gst_group_code") or "",
                     "hsnSacCode": line.get("hsn") or "", **place}
                )  # fmt: skip
        currency = (payload.get("currency") or "INR").upper()
        body: dict[str, Any] = {
            "vendorNo": payload["vendor_no"],
            "vendorInvoiceNo": payload.get("vendor_invoice_no") or "",
            "documentDate": payload.get("invoice_date") or "",
            "postingDate": payload.get("posting_date") or "",
            "dueDate": payload.get("due_date") or "",
            # B6b: '' = BC's local currency (INR); BC uses its own exchange rate
            "currencyCode": "" if currency == "INR" else currency,
            "locationCode": payload.get("location_code") or "",
            "onHold": bool(payload.get("payment_hold")),
            "post": s.erp_post_mode == "post",
            "lines": lines,
        }
        boe = payload.get("bill_of_entry")
        if boe:
            body["billOfEntry"] = {"no": boe["no"], "date": boe["date"], "value": boe["value"]}
        return body

    def _posting_url(self) -> str:
        s = self._settings
        return (
            f"{self._root}/api/{s.bc_api_publisher}/{s.bc_api_group}/{s.bc_api_version}"
            f"/companies({self.company_id()})/postingRequests"
        )

    def _posting_request(self, key: str, request_type: str, body: dict[str, Any]) -> dict[str, Any]:
        """Idempotent: a request already done in BC is returned as it is. A failed one is
        tried again as a new request (KEY#2, #3 ...) so the latest payload is used."""
        url = self._posting_url()
        escaped = key.replace("'", "''")
        earlier = self._get(url, {"$filter": f"startswith(idempotencyKey,'{escaped}')"})
        tries: list[dict[str, Any]] = list(earlier.get("value", []))
        for done in tries:
            if done.get("status") in ("Created", "Posted", "Done"):
                return done
        created = self._request(
            "POST",
            url,
            json_body={
                "idempotencyKey": key if not tries else f"{key}#{len(tries) + 1}",
                "requestType": request_type,
                "payload": json.dumps(body, default=str),
            },
        )
        request_id = created["id"]
        self._request("POST", f"{url}({request_id})/Microsoft.NAV.process")
        result = self._get(f"{url}({request_id})", None)
        if result.get("status") == "Failed":
            raise BcPostingError(f"BC refused it: {result.get('errorText') or 'no reason given'}")
        return result

    def posting_setup_checks(self) -> list[dict[str, Any]]:
        """Is BC ready for posting? (connector 1.4 postingSetupChecks)"""
        s = self._settings
        url = (
            f"{self._root}/api/{s.bc_api_publisher}/{s.bc_api_group}/{s.bc_api_version}"
            f"/companies({self.company_id()})/postingSetupChecks"
        )
        return list(self._get(url, None).get("value", []))

    # ------------------------------------------------------------------ webhooks (B0)

    def resource_path(self, entity: BcEntity) -> str:
        """What a webhook subscription watches: one of the connector's API entity sets."""
        s = self._settings
        return (
            f"/api/{s.bc_api_publisher}/{s.bc_api_group}/{s.bc_api_version}"
            f"/companies({self.company_id()})/{entity}"
        )

    def list_subscriptions(self) -> list[dict[str, Any]]:
        body = self._request("GET", self._subscriptions_url())
        return list(body.get("value", []))

    def create_subscription(
        self, entity: BcEntity, notification_url: str, client_state: str
    ) -> dict[str, Any]:
        """BC calls notification_url with a validation token before saying yes (handshake):
        the webhook listener must be running and reachable."""
        return self._request(
            "POST",
            self._subscriptions_url(),
            json_body={
                "notificationUrl": notification_url,
                "resource": self.resource_path(entity),
                "clientState": client_state,
            },
        )

    def renew_subscription(self, subscription: dict[str, Any]) -> dict[str, Any]:
        """Subscriptions expire after 3 days; a PATCH renews them (with another handshake)."""
        return self._request(
            "PATCH",
            self._subscription_url(subscription),
            json_body={
                "notificationUrl": subscription["notificationUrl"],
                "resource": subscription["resource"],
                "clientState": subscription.get("clientState", ""),
            },
            headers={"If-Match": str(subscription.get("@odata.etag", "*"))},
        )

    def delete_subscription(self, subscription: dict[str, Any]) -> None:
        self._request(
            "DELETE",
            self._subscription_url(subscription),
            headers={"If-Match": str(subscription.get("@odata.etag", "*"))},
        )

    def _subscriptions_url(self) -> str:
        s = self._settings
        return (
            f"{self._root}/api/{s.bc_api_publisher}/{s.bc_api_group}/{s.bc_api_version}"
            "/subscriptions"
        )

    def _subscription_url(self, subscription: dict[str, Any]) -> str:
        return f"{self._subscriptions_url()}('{subscription['subscriptionId']}')"

    def _headers(self) -> dict[str, str]:
        if self._token is None:
            self._token = self._login()
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}

    def _login(self) -> str:
        s = self._settings
        response = self._http.post(
            LOGIN_URL.format(tenant=s.bc_tenant_id),
            data={
                "grant_type": "client_credentials",
                "client_id": s.bc_client_id,
                "client_secret": s.bc_client_secret.get_secret_value(),
                "scope": SCOPE,
            },
        )
        if response.status_code != 200:
            raise BcError(
                "Login to Microsoft Entra failed: check BC_TENANT_ID, BC_CLIENT_ID and "
                f"BC_CLIENT_SECRET ({response.status_code}: {response.text[:200]})"
            )
        token: str = response.json()["access_token"]
        return token


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After", "")
    if retry_after.isdigit():
        return min(float(retry_after), 60.0)
    return float(min(2**attempt, 30))


def _describe_error(response: httpx.Response) -> str:
    hints = {
        401: "the app isn't allowed into BC: check admin consent and the Microsoft Entra "
        "Applications page in BC",
        403: "the app has no permission for this data: check its permission sets in BC",
        404: "API not found: is the connector extension published in this environment?",
    }
    hint = hints.get(response.status_code, "")
    return f"BC returned {response.status_code} for {response.url}. {hint} {response.text[:300]}"


def _india(line: dict[str, Any]) -> dict[str, Any]:
    """B6b: the line's TDS section, and for an import the Bill of Entry values."""
    out: dict[str, Any] = {}
    if line.get("tds_section"):
        out["tdsSection"] = line["tds_section"]
    if line.get("gst_assessable_value") is not None:
        out["gstAssessableValue"] = line["gst_assessable_value"]
        out["customDutyAmount"] = line.get("custom_duty_amount") or "0"
    return out


def _posted_document(request: dict[str, Any]) -> PostedDocument:
    posted = request.get("status") == "Posted"

    def amount(key: str) -> Decimal | None:
        value = request.get(key)
        return Decimal(str(value)) if posted and value is not None else None

    rate = request.get("exchangeRate")
    return PostedDocument(
        str(request.get("documentNo") or ""),
        str(request.get("postedDocumentNo") or ""),
        posted=posted,
        gst_amount=amount("gstAmount"),
        tds_amount=amount("tdsAmount"),
        exchange_rate=Decimal(str(rate)) if rate else None,
    )
