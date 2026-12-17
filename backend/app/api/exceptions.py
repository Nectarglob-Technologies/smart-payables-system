"""Exceptions endpoints (A5): the work queues, decisions on duplicates and bank changes."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from app.api.deps import SessionDep, SettingsDep, UserDep
from app.integrations.bank.factory import get_bank_verifier
from app.services.exceptions import ageing, service

router = APIRouter(prefix="/api/v1", tags=["exceptions"])


class ExceptionRow(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    exception_type: str
    severity: str
    status: str
    summary: str
    assigned_role: str | None
    assigned_user_name: str | None
    sla_due_at: datetime | None
    created_at: datetime
    resolved_at: datetime | None
    resolution_code: str | None
    resolution_label: str | None = None  # B3
    team_label: str | None = None  # B3
    escalation_level: int = 0
    invoice_no: str | None
    grand_total: Decimal | None
    invoice_status: str
    vendor_name: str | None


class Note(BaseModel):
    note: str | None = None


class CloseIn(BaseModel):
    note: str | None = None
    reason_code: str | None = None  # B3: from GET /exceptions/{id} "reasons"


class ReassignIn(BaseModel):
    role: str
    user_id: uuid.UUID | None = None
    note: str | None = None


class CommentIn(BaseModel):
    body: str


class DuplicateDecision(BaseModel):
    candidate_id: uuid.UUID
    decision: Literal["duplicate", "not_duplicate"]
    note: str | None = None


class BankCheckIn(BaseModel):
    account_no: str
    ifsc: str


class BankDecision(BaseModel):
    decision: Literal["genuine", "fraud"]
    method: Literal["phone_callback", "bank_verification", "vendor_portal", "other"] | None = None
    note: str | None = None


class VarianceDecision(BaseModel):
    decision: Literal["accept", "debit_note", "wait_for_receipt"]
    note: str | None = None


class Done(BaseModel):
    ok: bool = True
    message: str


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except service.ExceptionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/exceptions", response_model=list[ExceptionRow])
def list_exceptions(
    session: SessionDep, user: UserDep, scope: Literal["mine", "open", "closed", "all"] = "mine"
) -> list[ExceptionRow]:
    rows = service.list_exceptions(session, user, scope)
    return [ExceptionRow.model_validate(r, from_attributes=True) for r in rows]


@router.get("/exceptions/{exception_id}")
def exception_detail(exception_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    data: dict[str, Any] = _run(service.detail, session, user, exception_id)
    return data


@router.post("/exceptions/{exception_id}/take", response_model=Done)
def take(exception_id: uuid.UUID, session: SessionDep, user: UserDep) -> Done:
    _run(service.take, session, user, exception_id)
    session.commit()
    return Done(message="Assigned to you")


@router.post("/exceptions/{exception_id}/comments", response_model=Done)
def comment(exception_id: uuid.UUID, body: CommentIn, session: SessionDep, user: UserDep) -> Done:
    _run(service.comment, session, user, exception_id, body.body)
    session.commit()
    return Done(message="Comment added")


@router.post("/exceptions/{exception_id}/resolve", response_model=Done)
def resolve(exception_id: uuid.UUID, body: CloseIn, session: SessionDep, user: UserDep) -> Done:
    _run(service.close, session, user, exception_id, "resolved", body.note, body.reason_code)
    session.commit()
    return Done(message="Resolved: the invoice will be checked again")


@router.post("/exceptions/{exception_id}/waive", response_model=Done)
def waive(exception_id: uuid.UUID, body: CloseIn, session: SessionDep, user: UserDep) -> Done:
    _run(service.close, session, user, exception_id, "waived", body.note, body.reason_code)
    session.commit()
    return Done(message="Waived")


@router.post("/exceptions/{exception_id}/reassign", response_model=Done)
def reassign(exception_id: uuid.UUID, body: ReassignIn, session: SessionDep, user: UserDep) -> Done:
    """B3: pass it to another team, or to one person in a team."""
    _run(service.reassign, session, user, exception_id, body.role, body.user_id, body.note)
    session.commit()
    return Done(message="Passed on")


@router.get("/exceptions-ageing")
def ageing_report(
    session: SessionDep, user: UserDep, status: Literal["open", "closed"] = "open", days: int = 90
) -> dict[str, Any]:
    """B3: open exceptions by age (0-2, 3-7, 8-15, 16-30, over 30 days) per team and type,
    overdue first, time held per team; closed ones (last `days`) also by reason."""
    return ageing.report(session, user.company, status, days)


@router.get("/exceptions-ageing.csv")
def ageing_csv(
    session: SessionDep, user: UserDep, status: Literal["open", "closed"] = "open", days: int = 90
) -> Response:
    data = ageing.report(session, user.company, status, days)
    return Response(
        ageing.to_csv(data["rows"]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="exception-ageing-{status}.csv"'},
    )


@router.post("/exceptions/{exception_id}/reject-invoice", response_model=Done)
def reject_invoice(exception_id: uuid.UUID, body: Note, session: SessionDep, user: UserDep) -> Done:
    _run(service.reject_invoice, session, user, exception_id, body.note)
    session.commit()
    return Done(message="Invoice rejected")


@router.post("/exceptions/{exception_id}/duplicate-decision", response_model=Done)
def duplicate_decision(
    exception_id: uuid.UUID, body: DuplicateDecision, session: SessionDep, user: UserDep
) -> Done:
    _run(
        service.decide_duplicate,
        session,
        user,
        exception_id,
        body.candidate_id,
        body.decision,
        body.note,
    )
    session.commit()
    if body.decision == "duplicate":
        return Done(message="Marked as duplicate: it won't be paid")
    return Done(message="Not a duplicate: the invoice carries on")


@router.post("/exceptions/{exception_id}/bank-verify")
def bank_verify(
    exception_id: uuid.UUID,
    body: BankCheckIn,
    session: SessionDep,
    settings: SettingsDep,
    user: UserDep,
) -> dict[str, Any]:
    result: dict[str, Any] = _run(
        service.verify_bank,
        session,
        user,
        exception_id,
        body.account_no,
        body.ifsc,
        verifier=get_bank_verifier(settings),
        bank_key=settings.bank_hash_key_bytes(),
    )
    session.commit()
    return result


@router.post("/exceptions/{exception_id}/bank-decision", response_model=Done)
def bank_decision(
    exception_id: uuid.UUID, body: BankDecision, session: SessionDep, user: UserDep
) -> Done:
    _run(service.decide_bank, session, user, exception_id, body.decision, body.method, body.note)
    session.commit()
    if body.decision == "genuine":
        return Done(message="Account verified: payment hold lifted")
    return Done(message="Rejected as fraud: the invoice is rejected")


@router.post("/exceptions/{exception_id}/variance-decision", response_model=Done)
def variance_decision(
    exception_id: uuid.UUID, body: VarianceDecision, session: SessionDep, user: UserDep
) -> Done:
    result = _run(service.decide_variance, session, user, exception_id, body.decision, body.note)
    session.commit()
    return Done(message=result["message"])


@router.post("/exceptions/{exception_id}/retry-posting", response_model=Done)
def retry_posting(exception_id: uuid.UUID, body: Note, session: SessionDep, user: UserDep) -> Done:
    _run(service.retry_posting, session, user, exception_id, body.note)
    session.commit()
    return Done(message="Posting again")


@router.post("/invoices/{invoice_id}/recheck", response_model=Done)
def recheck(invoice_id: uuid.UUID, session: SessionDep, user: UserDep) -> Done:
    if not user.has_any_role("ap_manager", "tax", "vendor_master"):
        raise HTTPException(
            status_code=403, detail="Needs one of these roles: ap_manager, tax, vendor_master"
        )
    _run(service.recheck, session, user, invoice_id)
    session.commit()
    return Done(message="Checking again")
