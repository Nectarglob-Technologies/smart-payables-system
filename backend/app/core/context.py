"""Per-request context and JSON helpers shared by the API, jobs and the audit log."""

import json
import uuid
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal
from typing import Any

# Set by the request-id middleware; the audit log stores it so one click can be traced.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)  # exact: never via float
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, set | frozenset):
        return sorted(value)
    raise TypeError(f"Not JSON serialisable: {type(value).__name__}")


def to_json(value: Any) -> str | None:
    """JSON text for jsonb columns (None stays None). Decimals become exact strings."""
    if value is None:
        return None
    return json.dumps(value, default=_default, ensure_ascii=False)
