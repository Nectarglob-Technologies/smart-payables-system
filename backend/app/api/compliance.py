"""ITC reconciliation, MSME deadlines and the attention badge (A8)."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import SessionDep, SettingsDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.integrations.gsp.factory import get_gstr2b_source
from app.services import escalation
from app.services.itc import service as itc
from app.services.msme import service as msme

router = APIRouter(prefix="/api/v1", tags=["compliance"])

TaxUser = Annotated[CurrentUser, Depends(require_roles("tax"))]


class FetchIn(BaseModel):
    registration_id: uuid.UUID
    period: str


class ItcDecisionIn(BaseModel):
    decision: Literal[
        "follow_up", "accept_2b", "not_eligible", "linked", "reject_in_ims", "hold_payment"
    ]
    note: str | None = None


class Done(BaseModel):
    ok: bool = True
    message: str


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except itc.ItcError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/itc")
def itc_overview(session: SessionDep, user: UserDep) -> dict[str, Any]:
    return itc.overview(session, user.company)


@router.get("/itc/results")
def itc_results(
    registration_id: uuid.UUID, period: str, session: SessionDep, user: UserDep
) -> dict[str, Any]:
    data: dict[str, Any] = _run(itc.list_results, session, user.company, registration_id, period)
    return data


@router.post("/itc/fetch")
def itc_fetch(
    body: FetchIn, session: SessionDep, settings: SettingsDep, user: TaxUser
) -> dict[str, Any]:
    """Downloads the GSTR-2B (fake for now) and reconciles it straight away."""
    data: dict[str, Any] = _run(
        itc.fetch_and_reconcile,
        session,
        user.company,
        body.registration_id,
        body.period,
        get_gstr2b_source(settings),
        user_id=user.id,
    )
    return data


@router.post("/itc/results/{recon_id}/decision", response_model=Done)
def itc_decide(
    recon_id: uuid.UUID, body: ItcDecisionIn, session: SessionDep, user: TaxUser
) -> Done:
    out = _run(itc.decide, session, user, recon_id, body.decision, body.note)
    return Done(message=out["message"])


@router.post("/invoices/{invoice_id}/release-hold", response_model=Done)
def release_hold(invoice_id: uuid.UUID, session: SessionDep, user: UserDep) -> Done:
    out = _run(itc.release_hold, session, user, invoice_id)
    return Done(message=out["message"])


@router.get("/msme")
def msme_overview(session: SessionDep, user: UserDep) -> dict[str, Any]:
    return msme.overview(session, user.company)


@router.get("/attention")
def attention(session: SessionDep, user: UserDep) -> dict[str, Any]:
    """What needs the current user (header badge). In-app only."""
    return escalation.attention(session, user)
