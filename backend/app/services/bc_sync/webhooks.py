"""Near-real-time BC changes (B0): webhooks on the connector's APIs.

How it works:
1. We ask BC to watch each connector API (a "subscription"): BC calls our listener
   (scripts\\run_webhook.ps1, port 8001, reached through a Cloudflare tunnel) with a validation
   token, the listener echoes it back, and BC registers the subscription (the handshake).
2. When a vendor, order, receipt ... changes, BC posts a short notification ("vendors changed")
   to the listener, a few seconds later (BC groups quick changes). It carries the secret we
   gave BC (clientState), so a call from anyone else is ignored.
3. The listener queues one delta sync (waiting 10 seconds to collect more notifications). The
   sync reads only what changed, exactly as the 15-minute sync does.
4. Subscriptions expire after 3 days: the job "bc.webhooks" renews them every 6 hours, and
   moves them when the tunnel address changes. The regular delta sync keeps running as a safety
   net, and a daily full sync catches anything a notification missed.
"""

import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.integrations.bc.base import WEBHOOK_ENTITIES, BcEntity
from app.jobs.queue import enqueue
from app.services.bc_sync import sql as q
from app.services.bc_sync.sync import BcConnection

LISTENER_PATH = "/bc/webhook"
RENEW_BEFORE = timedelta(hours=36)  # renew when less than this is left (they last 3 days)
BATCH_SECONDS = 10  # notifications within this time share one sync


class SubscriptionApi(Protocol):
    """The part of HttpBcClient used here (a fake one in the tests)."""

    def company_id(self) -> str: ...

    def list_subscriptions(self) -> list[dict[str, Any]]: ...

    def create_subscription(
        self, entity: BcEntity, notification_url: str, client_state: str
    ) -> dict[str, Any]: ...

    def renew_subscription(self, subscription: dict[str, Any]) -> dict[str, Any]: ...

    def delete_subscription(self, subscription: dict[str, Any]) -> None: ...


class WebhookSetupError(RuntimeError):
    """Webhooks can't be used with the current settings; the message says what to set."""


def notification_url(settings: Settings) -> str:
    base = settings.bc_webhook_url.strip().rstrip("/")
    if not base.startswith("https://"):
        raise WebhookSetupError(
            "BC_WEBHOOK_URL must be a public https:// address (your Cloudflare tunnel)"
        )
    return base + LISTENER_PATH


def client_state(settings: Settings) -> str:
    secret = settings.bc_webhook_secret.get_secret_value()
    if len(secret) < 16:
        raise WebhookSetupError("Set BC_WEBHOOK_SECRET in backend\\.env (16+ random characters)")
    return secret


def webhooks_enabled(settings: Settings) -> bool:
    return settings.bc_mode == "sandbox" and bool(settings.bc_webhook_url.strip())


# ------------------------------------------------------------------ notifications


def handle_notification(
    session: Session, settings: Settings, connection: BcConnection, body: dict[str, Any]
) -> dict[str, Any]:
    """A notification from BC: checks the secret, then queues one delta sync."""
    expected = client_state(settings)
    items = body.get("value") or []
    trusted = [
        item for item in items if hmac.compare_digest(str(item.get("clientState", "")), expected)
    ]
    if not trusted:
        return {"accepted": 0, "ignored": len(items)}
    session.execute(text(q.WEBHOOK_RECEIVED), {"connection_id": connection.id})
    job_id = enqueue(
        session,
        "bc.sync",
        {"mode": "delta", "reason": "webhook", "resources": _entities(trusted)},
        company_id=connection.company_id,
        dedupe_key="bc-sync:webhook",
        delay_seconds=BATCH_SECONDS,
    )
    return {
        "accepted": len(trusted),
        "ignored": len(items) - len(trusted),
        "sync_queued": job_id is not None,  # False: one is already waiting
    }


def _entities(items: list[dict[str, Any]]) -> list[str]:
    names = {str(item.get("resource", "")).rstrip("/").rsplit("/", 1)[-1] for item in items}
    return sorted(n for n in names if n)


# ------------------------------------------------------------------ subscriptions


def ensure_subscriptions(
    session: Session,
    settings: Settings,
    connection: BcConnection,
    api: SubscriptionApi,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Every watched API has one live subscription to our current listener address."""
    now = now or datetime.now(UTC)
    url, state = notification_url(settings), client_state(settings)
    company = api.company_id().lower()
    existing = api.list_subscriptions()
    report: list[dict[str, Any]] = []
    for entity in WEBHOOK_ENTITIES:
        mine = [s for s in existing if _watches(s, company, entity)]
        current = next((s for s in mine if s.get("notificationUrl") == url), None)
        line: dict[str, Any] = {"entity": str(entity)}
        try:
            for old in mine:
                if old is not current:  # an earlier tunnel address
                    api.delete_subscription(old)
                    line["moved"] = True
            if current is None:
                current = api.create_subscription(entity, url, state)
                line["action"] = "created"
            elif _expires(current) - now < RENEW_BEFORE:
                current = api.renew_subscription(current)
                line["action"] = "renewed"
            else:
                line["action"] = "ok"
            line["expires"] = current.get("expirationDateTime")
        except Exception as exc:
            line["action"] = "failed"
            line["error"] = str(exc)[:300]
        report.append(line)
    _save_state(session, connection, report)
    failed = [r["entity"] for r in report if r["action"] == "failed"]
    return {"subscriptions": report, "failed": failed}


def remove_subscriptions(session: Session, connection: BcConnection, api: SubscriptionApi) -> int:
    """Stops all our webhooks in BC (polling continues)."""
    company = api.company_id().lower()
    removed = 0
    for subscription in api.list_subscriptions():
        if any(_watches(subscription, company, e) for e in WEBHOOK_ENTITIES):
            api.delete_subscription(subscription)
            removed += 1
    _save_state(session, connection, [])
    return removed


def _watches(subscription: dict[str, Any], company_id: str, entity: BcEntity) -> bool:
    resource = str(subscription.get("resource", "")).rstrip("/").lower()
    return f"companies({company_id})" in resource and resource.endswith(f"/{entity}".lower())


def _expires(subscription: dict[str, Any]) -> datetime:
    value = str(subscription.get("expirationDateTime") or "")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)  # unknown: renew
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _save_state(session: Session, connection: BcConnection, report: list[dict[str, Any]]) -> None:
    session.execute(
        text(q.WEBHOOK_STATE),
        {"connection_id": connection.id, "subscriptions": json.dumps(report, default=str)},
    )
