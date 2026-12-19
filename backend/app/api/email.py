"""Invoices by email: what arrived in the invoice mailbox and what became of it."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import SessionDep, SettingsDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.jobs import queue
from app.services import email_intake

router = APIRouter(prefix="/api/v1", tags=["email"])

ManagerUser = Annotated[CurrentUser, Depends(require_roles("ap_manager", "ap_clerk"))]


@router.get("/email/messages")
def messages(
    session: SessionDep, settings: SettingsDep, user: UserDep, limit: int = 100
) -> dict[str, Any]:
    """The latest emails of the invoice mailbox, with each attachment's outcome."""
    return {
        "provider": settings.mail_provider,
        "mailbox": settings.mail_mailbox
        or ("(fake mailbox)" if settings.mail_provider == "fake" else ""),
        "allowed_types": sorted(settings.mail_allowed),
        "messages": email_intake.list_messages(session, user.company, min(limit, 500)),
    }


@router.post("/email/poll")
def poll_now(session: SessionDep, settings: SettingsDep, user: ManagerUser) -> dict[str, Any]:
    """'Check mailbox now': the worker reads the mailbox within a few seconds."""
    if settings.mail_provider == "none":
        return {"queued": False, "message": "Email intake is off (MAIL_PROVIDER=none)"}
    job_id = queue.enqueue(
        session, "email.poll", {"reason": "manual"}, company_id=user.company.company_id,
        created_by=user.id, dedupe_key="email.poll:manual", max_attempts=1,
    )  # fmt: skip
    session.commit()
    return {
        "queued": job_id is not None,
        "message": "Checking the mailbox: refresh in a few seconds"
        if job_id
        else "A check is already running",
    }
