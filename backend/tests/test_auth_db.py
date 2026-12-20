"""Microsoft Entra sign-in against your local database: users and roles come from the token.

Run with: scripts\\test.ps1 -Integration
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import users
from app.core.users import CompanyContext, UserBlocked, sync_entra_user
from tests.test_invoices_db import company, connection, session  # noqa: F401 - fixtures

pytestmark = pytest.mark.db


def test_first_sign_in_creates_the_user_and_roles_follow_entra(
    session: Session, company: CompanyContext
) -> None:
    oid = uuid.uuid4()
    users._SYNCED.clear()
    neha = sync_entra_user(session, company, oid, "sp-neha@nectarglob.com", "Neha (tax)",
                           frozenset({"tax", "approver", "not_a_role"}))  # fmt: skip
    assert neha is not None and neha.roles == {"approver", "tax"}
    assert neha.email == "sp-neha@nectarglob.com" and neha.display_name == "Neha (tax)"
    row = session.execute(
        text("SELECT entra_object_id, last_login_at FROM pay.app_user WHERE id = :u"),
        {"u": neha.id},
    ).one()
    assert row.entra_object_id == oid and row.last_login_at is not None

    # the admin takes "approver" away in Entra: gone at the next sign-in; the name changed too
    again = sync_entra_user(session, company, oid, "sp-neha@nectarglob.com", "Neha Sharma",
                            frozenset({"tax"}))  # fmt: skip
    assert again is not None and again.id == neha.id
    assert again.roles == {"tax"} and again.display_name == "Neha Sharma"

    # no role left: the user exists, without roles (the API answers 403)
    none = sync_entra_user(session, company, oid, "sp-neha@nectarglob.com", "Neha Sharma",
                           frozenset())  # fmt: skip
    assert none is not None and not none.roles


def test_an_existing_user_is_linked_by_email_and_a_switched_off_user_is_refused(
    session: Session, company: CompanyContext
) -> None:
    users._SYNCED.clear()
    priya = session.execute(
        text("SELECT id FROM pay.app_user WHERE tenant_id = :t AND email = 'priya@example.com'"),
        {"t": company.tenant_id},
    ).scalar_one()
    oid = uuid.uuid4()
    linked = sync_entra_user(session, company, oid, "priya@example.com", "Priya",
                             frozenset({"ap_clerk"}))  # fmt: skip
    assert linked is not None and linked.id == priya

    session.execute(text("UPDATE pay.app_user SET is_active = false WHERE id = :u"), {"u": priya})
    users._SYNCED.clear()
    with pytest.raises(UserBlocked):
        sync_entra_user(session, company, oid, "priya@example.com", "Priya",
                        frozenset({"ap_clerk"}))  # fmt: skip
