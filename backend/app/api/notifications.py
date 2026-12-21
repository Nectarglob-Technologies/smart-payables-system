"""Email notifications: the log of what was sent to which team, a test email, retry."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import SessionDep, SettingsDep, require_roles
from app.core.users import CurrentUser
from app.services import notifications

router = APIRouter(prefix="/api/v1", tags=["notifications"])

Reader = Annotated[
    CurrentUser, Depends(require_roles("admin", "ap_manager", "ap_clerk", "finance_head"))
]
Manager = Annotated[CurrentUser, Depends(require_roles("admin", "ap_manager"))]


@router.get("/notifications")
def list_all(
    session: SessionDep,
    settings: SettingsDep,
    user: Reader,
    team: str | None = None,
    status: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """The latest notifications, newest first; filter by team (role) and status."""
    return {
        "provider": settings.notify_provider,
        "sender": settings.notify_sender or settings.mail_mailbox,
        "test_recipient": settings.notify_test_recipient,
        "events": [e.strip() for e in settings.notify_events.split(",") if e.strip()],
        "teams": [{"role": k, "name": v} for k, v in notifications.TEAM_NAMES.items()],
        "notifications": notifications.list_notifications(
            session, user.company.company_id, team, status, limit
        ),
    }


@router.get("/notifications/{notification_id}/body")
def body(session: SessionDep, user: Reader, notification_id: uuid.UUID) -> dict[str, str]:
    """The email exactly as it was sent (HTML)."""
    html = notifications.body_of(session, user.company.company_id, notification_id)
    if html is None:
        raise HTTPException(404, "Notification not found")
    return {"html": html}


class TestRequest(BaseModel):
    team: str


@router.post("/notifications/test")
def send_test(
    session: SessionDep, settings: SettingsDep, user: Manager, request: TestRequest
) -> dict[str, Any]:
    """'Send a test email' to one team: checks the sender, the team's addresses and Outlook
    rules without waiting for a real event."""
    if request.team not in notifications.TEAM_NAMES:
        raise HTTPException(422, f"Unknown team '{request.team}'")
    if settings.notify_provider == "none":
        return {"queued": False, "message": "Notifications are off (NOTIFY_PROVIDER=none)"}
    new_id = notifications.notify(
        session, user.company.company_id, "test", request.team,
        title="Test email from Smart Payables",
        intro=f"{user.display_name} sent this test to check that notifications for the "
              f"{notifications.team_name(request.team)} arrive.",
        dedupe_key=f"test:{uuid.uuid4()}", settings=settings, force=True,
    )  # fmt: skip
    session.commit()
    return {
        "queued": new_id is not None,
        "message": "Test email queued: it goes out within a few seconds"
        if new_id
        else "Nobody in that team has an email address",
    }


@router.post("/notifications/{notification_id}/retry")
def retry(session: SessionDep, user: Manager, notification_id: uuid.UUID) -> dict[str, Any]:
    """A failed notification: try sending it again."""
    row = session.execute(
        text(
            "UPDATE pay.notification SET status = 'queued', attempts = 0, reason = NULL "
            "WHERE id = :id AND company_id = :company_id AND status IN ('failed', 'skipped') "
            "RETURNING id"
        ),
        {"id": notification_id, "company_id": user.company.company_id},
    ).first()
    if row is None:
        raise HTTPException(409, "Only failed or skipped notifications can be sent again")
    from app.jobs import queue

    queue.enqueue(
        session, "notify.send", {}, company_id=user.company.company_id, dedupe_key="notify-send"
    )
    session.commit()
    return {"queued": True, "message": "Queued again"}
