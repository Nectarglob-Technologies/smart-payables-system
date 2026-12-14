"""Approvals and debit notes endpoints (A7)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import SessionDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.services import audit
from app.services.approvals import service
from app.services.approvals import sql as q
from app.services.approvals.pdf import render_debit_note

router = APIRouter(prefix="/api/v1", tags=["approvals"])


class ApprovalRow(BaseModel):
    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    amount: Decimal
    status: str
    requested_at: datetime
    completed_at: datetime | None
    approver_role: str | None
    due_at: datetime | None
    step_decision: str | None
    acted_by_name: str | None
    invoice_no: str | None
    vendor_name: str | None
    debit_note_no: str | None


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject", "send_back"]
    comment: str | None = None


class DebitNoteRow(BaseModel):
    id: uuid.UUID
    debit_note_no: str
    debit_note_date: date
    reason_summary: str
    total_amount: Decimal
    status: str
    erp_credit_memo_no: str | None
    sent_to_vendor_at: datetime | None
    vendor_name: str
    invoice_no: str | None
    invoice_id: uuid.UUID
    vendor_credit_note_no: str | None = None
    vendor_credit_note_date: date | None = None


class Done(BaseModel):
    ok: bool = True
    message: str


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except service.ApprovalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/approvals", response_model=list[ApprovalRow])
def approvals(
    session: SessionDep, user: UserDep, scope: Literal["mine", "pending", "done"] = "mine"
) -> list[ApprovalRow]:
    return [
        ApprovalRow.model_validate(r, from_attributes=True)
        for r in service.list_approvals(session, user, scope)
    ]


@router.get("/approvals/{request_id}")
def approval_detail(request_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    data: dict[str, Any] = _run(service.detail, session, user, request_id)
    return data


@router.post("/approvals/{request_id}/decide", response_model=Done)
def decide(request_id: uuid.UUID, body: DecisionIn, session: SessionDep, user: UserDep) -> Done:
    message = _run(service.decide, session, user, request_id, body.decision, body.comment)
    session.commit()
    return Done(message=message)


@router.get("/debit-notes", response_model=list[DebitNoteRow])
def debit_notes(session: SessionDep, user: UserDep, limit: int = 200) -> list[DebitNoteRow]:
    rows = session.execute(
        text(q.LIST_DEBIT_NOTES), {"company_id": user.company.company_id, "limit": min(limit, 1000)}
    )
    return [DebitNoteRow.model_validate(r, from_attributes=True) for r in rows]


@router.get("/debit-notes/{debit_note_id}")
def debit_note(debit_note_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    data: dict[str, Any] = _run(service.debit_note_detail, session, user.company, debit_note_id)
    return data


@router.get("/debit-notes/{debit_note_id}/pdf")
def debit_note_pdf(debit_note_id: uuid.UUID, session: SessionDep, user: UserDep) -> Response:
    note = _run(service.debit_note_detail, session, user.company, debit_note_id)
    name = str(note["debit_note_no"]).replace("/", "-")
    return Response(
        render_debit_note(note),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}.pdf"'},
    )


@router.post("/debit-notes/{debit_note_id}/sent", response_model=Done)
def debit_note_sent(
    debit_note_id: uuid.UUID,
    session: SessionDep,
    user: Annotated[CurrentUser, Depends(require_roles("ap_manager", "purchase"))],
) -> Done:
    row = session.execute(
        text(q.MARK_SENT), {"debit_note_id": debit_note_id, "company_id": user.company.company_id}
    ).first()
    if row is None:
        raise HTTPException(
            status_code=409, detail="Only a debit note posted to BC can be marked as sent"
        )
    audit.record(session, audit.actor_for(user), "debit_note.sent", "debit_note", debit_note_id)
    session.commit()
    return Done(message="Marked as sent to the vendor")
