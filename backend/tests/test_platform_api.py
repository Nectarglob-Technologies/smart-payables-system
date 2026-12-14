"""Sign-in and role checks, with the user replaced (no database needed)."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, require_roles
from app.core.users import CompanyContext, CurrentUser
from app.main import app

COMPANY = CompanyContext(uuid.uuid4(), uuid.uuid4(), "Test Co")


def user(*roles: str) -> CurrentUser:
    return CurrentUser(uuid.uuid4(), "x@example.com", "X", frozenset(roles), COMPANY)


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_me_returns_the_signed_in_user(client: TestClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: user("tax")
    response = client.get("/api/v1/me")
    assert response.status_code == 200
    assert response.json() == {
        "email": "x@example.com",
        "display_name": "X",
        "roles": ["tax"],
        "company": "Test Co",
    }


def test_every_response_has_a_request_id(client: TestClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: user("tax")
    response = client.get("/api/v1/me", headers={"X-Request-ID": "abc123"})
    assert response.headers["X-Request-ID"] == "abc123"
    assert len(client.get("/health").headers["X-Request-ID"]) == 16


def test_role_check() -> None:
    check = require_roles("ap_manager")
    assert check(user("ap_manager")).roles == {"ap_manager"}
    assert check(user("admin")).roles == {"admin"}  # admin passes everything
    with pytest.raises(HTTPException) as error:
        check(user("ap_clerk"))
    assert error.value.status_code == 403


def test_admin_endpoints_refuse_other_roles(client: TestClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: user("ap_clerk")
    response = client.post("/api/v1/jobs/test")
    assert response.status_code == 403
    assert "admin" in response.json()["detail"]
