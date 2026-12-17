"""Resolution workbench endpoints (B2): settle an invoice's matching differences."""

import uuid
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import SessionDep, UserDep
from app.services.matching import workbench

router = APIRouter(prefix="/api/v1", tags=["workbench"])


class Decision(BaseModel):
    variance_id: uuid.UUID
    action: Literal["accept", "debit_note", "wait_for_receipt"]
    note: str | None = Field(default=None, max_length=500)


class Decisions(BaseModel):
    decisions: list[Decision] = Field(min_length=1, max_length=200)


class ReceiptPick(BaseModel):
    receipt_line_id: uuid.UUID
    qty: float = Field(gt=0)


class ReceiptPicks(BaseModel):
    picks: list[ReceiptPick] = Field(default_factory=list, max_length=100)


class ChargeAssignment(BaseModel):
    receipt_line_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    basis: Literal["value", "quantity"] = "value"
    treatment: Literal["item_charge", "gl_account"] = "item_charge"


def _run[T](fn: Callable[..., T], *args: Any) -> T:
    try:
        return fn(*args)
    except workbench.WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/invoices/{invoice_id}/workbench")
def get_workbench(invoice_id: uuid.UUID, session: SessionDep, user: UserDep) -> dict[str, Any]:
    """Lines, PO lines, receipts (with what's still open), the match, differences and the
    actions allowed for each, charges and totals."""
    return _run(workbench.view, session, user.company, invoice_id)


@router.post("/invoices/{invoice_id}/workbench/decisions")
def decide(
    invoice_id: uuid.UUID, body: Decisions, session: SessionDep, user: UserDep
) -> dict[str, Any]:
    result = _run(
        workbench.decide, session, user, invoice_id, [d.model_dump() for d in body.decisions]
    )
    session.commit()
    return result


@router.put("/invoices/{invoice_id}/lines/{line_no}/receipts")
def set_receipts(
    invoice_id: uuid.UUID, line_no: int, body: ReceiptPicks, session: SessionDep, user: UserDep
) -> dict[str, Any]:
    """Match the line to these receipt lines and quantities ([] = automatic again)."""
    picks = [{"receipt_line_id": p.receipt_line_id, "qty": str(p.qty)} for p in body.picks]
    _run(workbench.set_receipts, session, user, invoice_id, line_no, picks)
    session.commit()
    return {"ok": True, "message": "Matching again with your choice"}


@router.put("/invoices/{invoice_id}/lines/{line_no}/charge")
def assign_charge(
    invoice_id: uuid.UUID,
    line_no: int,
    body: ChargeAssignment,
    session: SessionDep,
    user: UserDep,
) -> dict[str, Any]:
    """Spread a charge line over receipt lines of any vendor ([] = remove)."""
    shares = _run(
        workbench.assign_charge,
        session,
        user,
        invoice_id,
        line_no,
        [str(i) for i in body.receipt_line_ids],
        body.basis,
        body.treatment,
    )
    session.commit()
    return {"ok": True, "shares": shares}


class DimensionsIn(BaseModel):
    location_code: str | None = None
    dimension_1_code: str | None = None
    dimension_2_code: str | None = None


@router.put("/invoices/{invoice_id}/lines/{line_no}/dimensions")
def set_dimensions(
    invoice_id: uuid.UUID, line_no: int, body: DimensionsIn, session: SessionDep, user: UserDep
) -> list[dict[str, Any]]:
    """B4b: Division / Location for the whole line; all empty = work it out again."""
    from app.services.matching import dimensions

    try:
        rows = dimensions.set_line(session, user, invoice_id, line_no, body.model_dump())
    except dimensions.DimensionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    session.commit()
    return rows


@router.get("/receipts/search")
def search_receipts(
    session: SessionDep, user: UserDep, q: str = "", limit: int = 50
) -> list[dict[str, Any]]:
    """Receipt lines of any vendor (receipt no., challan, PO, vendor or item) for charges."""
    return workbench.charge_receipts(session, user.company, q, limit)
