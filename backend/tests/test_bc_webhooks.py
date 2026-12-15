"""BC webhooks (B0): notifications and keeping subscriptions alive, without a database."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.integrations.bc.base import WEBHOOK_ENTITIES, BcEntity
from app.services.bc_sync import webhooks
from app.services.bc_sync.sync import BcConnection

COMPANY = "11111111-2222-3333-4444-555555555555"
SECRET = "a-long-random-secret-value"  # noqa: S105 (test value)
URL = "https://hooks.example.com"
CONNECTION = BcConnection(uuid.uuid4(), uuid.uuid4(), "Test", "sandbox")


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "bc_mode": "sandbox",
        "bc_webhook_url": URL,
        "bc_webhook_secret": SECRET,
    }
    return Settings(**(values | overrides))


class StubSession:
    """Records SQL; enqueue() gets a new job id back."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self.statements.append((str(statement), params or {}))
        return SimpleNamespace(first=lambda: SimpleNamespace(id=uuid.uuid4()))


class StubApi:
    def __init__(self, existing: list[dict[str, Any]]) -> None:
        self.existing = existing
        self.created: list[str] = []
        self.renewed: list[str] = []
        self.deleted: list[str] = []

    def company_id(self) -> str:
        return COMPANY

    def list_subscriptions(self) -> list[dict[str, Any]]:
        return self.existing

    def create_subscription(self, entity: BcEntity, url: str, state: str) -> dict[str, Any]:
        self.created.append(str(entity))
        return {"expirationDateTime": "2026-12-18T10:00:00Z"}

    def renew_subscription(self, sub: dict[str, Any]) -> dict[str, Any]:
        self.renewed.append(sub["resource"])
        return sub

    def delete_subscription(self, sub: dict[str, Any]) -> None:
        self.deleted.append(sub["notificationUrl"])


def _sub(entity: BcEntity, url: str, expires: str) -> dict[str, Any]:
    return {
        "subscriptionId": str(uuid.uuid4()),
        "resource": f"/api/smartpayables/ap/v1.0/companies({COMPANY})/{entity}",
        "notificationUrl": url,
        "expirationDateTime": expires,
    }


def test_notification_with_our_secret_queues_one_sync() -> None:
    session = StubSession()
    body = {"value": [{"clientState": SECRET, "resource": f"companies({COMPANY})/vendors"}]}
    result = webhooks.handle_notification(session, _settings(), CONNECTION, body)  # type: ignore[arg-type]
    assert result == {"accepted": 1, "ignored": 0, "sync_queued": True}
    enqueue = next(p for _, p in session.statements if "dedupe_key" in p)
    assert enqueue["dedupe_key"] == "bc-sync:webhook"
    assert '"vendors"' in enqueue["payload"]


def test_notification_without_our_secret_is_ignored() -> None:
    session = StubSession()
    body = {"value": [{"clientState": "someone-else", "resource": "x/vendors"}]}
    result = webhooks.handle_notification(session, _settings(), CONNECTION, body)  # type: ignore[arg-type]
    assert result == {"accepted": 0, "ignored": 1}
    assert session.statements == []


def test_settings_are_checked() -> None:
    with pytest.raises(webhooks.WebhookSetupError):
        webhooks.notification_url(_settings(bc_webhook_url="http://insecure.example.com"))
    with pytest.raises(webhooks.WebhookSetupError):
        webhooks.client_state(_settings(bc_webhook_secret="short"))
    assert not webhooks.webhooks_enabled(_settings(bc_mode="fake"))
    assert not webhooks.webhooks_enabled(_settings(bc_webhook_url=""))


def test_subscriptions_are_created_renewed_and_moved() -> None:
    now = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    listener = URL + webhooks.LISTENER_PATH
    api = StubApi(
        [
            _sub(BcEntity.VENDORS, listener, "2026-12-19T09:00:00Z"),  # plenty left: ok
            _sub(BcEntity.ITEMS, listener, "2026-12-16T20:00:00Z"),  # 10 hours left: renew
            _sub(BcEntity.PURCHASE_ORDERS, "https://old-tunnel.example.com/bc/webhook", "x"),
            _sub(BcEntity.VENDORS, listener, "2026-12-19T09:00:00Z") | {"resource": "other"},
        ]
    )
    report = webhooks.ensure_subscriptions(StubSession(), _settings(), CONNECTION, api, now)  # type: ignore[arg-type]
    actions = {line["entity"]: line["action"] for line in report["subscriptions"]}
    assert actions["vendors"] == "ok"
    assert actions["items"] == "renewed"
    assert actions["purchaseOrders"] == "created"  # moved from the old tunnel address
    assert api.deleted == ["https://old-tunnel.example.com/bc/webhook"]
    assert set(api.created) == {str(e) for e in WEBHOOK_ENTITIES} - {"vendors", "items"}
    assert report["failed"] == []


def test_a_failing_subscription_is_reported_not_raised() -> None:
    class Failing(StubApi):
        def create_subscription(self, entity: BcEntity, url: str, state: str) -> dict[str, Any]:
            raise RuntimeError("handshake failed")

    report = webhooks.ensure_subscriptions(StubSession(), _settings(), CONNECTION, Failing([]))  # type: ignore[arg-type]
    assert len(report["failed"]) == len(WEBHOOK_ENTITIES)
    assert "handshake failed" in report["subscriptions"][0]["error"]
