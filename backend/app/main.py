"""FastAPI application. Run with scripts\\run_api.ps1."""

from collections.abc import Awaitable, Callable

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    approvals,
    auth,
    bc,
    compliance,
    email,
    exceptions,
    health,
    invoices,
    notifications,
    platform,
    workbench,
)
from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.context import new_request_id, request_id_var


async def request_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Gives every request an id (X-Request-ID): stored in audit entries and returned to the
    browser, so one click can be traced from the screen to the log."""
    request_id = request.headers.get("x-request-id") or new_request_id()
    token = request_id_var.set(request_id[:64])
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id[:64]
    return response


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Smart Payables System", version=settings.app_version)
    app.middleware("http")(request_id_middleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.include_router(health.router)  # public: liveness checks
    app.include_router(auth.router)  # public: what the web app needs to sign in
    # everything else: only for a signed-in user (with AUTH_MODE=entra a valid Microsoft
    # token; endpoints that need a role check it on top of this)
    signed_in = [Depends(get_current_user)]
    for module in (
        bc,
        platform,
        invoices,
        exceptions,
        approvals,
        compliance,
        workbench,
        email,
        notifications,
    ):
        app.include_router(module.router, dependencies=signed_in)
    return app


app = create_app()
