"""FastAPI application. Run with scripts\\run_api.ps1."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import bc, health
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Smart Payables System", version=settings.app_version)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(bc.router)
    return app


app = create_app()
