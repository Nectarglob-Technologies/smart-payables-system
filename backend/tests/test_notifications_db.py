"""Email notifications against your local database: who gets which email, the test redirect,
sending and retries. Nothing is really emailed (a recording sender).

Run with: scripts\\test.ps1 -Integration
"""

import contextlib
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.mail.base import OutgoingMail
from app.integrations.storage.local import LocalFolderStorage
from app.services import escalation, notifications
from app.services.approvals import service as approvals
from app.services.exceptions import service as exceptions
from tests.test_invoices_db import _user, connection, session, storage  # noqa: F401 - fixtures
from tests.test_matching_db import Setup, _ready, setup  # noqa: F401 - fixtures

pytestmark = pytest.mark.db

TESTER = "tester@example.com"


class Recorder:
    address = "ap-invoices@example.com"

    def __init__(self, fail: bool = False) -> None:
        self.sent: list[OutgoingMail] = []
        self.fail = fail

    def send_mail(self, mail: OutgoingMail) -> None:
        if self.fail:
            raise RuntimeError("Graph said 403: Access denied")
        self.sent.append(mail)


@contextlib.contextmanager
def _settings(**changes: Any) -> Iterator[Any]:
    base = {"notify_provider": "fake", "notify_test_recipient": TESTER}
    s = get_settings().model_copy(update=base | changes)
    original = notifications.get_settings
    notifications.get_settings = lambda: s  # type: ignore[assignment]
    try:
        yield s
    finally:
        notifications.get_settings = original  # type: ignore[assignment]


def _rows(session: Session, company_id: uuid.UUID, event: str | None = None) -> list[Any]:
    return session.execute(
        text(
            "SELECT * FROM pay.notification WHERE company_id = :c "
            "AND (CAST(:e AS text) IS NULL OR event = :e) ORDER BY created_at, event"
        ),
        {"c": company_id, "e": event},
    ).all()


def test_approval_emails_go_to_the_right_team(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    company_id = setup.company.company_id
    with _settings() as s:
        invoice_id = _ready(session, storage, setup, "A")  # Rs 1,27,440: needs an approver
        [asked] = _rows(session, company_id, "approval.requested")
        assert asked.team == "approver"
        assert {"suresh@example.com", "meera@example.com"} <= set(asked.intended_to)
        assert asked.subject.startswith("[SP TEST \u2192 Approvers] Approve invoice")
        assert "TEST NOTIFICATION, meant for: Approvers" in asked.body_html
        assert "Suresh" in asked.body_html and f"?invoice={invoice_id}" in asked.body_html
        request_id = session.execute(
            text("SELECT id FROM pay.approval_request WHERE subject_id = :i"), {"i": invoice_id}
        ).scalar_one()
        suresh = _user(session, setup.company, "suresh@example.com")
        approvals.decide(session, suresh, request_id, "approve", "OK")
        [decided] = _rows(session, company_id, "approval.decided")
        assert (decided.team, decided.status) == ("ap_clerk", "queued")
        assert "priya@example.com" in decided.intended_to
        assert decided.subject.startswith("[SP TEST \u2192 AP team] Approved: invoice")

        sender = Recorder()
        result = notifications.send_queued(session, sender, s)
        assert result["sent"] >= 2 and result["failed"] == 0
        assert all(m.to == [TESTER] for m in sender.sent)  # the test redirect
        teams = {m.headers["X-SP-Team"] for m in sender.sent}
        assert {"Approvers", "AP team"} <= teams
        assert {m.headers["X-SP-Event"] for m in sender.sent} >= {
            "approval.requested",
            "approval.decided",
        }
        sent = _rows(session, company_id, "approval.decided")[0]
        assert (sent.status, list(sent.sent_to)) == ("sent", [TESTER])


def test_exceptions_reach_their_team_and_hand_offs(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    company_id = setup.company.company_id
    with _settings():
        invoice_id = _ready(session, storage, setup, "A")
        exception_id = exceptions.open_exception(
            session, company_id, invoice_id, "gst", "Vendor GSTIN differs from BC"
        )
        row = session.execute(
            text("SELECT * FROM pay.notification WHERE exception_id = :e"), {"e": exception_id}
        ).one()
        routed = session.execute(
            text("SELECT assigned_role FROM pay.invoice_exception WHERE id = :e"),
            {"e": exception_id},
        ).scalar_one()
        assert row.event == "exception.opened" and row.team == routed
        assert "Vendor GSTIN differs from BC" in row.body_html
        kavita = _user(session, setup.company, "kavita@example.com")  # AP manager may pass on
        exceptions.reassign(session, kavita, exception_id, "purchase", None, "Check the PO")
        passed = _rows(session, company_id, "exception.reassigned")
        assert [(r.team, r.intended_to) for r in passed] == [("purchase", ["anita@example.com"])]
        assert passed[0].subject.startswith("[SP TEST \u2192 Purchase team] Passed to you")
        assert "Check the PO" in passed[0].body_html

        session.execute(
            text(
                "UPDATE pay.invoice_exception SET sla_due_at = now() - interval '1 hour', "
                "created_at = now() - interval '3 days' WHERE id = :e"
            ),
            {"e": exception_id},
        )
        escalation.run(session, setup.company)
        [up] = _rows(session, company_id, "exception.escalated")
        assert up.team == "ap_manager" and "Overdue, escalated to you" in up.subject
        assert "Purchase team" in up.body_html  # who had it


def test_production_mode_team_mailbox_off_and_failures(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    company_id = setup.company.company_id
    with _settings(
        notify_test_recipient="", notify_team_addresses="approver=approvers@example.com"
    ) as s:
        invoice_id = _ready(session, storage, setup, "A")
        [asked] = _rows(session, company_id, "approval.requested")
        assert asked.subject.startswith("[Smart Payables] Approve invoice")
        assert "TEST NOTIFICATION" not in asked.body_html
        assert list(asked.intended_to) == ["approvers@example.com"]
        failing = Recorder(fail=True)
        for _ in range(3):
            notifications.send_queued(session, failing, s)
        again = _rows(session, company_id, "approval.requested")[0]
        assert (again.status, again.attempts) == ("failed", 3)
        assert "403" in again.reason
    with _settings(notify_provider="none"):
        exceptions.open_exception(session, company_id, invoice_id, "gst", "Off")
        off = _rows(session, company_id, "exception.opened")[-1]
        assert off.status == "skipped" and "NOTIFY_PROVIDER=none" in off.reason
    with _settings(notify_events="approval.requested"):
        before = len(_rows(session, company_id))
        exceptions.open_exception(session, company_id, invoice_id, "gst", "Not wanted")
        assert len(_rows(session, company_id)) == before  # event switched off: nothing
