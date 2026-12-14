"""The audit log: one call per action, from every feature.

    audit.record(session, actor_for(user), "invoice.approved", "invoice", invoice_id,
                 before={"status": "pending_approval"}, after={"status": "approved"})

Writes to pay.audit_log, which the database keeps append-only (the app role can't update or
delete it). The row joins the caller's transaction: if the action rolls back, so does its
audit entry, so the log never claims something that didn't happen.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.context import request_id_var, to_json
from app.core.users import CompanyContext, CurrentUser
from app.db import platform_sql as q

ActorType = Literal["user", "system", "job"]


@dataclass(frozen=True)
class Actor:
    actor_type: ActorType
    user_id: uuid.UUID | None
    company: CompanyContext


def actor_for(user: CurrentUser) -> Actor:
    return Actor("user", user.id, user.company)


def system_actor(company: CompanyContext, actor_type: ActorType = "system") -> Actor:
    return Actor(actor_type, None, company)


def record(
    session: Session,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    *,
    before: Any = None,
    after: Any = None,
) -> int:
    """Adds one audit entry and returns its id. action is "area.verb", e.g. "bc.sync"."""
    return int(
        session.execute(
            text(q.INSERT_AUDIT),
            {
                "tenant_id": actor.company.tenant_id,
                "company_id": actor.company.company_id,
                "actor_type": actor.actor_type,
                "actor_user_id": actor.user_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "before_data": to_json(before),
                "after_data": to_json(after),
                "request_id": request_id_var.get(),
            },
        ).scalar_one()
    )
