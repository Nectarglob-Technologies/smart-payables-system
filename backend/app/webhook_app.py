"""The webhook listener (B0): a tiny separate web app that only receives BC's notifications.

Run with scripts\\run_webhook.ps1 (port 8001) and expose ONLY this port to the internet
(Cloudflare tunnel). The main API (port 8000) stays private: it has no internet-facing sign-in
yet, so it must never be tunnelled.

    POST /bc/webhook?validationToken=...   BC's handshake: the token is echoed back
    POST /bc/webhook   {"value": [...]}    a change notification: queues a delta sync
    GET  /health                           for checking the tunnel from a browser
"""

from typing import Any

from fastapi import FastAPI, Request, Response
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session
from app.services.bc_sync import webhooks
from app.services.bc_sync.sync import load_connection

app = FastAPI(title="Smart Payables BC webhook listener", docs_url=None, redoc_url=None)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "listener": "bc-webhooks"}


@app.post(webhooks.LISTENER_PATH)
async def bc_webhook(request: Request) -> Response:
    token = request.query_params.get("validationToken")
    if token is not None:
        # Handshake: BC checks that this address is ours before it sends anything.
        return Response(content=token, media_type="text/plain", status_code=200)
    try:
        body: Any = await request.json()
    except ValueError:
        return Response(status_code=400)
    if not isinstance(body, dict):
        return Response(status_code=400)
    settings = get_settings()
    session: Session = next(get_session())
    try:
        connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
        if connection is None:
            return Response(status_code=503)  # BC retries later
        webhooks.handle_notification(session, settings, connection, body)
        session.commit()
    finally:
        session.close()
    # 202 whatever the secret check said: nothing tells a stranger whether it was accepted.
    return Response(status_code=202)
