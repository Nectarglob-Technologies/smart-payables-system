"""The real BC client, against a mocked BC (httpx.MockTransport): no network needed."""

import json
from decimal import Decimal

import httpx
import pytest

from app.core.config import Settings
from app.integrations.bc.base import BcEntity
from app.integrations.bc.http import BcError, HttpBcClient

COMPANY_ID = "11111111-2222-3333-4444-555555555555"


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # ignore your backend\.env
        bc_mode="sandbox",
        bc_tenant_id="contoso.onmicrosoft.com",
        bc_client_id="00000000-0000-0000-0000-00000000c1d0",
        bc_client_secret="secret",  # type: ignore[arg-type]
        bc_environment="BC-Project2-Dev",
        bc_company_name="Smart Payables Test Co",
    )


class FakeBc:
    """Answers like BC: token, companies, two pages of vendors; can fail the first N calls."""

    def __init__(self, busy_first: int = 0) -> None:
        self.busy_first = busy_first
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if "login.microsoftonline.com" in url:
            return httpx.Response(200, json={"access_token": "token-1"})
        if self.busy_first > 0:
            self.busy_first -= 1
            return httpx.Response(429, headers={"Retry-After": "1"})
        if "/api/v2.0/companies" in url:
            return httpx.Response(200, json={"value": [{"id": COMPANY_ID}]})
        if "page=2" in url:
            return httpx.Response(
                200, text=json.dumps({"value": [{"number": "V2", "amount": 0.1}]})
            )
        next_link = url.split("?")[0] + "?page=2"
        return httpx.Response(200, json={"value": [{"number": "V1"}], "@odata.nextLink": next_link})


def _client(bc: FakeBc) -> HttpBcClient:
    return HttpBcClient(
        _settings(), http=httpx.Client(transport=httpx.MockTransport(bc)), sleep=lambda _: None
    )


def test_reads_all_pages_with_decimal_numbers() -> None:
    bc = FakeBc()
    records = list(_client(bc).fetch(BcEntity.VENDORS))
    assert [r["number"] for r in records] == ["V1", "V2"]
    assert records[1]["amount"] == Decimal("0.1")
    vendor_call = next(c for c in bc.calls if "/vendors" in str(c.url))
    assert f"companies({COMPANY_ID})/vendors" in str(vendor_call.url)
    assert "/api/smartpayables/ap/v1.0/" in str(vendor_call.url)
    assert vendor_call.headers["Authorization"] == "Bearer token-1"


def test_delta_sends_filter() -> None:
    bc = FakeBc()
    list(_client(bc).fetch(BcEntity.VENDORS, "2026-12-01T09:00:00.000000Z"))
    first_vendor_call = next(c for c in bc.calls if "/vendors" in str(c.url))
    assert (
        first_vendor_call.url.params["$filter"]
        == "lastModifiedDateTime gt 2026-12-01T09:00:00.000000Z"
    )


def test_retries_when_busy() -> None:
    bc = FakeBc(busy_first=2)
    assert len(list(_client(bc).fetch(BcEntity.VENDORS))) == 2


def test_missing_settings_are_named() -> None:
    with pytest.raises(BcError, match="BC_CLIENT_SECRET"):
        HttpBcClient(
            Settings(_env_file=None, bc_mode="sandbox", bc_tenant_id="t", bc_client_id="c")
        )


def test_unknown_company_explains_itself() -> None:
    def no_company(request: httpx.Request) -> httpx.Response:
        if "login" in str(request.url):
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(200, json={"value": []})

    client = HttpBcClient(_settings(), http=httpx.Client(transport=httpx.MockTransport(no_company)))
    with pytest.raises(BcError, match="BC_COMPANY_NAME"):
        list(client.fetch(BcEntity.VENDORS))


class SubscriptionBc:
    """BC's subscriptions API: records what is sent, answers like BC."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if "login.microsoftonline.com" in url:
            return httpx.Response(200, json={"access_token": "token-1"})
        if "/api/v2.0/companies" in url:
            return httpx.Response(200, json={"value": [{"id": COMPANY_ID}]})
        if request.method == "DELETE":
            return httpx.Response(204)
        body = json.loads(request.content) if request.content else {}
        return httpx.Response(
            200 if request.method != "POST" else 201,
            json={
                "subscriptionId": "sub-1",
                "expirationDateTime": "2026-12-18T10:00:00Z",
                "@odata.etag": 'W/"1"',
                **body,
            },
        )


def test_webhook_subscription_calls() -> None:
    """B0: create, renew (PATCH with If-Match) and delete go to the connector's subscriptions."""
    bc = SubscriptionBc()
    client = HttpBcClient(
        _settings(), http=httpx.Client(transport=httpx.MockTransport(bc)), sleep=lambda _: None
    )
    created = client.create_subscription(
        BcEntity.VENDORS, "https://hooks.example.com/bc/webhook", "s3cret-state-value"
    )
    post = next(c for c in bc.calls if c.method == "POST" and "subscriptions" in str(c.url))
    assert str(post.url).endswith("/api/smartpayables/ap/v1.0/subscriptions")
    sent = json.loads(post.content)
    assert sent["resource"] == f"/api/smartpayables/ap/v1.0/companies({COMPANY_ID})/vendors"
    assert sent["clientState"] == "s3cret-state-value"
    client.renew_subscription(created)
    patch = next(c for c in bc.calls if c.method == "PATCH")
    assert str(patch.url).endswith("/subscriptions('sub-1')")
    assert patch.headers["If-Match"] == 'W/"1"'
    client.delete_subscription(created)
    assert any(c.method == "DELETE" for c in bc.calls)
