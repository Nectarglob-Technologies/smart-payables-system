"""Database engine and sessions. The app always connects as pay_app."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url(),
        pool_pre_ping=True,
        # Find the "pay" tables without schema prefixes, on any server.
        connect_args={"options": "-c search_path=pay,public"},
    )


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    session = _session_factory()()
    try:
        yield session
    finally:
        session.close()


@dataclass(frozen=True)
class DatabaseStatus:
    connected_as: str
    schema_ready: bool


def check_database() -> DatabaseStatus:
    """Connects, and checks that the schema exists (pay.tenant is the first table)."""
    with get_engine().connect() as conn:
        row = conn.execute(text("select current_user, to_regclass('pay.tenant') is not null")).one()
    return DatabaseStatus(connected_as=str(row[0]), schema_ready=bool(row[1]))
