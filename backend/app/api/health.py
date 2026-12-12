"""Health endpoints.

/health        the app is running (and which version)
/health/ready  the app can reach the database and the schema exists
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.db.session import DatabaseStatus, check_database

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


class ReadyResponse(BaseModel):
    status: str
    database: str
    connected_as: str | None = None
    detail: str | None = None


def get_database_checker() -> Callable[[], DatabaseStatus]:
    """Swappable in tests (app.dependency_overrides)."""
    return check_database


@router.get("/health", response_model=HealthResponse)
def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    return HealthResponse(status="ok", version=settings.app_version, environment=settings.app_env)


@router.get("/health/ready", response_model=ReadyResponse)
def ready(
    response: Response,
    checker: Annotated[Callable[[], DatabaseStatus], Depends(get_database_checker)],
) -> ReadyResponse:
    try:
        db = checker()
    except Exception as exc:  # any connection problem means "not ready"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(
            status="not_ready",
            database="unreachable",
            detail=f"{type(exc).__name__}: check DB_* settings in backend\\.env",
        )
    if not db.schema_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(
            status="not_ready",
            database="connected",
            connected_as=db.connected_as,
            detail="schema 'pay' not found: run the sql scripts or scripts\\migrate.ps1",
        )
    return ReadyResponse(status="ok", database="connected", connected_as=db.connected_as)
