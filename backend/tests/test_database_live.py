"""Checks against your real local database. Run with: scripts\\test.ps1 -Integration"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import check_database, get_engine

pytestmark = pytest.mark.db


def test_app_connects_as_pay_app_and_schema_exists() -> None:
    status = check_database()
    assert status.connected_as == "pay_app"
    assert status.schema_ready


def test_reference_data_loaded() -> None:
    with get_engine().connect() as conn:
        count = conn.execute(text("select count(*) from gst_state")).scalar()
    assert count == 40


def test_app_cannot_rewrite_audit_log() -> None:
    with get_engine().connect() as conn, pytest.raises(DBAPIError):
        conn.execute(text("delete from audit_log"))


def test_app_cannot_create_tables() -> None:
    with get_engine().connect() as conn, pytest.raises(DBAPIError):
        conn.execute(text("create table pay.should_not_exist (id int)"))
