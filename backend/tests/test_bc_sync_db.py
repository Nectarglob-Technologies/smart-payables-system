"""The full sync against your local database, using the fake BC.

Everything happens inside one transaction that is rolled back at the end, so these tests
never leave data behind (and never touch the company created by seed_local).
Run with: scripts\\test.ps1 -Integration
"""

import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.integrations.bc.base import BcEntity
from app.integrations.bc.fake import FakeBcClient
from app.services.bc_sync import sql as q
from app.services.bc_sync.mapping import gstin_check_char
from app.services.bc_sync.sync import BcConnection, BcSync

pytestmark = pytest.mark.db
KEY = b"test-key"


@pytest.fixture
def session() -> Iterator[Session]:
    connection = get_engine().connect()
    transaction = connection.begin()
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def bc_connection(session: Session) -> BcConnection:
    code = f"pytest-{uuid.uuid4().hex[:8]}"
    tenant_id = session.execute(text(q.SEED_TENANT), {"code": code, "name": "pytest"}).scalar_one()
    company_id = session.execute(
        text(q.SEED_COMPANY),
        {"tenant_id": tenant_id, "name": "Pytest Co", "legal_name": "Pytest Co", "pan": None},
    ).scalar_one()
    connection_id = session.execute(
        text(q.SEED_CONNECTION),
        {
            "company_id": company_id,
            "environment_name": "fake",
            "erp_tenant_id": None,
            "erp_company_id": uuid.UUID(int=0),
            "base_url": "fake://bc",
            "auth_client_id": uuid.UUID(int=0),
            "secret_ref": "BC_CLIENT_SECRET",
        },  # fmt: skip
    ).scalar_one()
    return BcConnection(connection_id, company_id, "Pytest Co", "fake")


def _fake() -> FakeBcClient:
    """The fake BC, but with our company GSTINs changed to pytest-only ones.

    A GSTIN can belong to only one company in the database. Your local company (from
    seed_local + sync) already owns the fake's real ones, so the test company would get
    "belongs to another company: skipped" and the gst_setup step would end "partial".
    """
    fake = FakeBcClient()
    for old in [r["gstRegistrationNo"] for r in fake.fetch(BcEntity.COMPANY_GST_REGISTRATIONS)]:
        record = next(
            r
            for r in fake.fetch(BcEntity.COMPANY_GST_REGISTRATIONS)
            if r["gstRegistrationNo"] == old
        )
        first14 = f"{old[:2]}AAPCZ9999Q1Z"
        record["gstRegistrationNo"] = first14 + gstin_check_char(first14)
        del record["id"]
        fake.remove(BcEntity.COMPANY_GST_REGISTRATIONS, (old,))
        fake.add(BcEntity.COMPANY_GST_REGISTRATIONS, record)
    return fake


def _sync(session: Session, fake: FakeBcClient, conn: BcConnection, mode: str = "delta") -> BcSync:
    sync = BcSync(session, fake, conn, bank_hash_key=KEY, commit=False)
    summary = sync.run(mode)  # type: ignore[arg-type]
    assert summary.ok, [(s.step, s.error, s.warnings) for s in summary.steps]
    return sync


def _count(session: Session, table: str, company_id: uuid.UUID) -> int:
    queries = {
        "vendor": "SELECT count(*) FROM pay.vendor WHERE company_id = :c",
        "item": "SELECT count(*) FROM pay.item WHERE company_id = :c",
        "purchase_order": "SELECT count(*) FROM pay.purchase_order WHERE company_id = :c",
        "goods_receipt": "SELECT count(*) FROM pay.goods_receipt WHERE company_id = :c",
        "purchase_order_line": "SELECT count(*) FROM pay.purchase_order_line l "
        "JOIN pay.purchase_order o ON o.id = l.purchase_order_id WHERE o.company_id = :c",
        "goods_receipt_line": "SELECT count(*) FROM pay.goods_receipt_line l "
        "JOIN pay.goods_receipt r ON r.id = l.goods_receipt_id WHERE r.company_id = :c",
    }
    return int(session.execute(text(queries[table]), {"c": company_id}).scalar_one())


EXPECTED = {
    "vendor": 7,  # B4: + the import supplier (SP-V006) and the transporter (SP-V007)
    "item": 7,
    "purchase_order": 13,
    "purchase_order_line": 15,
    "goods_receipt": 13,
    "goods_receipt_line": 15,
}


def test_first_sync_copies_every_scenario(session: Session, bc_connection: BcConnection) -> None:
    _sync(session, _fake(), bc_connection)
    assert {t: _count(session, t, bc_connection.company_id) for t in EXPECTED} == EXPECTED

    # Scenario A: rod line linked to both GRNs, 1000 received; plates 40 of 50.
    rows = session.execute(
        text(
            "SELECT l.erp_line_no, l.qty_ordered, l.qty_received, l.qty_received_not_invoiced, "
            "count(g.id) AS receipt_lines "
            "FROM pay.purchase_order_line l JOIN pay.purchase_order o ON o.id = l.purchase_order_id "
            "LEFT JOIN pay.goods_receipt_line g ON g.purchase_order_line_id = l.id "
            "WHERE o.company_id = :c AND o.po_no = 'PO-1001' GROUP BY l.id ORDER BY l.erp_line_no"
        ),
        {"c": bc_connection.company_id},
    ).all()
    assert [(r.qty_ordered, r.qty_received, r.receipt_lines) for r in rows] == [
        (Decimal(1000), Decimal(1000), 2),
        (Decimal(50), Decimal(40), 1),
    ]


def test_bank_accounts_are_fingerprints_only(session: Session, bc_connection: BcConnection) -> None:
    _sync(session, _fake(), bc_connection)
    row = session.execute(
        text(
            "SELECT b.account_hash, b.account_last4 FROM pay.vendor_bank_account b "
            "JOIN pay.vendor v ON v.id = b.vendor_id WHERE v.company_id = :c AND v.erp_no = 'SP-V001'"
        ),
        {"c": bc_connection.company_id},
    ).one()
    assert row.account_last4 == "9087"
    assert len(row.account_hash) == 64 and "50100012349087" not in row.account_hash


def test_second_sync_changes_nothing(session: Session, bc_connection: BcConnection) -> None:
    fake = _fake()
    _sync(session, fake, bc_connection, "full")
    summary = BcSync(session, fake, bc_connection, bank_hash_key=KEY, commit=False).run("delta")
    assert all(s.records_read == 0 for s in summary.steps)  # nothing changed in "BC"
    summary = BcSync(session, fake, bc_connection, bank_hash_key=KEY, commit=False).run("full")
    assert summary.ok
    assert {t: _count(session, t, bc_connection.company_id) for t in EXPECTED} == EXPECTED


def test_delta_picks_up_a_change(session: Session, bc_connection: BcConnection) -> None:
    fake = _fake()
    _sync(session, fake, bc_connection)
    fake.update(BcEntity.VENDORS, ("SP-V001",), displayName="Apex Steel Ltd")
    summary = BcSync(session, fake, bc_connection, bank_hash_key=KEY, commit=False).run("delta")
    vendor_step = next(s for s in summary.steps if s.step == "vendor")
    assert (vendor_step.records_read, vendor_step.records_written) == (1, 1)
    name = session.execute(
        text("SELECT name FROM pay.vendor WHERE company_id = :c AND erp_no = 'SP-V001'"),
        {"c": bc_connection.company_id},
    ).scalar_one()
    assert name == "Apex Steel Ltd"


def test_changed_bank_account_is_flagged(session: Session, bc_connection: BcConnection) -> None:
    fake = _fake()
    _sync(session, fake, bc_connection)
    fake.update(BcEntity.VENDOR_BANK_ACCOUNTS, ("SP-V001", "MAIN"), bankAccountNo="99988877774421")
    summary = BcSync(session, fake, bc_connection, bank_hash_key=KEY, commit=False).run("delta")
    bank_step = next(s for s in summary.steps if s.step == "vendor_bank_account")
    assert bank_step.status == "partial"
    assert "…9087 -> …4421" in bank_step.warnings[0]
    active = (
        session.execute(
            text(
                "SELECT b.account_last4 FROM pay.vendor_bank_account b JOIN pay.vendor v "
                "ON v.id = b.vendor_id WHERE v.company_id = :c AND v.erp_no = 'SP-V001' AND b.is_active"
            ),
            {"c": bc_connection.company_id},
        )
        .scalars()
        .all()
    )
    assert active == ["4421"]  # the old fingerprint stays, inactive, for history


def test_new_receipt_updates_received_quantity(
    session: Session, bc_connection: BcConnection
) -> None:
    fake = _fake()
    _sync(session, fake, bc_connection)
    fake.update(BcEntity.PURCHASE_ORDER_LINES, ("PO-1004", 10000), quantityReceived=Decimal(40))
    fake.add(BcEntity.PURCHASE_RECEIPTS, {"number": "GRN-701", "vendorNumber": "SP-V003",
             "orderNumber": "PO-1004", "postingDate": "2026-12-02", "vendorShipmentNo": "TS-701"})  # fmt: skip
    fake.add(BcEntity.PURCHASE_RECEIPT_LINES, {"documentNumber": "GRN-701", "lineNo": 10000,
             "orderNumber": "PO-1004", "orderLineNo": 10000, "itemNumber": "SP-ITSUP",
             "description": "IT support services", "unitOfMeasure": "HOUR",
             "quantity": Decimal(40), "quantityInvoiced": Decimal(0),
             "directUnitCost": Decimal(1500)})  # fmt: skip
    _sync(session, fake, bc_connection)
    received = session.execute(
        text(
            "SELECT l.qty_received FROM pay.purchase_order_line l JOIN pay.purchase_order o "
            "ON o.id = l.purchase_order_id WHERE o.company_id = :c AND o.po_no = 'PO-1004'"
        ),
        {"c": bc_connection.company_id},
    ).scalar_one()
    assert received == Decimal(40)
    assert _count(session, "goods_receipt", bc_connection.company_id) == 14  # 13 + this one


def test_full_sync_closes_orders_gone_from_bc(
    session: Session, bc_connection: BcConnection
) -> None:
    fake = _fake()
    _sync(session, fake, bc_connection)
    fake.remove(BcEntity.PURCHASE_ORDERS, ("PO-1002",))
    _sync(session, fake, bc_connection, "full")
    status = session.execute(
        text("SELECT status FROM pay.purchase_order WHERE company_id = :c AND po_no = 'PO-1002'"),
        {"c": bc_connection.company_id},
    ).scalar_one()
    assert status == "closed"


def test_every_run_is_recorded(session: Session, bc_connection: BcConnection) -> None:
    _sync(session, _fake(), bc_connection)
    runs = session.execute(
        text(q.LIST_RUNS), {"connection_id": bc_connection.id, "limit": 20}
    ).all()
    assert sorted(r.entity for r in runs) == sorted(
        [
            "gst_setup",
            "vendor",
            "vendor_bank_account",
            "item",
            "purchase_order",
            "goods_receipt",
            "vendor_ledger",
        ]
    )
    assert {r.status for r in runs} == {"succeeded"}


def test_dimensions_are_copied_and_quality_report_runs(
    session: Session, bc_connection: BcConnection
) -> None:
    """B0: location and dimensions reach our order/receipt lines; the report has no errors."""
    from app.services.bc_sync import quality

    _sync(session, _fake(), bc_connection, "full")
    row = session.execute(
        text(
            "SELECT l.location_code, l.dimension_1_code FROM pay.purchase_order_line l "
            "JOIN pay.purchase_order po ON po.id = l.purchase_order_id "
            "WHERE po.company_id = :c AND po.po_no = 'PO-1001' LIMIT 1"
        ),
        {"c": bc_connection.company_id},
    ).one()
    assert (row.location_code, row.dimension_1_code) == ("PUNE", "AUTO")
    receipt = session.execute(
        text(
            "SELECT rl.location_code FROM pay.goods_receipt_line rl "
            "JOIN pay.goods_receipt gr ON gr.id = rl.goods_receipt_id "
            "WHERE gr.company_id = :c AND gr.receipt_no = 'GRN-501' LIMIT 1"
        ),
        {"c": bc_connection.company_id},
    ).scalar_one()
    assert receipt == "PUNE"
    # B3: locations with their GST state; PO-1004 (Bright IT) is for the Bengaluru office
    locations = session.execute(
        text("SELECT code, gst_state_code FROM pay.location WHERE company_id = :c ORDER BY code"),
        {"c": bc_connection.company_id},
    ).all()
    assert [(r.code, r.gst_state_code) for r in locations] == [("BLR", "29"), ("PUNE", "27")]
    report = quality.report(session, bc_connection.company_id)
    assert report["totals"]["vendors"] == 7  # B4: + the import supplier and the transporter
    assert report["errors"] == 0, [c for c in report["checks"] if c["count"]]
    assert {c["code"] for c in report["checks"]} >= {"pan_several_vendors", "vendor_no_bank"}
