"""FastAPI application. Run with scripts\\run_api.ps1."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    approvals,
    bc,
    compliance,
    email,
    exceptions,
    health,
    invoices,
    platform,
    workbench,
)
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
    app.include_router(health.router)
    app.include_router(bc.router)
    app.include_router(platform.router)
    app.include_router(invoices.router)
    app.include_router(exceptions.router)
    app.include_router(approvals.router)
    app.include_router(compliance.router)
    app.include_router(workbench.router)
    app.include_router(email.router)
    return app


app = create_app()
