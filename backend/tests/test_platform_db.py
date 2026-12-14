"""Users, audit log, rules, job queue and worker against your local database.

Everything runs in one transaction that is rolled back at the end: no data is left behind,
and your own company, jobs and schedules are untouched.
Run with: scripts\\test.ps1 -Integration
"""

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.api.deps import get_company
from app.core.config import get_settings
from app.core.users import CompanyContext, load_company, load_user, seed_demo_users
from app.db import platform_sql as q
from app.db.session import get_engine, get_session
from app.jobs import queue
from app.jobs.worker import Worker
from app.main import app
from app.rules import service as rules
from app.services import audit
from app.services.bc_sync import sql as bc_sql

pytestmark = pytest.mark.db


@pytest.fixture
def connection() -> Iterator[Connection]:
    conn = get_engine().connect()
    transaction = conn.begin()
    # Park any real jobs and schedules so the test worker only sees the test's own.
    conn.execute(
        text("UPDATE pay.job SET run_after = now() + interval '1 day' WHERE status = 'queued'")
    )
    conn.execute(text("UPDATE pay.job_schedule SET next_run_at = now() + interval '1 day'"))
    try:
        yield conn
    finally:
        transaction.rollback()
        conn.close()


@pytest.fixture
def session(connection: Connection) -> Iterator[Session]:
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def company(session: Session) -> CompanyContext:
    code = f"pytest-{uuid.uuid4().hex[:8]}"
    tenant_id = session.execute(
        text(bc_sql.SEED_TENANT), {"code": code, "name": "pytest"}
    ).scalar_one()
    session.execute(
        text(bc_sql.SEED_COMPANY),
        {"tenant_id": tenant_id, "name": "Pytest Co", "legal_name": "Pytest Co", "pan": None},
    )
    found = load_company(session, code, "Pytest Co")
    assert found is not None
    seed_demo_users(session, found)
    rules.seed_default_rules(session)
    return found


def test_demo_users_and_roles(session: Session, company: CompanyContext) -> None:
    assert seed_demo_users(session, company) == 9  # safe to run again
    meera = load_user(session, company, "Meera@Example.com")  # email is case-insensitive
    assert meera is not None and meera.roles == {"finance_head", "approver"}
    priya = load_user(session, company, "priya@example.com")
    assert priya is not None and not priya.has_any_role("ap_manager")
    assert load_user(session, company, "nobody@example.com") is None


def test_audit_log_is_append_only(session: Session, company: CompanyContext) -> None:
    admin = load_user(session, company, "admin@example.com")
    assert admin is not None
    entry_id = audit.record(
        session, audit.actor_for(admin), "test.done", "invoice", uuid.uuid4(),
        before={"amount": Decimal("10.50")}, after={"amount": Decimal("12.00")},
    )  # fmt: skip
    row = session.execute(
        text(q.LIST_AUDIT),
        {
            "company_id": company.company_id,
            "action_prefix": "test.",
            "actor_type": None,
            "limit": 5,
        },
    ).one()
    assert (row.id, row.actor_name, row.before_data) == (entry_id, "Admin", {"amount": "10.50"})
    with pytest.raises(ProgrammingError, match="permission denied"), session.begin_nested():
        session.execute(
            text("UPDATE pay.audit_log SET action = 'x' WHERE id = :id"), {"id": entry_id}
        )
    with pytest.raises(ProgrammingError, match="permission denied"), session.begin_nested():
        session.execute(text("DELETE FROM pay.audit_log WHERE id = :id"), {"id": entry_id})


def test_rules_company_version_wins(session: Session, company: CompanyContext) -> None:
    decide = rules.decide
    inputs = {"subjectType": "invoice", "cleanMatch": True, "amount": Decimal("127440")}
    assert (
        decide(session, company.company_id, "approval_matrix", inputs)["approverRole"] == "approver"
    )
    price = {"varianceType": "price"}
    assert decide(session, company.company_id, "match_tolerance", price)["tolerancePct"] == 2

    content = rules.load_template("match_tolerance")
    content["nodes"][1]["content"]["rules"][0]["out_tolerancePct"] = "5"
    session.execute(
        text(
            "INSERT INTO pay.rule_set (company_id, rule_key, version, content, status) "
            "VALUES (:c, 'match_tolerance', 2, CAST(:content AS jsonb), 'published')"
        ),
        {"c": company.company_id, "content": json.dumps(content)},
    )
    assert decide(session, company.company_id, "match_tolerance", price)["tolerancePct"] == 5
    by_key = {r.rule_key: r for r in rules.list_rules(session, company.company_id)}
    assert set(by_key) == set(rules.RULE_KEYS)
    assert (by_key["match_tolerance"].version, by_key["match_tolerance"].is_default) == (2, False)


def _worker(connection: Connection, company: CompanyContext) -> Worker:
    settings = get_settings().model_copy(
        update={
            "sp_company_name": company.company_name,
            "sp_tenant_code": _tenant_code(connection, company),
        }
    )
    return Worker(
        settings,
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
        poll_seconds=0,
    )


def _tenant_code(connection: Connection, company: CompanyContext) -> str:
    return str(
        connection.execute(
            text("SELECT code FROM pay.tenant WHERE id = :t"), {"t": company.tenant_id}
        ).scalar_one()
    )


def _job(session: Session, job_id: uuid.UUID | None) -> tuple[str, int]:
    row = session.execute(
        text("SELECT status, attempts FROM pay.job WHERE id = :id"), {"id": job_id}
    ).one()
    return row.status, row.attempts


def test_dedupe_key_blocks_doubles(session: Session, company: CompanyContext) -> None:
    first = queue.enqueue(session, "test.echo", company_id=company.company_id, dedupe_key="pytest")
    second = queue.enqueue(session, "test.echo", company_id=company.company_id, dedupe_key="pytest")
    assert first is not None and second is None


def test_worker_runs_retries_and_fails(
    connection: Connection, session: Session, company: CompanyContext
) -> None:
    worker = _worker(connection, company)
    ok = queue.enqueue(session, "test.echo", {"message": "hi"}, company_id=company.company_id)
    assert worker.run_once()
    assert _job(session, ok) == ("succeeded", 1)

    bad = queue.enqueue(session, "test.fail", company_id=company.company_id, max_attempts=2)
    assert worker.run_once()
    assert _job(session, bad) == ("queued", 1)  # waits RETRY_DELAYS[0] seconds
    assert not worker.run_once()  # nothing due yet
    session.execute(text("UPDATE pay.job SET run_after = now() WHERE id = :id"), {"id": bad})
    assert worker.run_once()
    assert _job(session, bad) == ("failed", 2)
    entries = session.execute(
        text(q.LIST_AUDIT),
        {
            "company_id": company.company_id,
            "action_prefix": "job.failed",
            "actor_type": "job",
            "limit": 5,
        },
    ).all()
    assert len(entries) == 1 and entries[0].after_data["job_type"] == "test.fail"

    assert queue.retry_failed(session, bad)
    assert not queue.retry_failed(session, bad)  # only failed jobs
    assert _job(session, bad) == ("queued", 0)


def test_schedules_enqueue_once_per_interval(
    connection: Connection, session: Session, company: CompanyContext
) -> None:
    queue.save_schedule(session, "pytest-echo", "test.echo", 600, {"message": "tick"})
    session.execute(
        text("UPDATE pay.job_schedule SET next_run_at = now() WHERE name = 'pytest-echo'")
    )
    assert queue.enqueue_due_schedules(session, company.company_id) == ["pytest-echo"]
    assert queue.enqueue_due_schedules(session, company.company_id) == []  # next in 10 min
    assert _worker(connection, company).run_once()


def test_api_jobs_audit_and_rules(session: Session, company: CompanyContext) -> None:
    def use_session() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = use_session
    app.dependency_overrides[get_company] = lambda: company
    try:
        client = TestClient(app)
        as_admin = {"X-User-Email": "admin@example.com", "X-Request-ID": "pytest-req-1"}
        as_priya = {"X-User-Email": "priya@example.com"}

        users = client.get("/api/v1/users").json()
        assert len(users) == 9
        assert client.get("/api/v1/me", headers=as_priya).json()["roles"] == ["ap_clerk"]
        assert (
            client.get("/api/v1/me", headers={"X-User-Email": "x@nowhere.com"}).status_code == 401
        )

        queued = client.post("/api/v1/jobs/test?kind=echo", headers=as_admin).json()
        assert queued["job_id"]
        assert any(
            j["id"] == queued["job_id"] for j in client.get("/api/v1/jobs", headers=as_priya).json()
        )

        assert client.get("/api/v1/audit", headers=as_priya).status_code == 403
        assert (
            client.post(f"/api/v1/jobs/{queued['job_id']}/retry", headers=as_admin).status_code
            == 409
        )

        rule_list = client.get("/api/v1/rules", headers=as_priya).json()
        assert {r["rule_key"] for r in rule_list} == set(rules.RULE_KEYS)
        result = client.post(
            "/api/v1/rules/approval_matrix/evaluate",
            json={"inputs": {"subjectType": "invoice", "cleanMatch": True, "amount": 50000}},
            headers=as_priya,
        ).json()
        assert result["result"]["approverRole"] == "auto"
        assert (
            client.post(
                "/api/v1/rules/nope/evaluate", json={"inputs": {}}, headers=as_priya
            ).status_code
            == 404
        )

        sync_job = client.post("/api/v1/bc/sync-job", headers=as_priya)
        assert sync_job.status_code == 403
    finally:
        app.dependency_overrides.clear()
