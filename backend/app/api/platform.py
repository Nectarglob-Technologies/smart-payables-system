"""Platform endpoints: who am I, demo users, background jobs, the activity log and rules."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import CompanyDep, SessionDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.db import platform_sql as q
from app.jobs import queue
from app.rules import engine
from app.rules.service import RULE_KEYS, get_rule, list_rules
from app.services import audit

router = APIRouter(prefix="/api/v1", tags=["platform"])

AdminDep = Annotated[CurrentUser, Depends(require_roles("admin"))]
AuditReaderDep = Annotated[CurrentUser, Depends(require_roles("ap_manager", "finance_head"))]


# ------------------------------------------------------------------ users


class UserOut(BaseModel):
    email: str
    display_name: str
    roles: list[str]


class MeOut(UserOut):
    company: str


@router.get("/users", response_model=list[UserOut])
def users(session: SessionDep, company: CompanyDep) -> list[UserOut]:
    """The demo users, for the user switcher. (Local only: Stage B has real sign-in.)"""
    rows = session.execute(
        text(q.LIST_USERS), {"tenant_id": company.tenant_id, "company_id": company.company_id}
    )
    return [UserOut(email=r.email, display_name=r.display_name, roles=list(r.roles)) for r in rows]


@router.get("/me", response_model=MeOut)
def me(user: UserDep) -> MeOut:
    return MeOut(
        email=user.email,
        display_name=user.display_name,
        roles=sorted(user.roles),
        company=user.company.company_name,
    )


# ------------------------------------------------------------------ jobs


class JobOut(BaseModel):
    id: uuid.UUID
    job_type: str
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    last_error: str | None
    result: Any
    payload: Any


class ScheduleOut(BaseModel):
    name: str
    job_type: str
    interval_seconds: int
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None


class Queued(BaseModel):
    job_id: uuid.UUID | None
    message: str


@router.get("/jobs", response_model=list[JobOut])
def jobs(session: SessionDep, user: UserDep, limit: int = 100) -> list[JobOut]:
    rows = session.execute(
        text(q.LIST_JOBS), {"company_id": user.company.company_id, "limit": min(limit, 500)}
    )
    return [JobOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/jobs/schedules", response_model=list[ScheduleOut])
def schedules(session: SessionDep, user: UserDep) -> list[ScheduleOut]:
    rows = session.execute(text(q.LIST_SCHEDULES))
    return [ScheduleOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/jobs/schedules/{name}/run", response_model=Queued)
def run_schedule_now(name: str, session: SessionDep, user: AdminDep) -> Queued:
    """Runs a scheduled job now (A9), e.g. msme-check, exceptions-escalate, bc-webhooks."""
    row = session.execute(text(q.GET_SCHEDULE), {"name": name}).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"No schedule {name!r}: see /jobs/schedules")
    job_id = queue.enqueue(
        session,
        row.job_type,
        dict(row.payload or {}),
        company_id=user.company.company_id,
        created_by=user.id,
        dedupe_key=f"run-now:{name}",
    )
    audit.record(session, audit.actor_for(user), "job.run_now", "job_schedule", None,
                 after={"schedule": name})  # fmt: skip
    session.commit()
    if job_id is None:
        return Queued(job_id=None, message=f"{name} is already waiting or running")
    return Queued(job_id=job_id, message=f"{name} queued: the worker picks it up within seconds")


@router.post("/jobs/{job_id}/retry", response_model=Queued)
def retry_job(job_id: uuid.UUID, session: SessionDep, user: AdminDep) -> Queued:
    if not queue.retry_failed(session, job_id):
        raise HTTPException(status_code=409, detail="Only failed jobs can be retried")
    audit.record(session, audit.actor_for(user), "job.retried", "job", job_id)
    session.commit()
    return Queued(job_id=job_id, message="Queued again: the worker picks it up within seconds")


@router.post("/jobs/test", response_model=Queued)
def test_job(session: SessionDep, user: AdminDep, kind: Literal["echo", "fail"] = "echo") -> Queued:
    """Proves the worker runs ("echo") and shows retries ("fail", 2 quick attempts)."""
    job_id = queue.enqueue(
        session,
        f"test.{kind}",
        {"message": f"test from {user.display_name}"},
        company_id=user.company.company_id,
        created_by=user.id,
        max_attempts=1 if kind == "echo" else 2,
    )
    session.commit()
    return Queued(job_id=job_id, message=f"Test job queued ({kind})")


@router.post("/bc/sync-job", response_model=Queued)
def bc_sync_job(
    session: SessionDep,
    user: Annotated[CurrentUser, Depends(require_roles("ap_manager"))],
    mode: Literal["full", "delta"] = "delta",
) -> Queued:
    """Runs the BC sync in the background (the worker) instead of during the click."""
    job_id = queue.enqueue(
        session,
        "bc.sync",
        {"mode": mode},
        company_id=user.company.company_id,
        created_by=user.id,
        dedupe_key="bc.sync",
    )
    session.commit()
    if job_id is None:
        return Queued(job_id=None, message="A BC sync is already queued or running")
    return Queued(job_id=job_id, message="BC sync queued: see the Jobs tab")


# ------------------------------------------------------------------ activity (audit log)


class AuditOut(BaseModel):
    id: int
    occurred_at: datetime
    actor_type: str
    actor_name: str | None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    before_data: Any
    after_data: Any
    request_id: str | None


@router.get("/audit", response_model=list[AuditOut])
def audit_log(
    session: SessionDep,
    user: AuditReaderDep,
    action: str | None = None,
    actor_type: Literal["user", "system", "job"] | None = None,
    limit: int = 200,
) -> list[AuditOut]:
    rows = session.execute(
        text(q.LIST_AUDIT),
        {
            "company_id": user.company.company_id,
            "action_prefix": action or None,
            "actor_type": actor_type,
            "limit": min(limit, 1000),
        },
    )
    return [AuditOut.model_validate(r, from_attributes=True) for r in rows]


# ------------------------------------------------------------------ rules


class RuleOut(BaseModel):
    rule_key: str
    version: int
    is_default: bool
    engine: str
    inputs: list[str]
    outputs: list[str]
    rows: list[dict[str, str]]


class EvaluateIn(BaseModel):
    inputs: dict[str, Any]


class EvaluateOut(BaseModel):
    rule_key: str
    version: int
    engine: str
    result: Any


def _engine_name() -> str:
    return "GoRules ZEN" if engine.zen_available() else "built-in evaluator"


@router.get("/rules", response_model=list[RuleOut])
def rules(session: SessionDep, user: UserDep) -> list[RuleOut]:
    out = []
    for rule in list_rules(session, user.company.company_id):
        table = engine.decision_table(rule.content)
        inputs = table.get("inputs", [])
        outputs = table.get("outputs", [])
        rows = [
            {col["field"]: str(row.get(col["id"], "")) for col in [*inputs, *outputs]}
            for row in table.get("rules", [])
        ]
        out.append(
            RuleOut(
                rule_key=rule.rule_key,
                version=rule.version,
                is_default=rule.is_default,
                engine=_engine_name(),
                inputs=[c["field"] for c in inputs],
                outputs=[c["field"] for c in outputs],
                rows=rows,
            )
        )
    return out


@router.post("/rules/{rule_key}/evaluate", response_model=EvaluateOut)
def evaluate_rule(
    rule_key: str, body: EvaluateIn, session: SessionDep, user: UserDep
) -> EvaluateOut:
    """Try a rule with your own inputs (Rules tab): no data changes."""
    if rule_key not in RULE_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown rule '{rule_key}'")
    try:
        rule = get_rule(session, user.company.company_id, rule_key)
        result = engine.evaluate(rule.content, body.inputs)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except engine.RuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return EvaluateOut(
        rule_key=rule_key, version=rule.version, engine=_engine_name(), result=result
    )
