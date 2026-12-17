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
from app.integrations.bc.base import BcEntity, BcRecord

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
