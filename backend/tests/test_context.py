"""JSON for jsonb columns and the audit log: exact money, ids and dates."""

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.core.context import new_request_id, to_json
from app.core.users import DEMO_USERS, ROLES
from app.jobs.queue import RETRY_DELAYS


def test_to_json_keeps_money_exact() -> None:
    value = {"amount": Decimal("127440.10"), "id": uuid.UUID(int=1), "on": date(2026, 12, 5)}
    data = json.loads(to_json(value) or "")
    assert data == {
        "amount": "127440.10",
        "id": "00000000-0000-0000-0000-000000000001",
        "on": "2026-12-05",
    }
    assert to_json(None) is None
    assert json.loads(to_json(datetime(2026, 1, 1, tzinfo=UTC)) or "").startswith("2026-01-01T")


def test_request_ids_are_unique() -> None:
    assert len({new_request_id() for _ in range(100)}) == 100


def test_demo_users_only_use_known_roles() -> None:
    for _, _, roles in DEMO_USERS:
        assert set(roles) <= set(ROLES)


def test_retry_delays_grow() -> None:
    assert list(RETRY_DELAYS) == sorted(RETRY_DELAYS)
