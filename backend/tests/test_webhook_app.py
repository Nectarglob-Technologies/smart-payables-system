"""The BC webhook listener (B0): handshake and bad requests, without a database."""

from fastapi.testclient import TestClient

from app.webhook_app import app

client = TestClient(app)


def test_handshake_echoes_the_validation_token() -> None:
    response = client.post("/bc/webhook?validationToken=abc-123")
    assert response.status_code == 200
    assert response.text == "abc-123"
    assert response.headers["content-type"].startswith("text/plain")


def test_rejects_a_body_that_isnt_json() -> None:
    response = client.post("/bc/webhook", content=b"not json")
    assert response.status_code == 400


def test_health_and_nothing_else_is_exposed() -> None:
    assert client.get("/health").json()["listener"] == "bc-webhooks"
    assert client.get("/api/v1/invoices").status_code == 404
    assert client.get("/docs").status_code == 404
