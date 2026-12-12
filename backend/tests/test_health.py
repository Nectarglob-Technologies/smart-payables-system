"""Health endpoints, with the database check replaced (no database needed)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.health import get_database_checker
from app.db.session import DatabaseStatus
from app.main import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def _use_checker(result: DatabaseStatus | Exception) -> None:
    def checker() -> DatabaseStatus:
        if isinstance(result, Exception):
            raise result
        return result

    app.dependency_overrides[get_database_checker] = lambda: checker


def test_health_reports_version(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "version" in body


def test_ready_when_database_and_schema_ok(client: TestClient) -> None:
    _use_checker(DatabaseStatus(connected_as="pay_app", schema_ready=True))
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["connected_as"] == "pay_app"


def test_not_ready_when_schema_missing(client: TestClient) -> None:
    _use_checker(DatabaseStatus(connected_as="pay_app", schema_ready=False))
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert "schema" in response.json()["detail"]


def test_not_ready_when_database_unreachable(client: TestClient) -> None:
    _use_checker(ConnectionError("refused"))
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"
