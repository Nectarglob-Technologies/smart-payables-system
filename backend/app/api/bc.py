"""BC sync screens: connection status, run the sync, and the copied vendors and orders."""

import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import SessionDep, SettingsDep, UserDep, require_roles
from app.core.users import CurrentUser
from app.integrations.bc.base import BcClient
from app.integrations.bc.factory import get_bc_client
from app.services import audit
from app.services.bc_sync import quality, webhooks
from app.services.bc_sync import sql as q
from app.services.bc_sync.sync import BcConnection, BcSync, load_connection
from app.services.matching import sql as mq
from app.services.matching.service import requeue_waiting

router = APIRouter(prefix="/api/v1", tags=["business-central"])


def get_client(settings: SettingsDep) -> BcClient:
    """Swappable in tests (app.dependency_overrides)."""
    return get_bc_client(settings)


def get_connection(session: SessionDep, settings: SettingsDep) -> BcConnection:
    connection = load_connection(session, settings.sp_tenant_code, settings.sp_company_name)
    if connection is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Company '{settings.sp_company_name}' isn't set up yet: "
                "run scripts\\seed_local.ps1"
            ),
        )
    return connection


ConnectionDep = Annotated[BcConnection, Depends(get_connection)]


class SyncRun(BaseModel):
    entity: str
    mode: str
    status: str
    records_read: int
    records_written: int
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class WebhookStatus(BaseModel):
    enabled: bool
    listener: str | None  # the public address BC calls (no secret in it)
    last_notification_at: datetime | None
    checked_at: datetime | None
    subscriptions: list[dict[str, Any]]


class BcStatus(BaseModel):
    mode: str
    source: str
    company: str
    connection_status: str
    last_success_at: datetime | None
    last_error: str | None
    recent_runs: list[SyncRun]
    webhooks: WebhookStatus | None = None


class StepOut(BaseModel):
    step: str
    status: str
    records_read: int
    records_written: int
    warnings: list[str]
    error: str | None


class SyncResult(BaseModel):
    ok: bool
    mode: str
    steps: list[StepOut]


class VendorOut(BaseModel):
    erp_no: str
    name: str
    pan: str | None
    gstin: str | None
    bank_account_last4: str | None
    ifsc: str | None
    is_blocked: bool
    synced_at: datetime
    msme_category: str = "none"
    msme_activity: str | None = None
    udyam_no: str | None = None
    payment_terms_days: int | None = None
    no_po_needed: bool = False  # B3: may bill without a PO (set in our app)
    gst_vendor_type: str = "registered"  # B4a
    default_location_code: str | None = None  # B4b: for lines without a PO
    default_dimension_1_code: str | None = None
    default_dimension_2_code: str | None = None


class VendorDefaultsIn(BaseModel):
    location_code: str | None = None
    dimension_1_code: str | None = None
    dimension_2_code: str | None = None


class NoPoIn(BaseModel):
    no_po_needed: bool


class OrderLineOut(BaseModel):
    line_no: int
    description: str
    uom: str | None
    qty_ordered: Decimal
    qty_received: Decimal
    qty_invoiced: Decimal
    qty_claimed: Decimal = Decimal(0)  # by our invoices not yet posted to BC (A6)
    unit_cost: Decimal
    hsn_sac_code: str | None
    location_code: str | None = None
    dimension_1_code: str | None = None
    dimension_2_code: str | None = None


class ReceiptOut(BaseModel):
    receipt_no: str
    receipt_date: date
    vendor_shipment_no: str | None


class OrderOut(BaseModel):
    po_no: str
    order_date: date
    status: str
    vendor_no: str
    vendor_name: str
    amount_excl_tax: Decimal | None
    lines: list[OrderLineOut]
    receipts: list[ReceiptOut]


def _runs(session: Session, connection: BcConnection, limit: int) -> list[SyncRun]:
    rows = session.execute(text(q.LIST_RUNS), {"connection_id": connection.id, "limit": limit})
    return [SyncRun.model_validate(r, from_attributes=True) for r in rows]


@router.get("/bc/status", response_model=BcStatus)
def status(session: SessionDep, settings: SettingsDep, connection: ConnectionDep) -> BcStatus:
    row = session.execute(
        text(q.GET_CONNECTION),
        {"tenant_code": settings.sp_tenant_code, "company_name": settings.sp_company_name},
    ).one()
    try:
        source = get_bc_client(settings).describe()
    except Exception as exc:  # e.g. sandbox settings missing: show it instead of failing
        source = f"not configured: {exc}"
    return BcStatus(
        mode=settings.bc_mode,
        source=source,
        company=connection.company_name,
        connection_status=row.status,
        last_success_at=row.last_success_at,
        last_error=row.last_error,
        recent_runs=_runs(session, connection, 12),
        webhooks=WebhookStatus(
            enabled=webhooks.webhooks_enabled(settings),
            listener=settings.bc_webhook_url.strip() or None,
            last_notification_at=row.last_webhook_at,
            checked_at=row.webhook_checked_at,
            subscriptions=list(row.webhook_subscriptions or []),
        ),
    )


@router.get("/bc/quality")
def data_quality(session: SessionDep, connection: ConnectionDep) -> dict[str, Any]:
    """What in the synced BC data will stop invoices from matching or being checked (B0)."""
    return quality.report(session, connection.company_id)


@router.get("/bc/posting-check")
def posting_check(
    session: SessionDep, settings: SettingsDep, connection: ConnectionDep
) -> list[dict[str, Any]]:
    """B6a: is BC ready for Smart Payables to create purchase invoices? Read only."""
    from app.services.bc_sync import posting_check as pc

    return pc.check(session, settings, connection.company_id)


@router.get("/bc/sync-runs", response_model=list[SyncRun])
def sync_runs(session: SessionDep, connection: ConnectionDep, limit: int = 50) -> list[SyncRun]:
    return _runs(session, connection, min(limit, 500))


@router.post("/bc/sync", response_model=SyncResult)
def run_sync(
    session: SessionDep,
    settings: SettingsDep,
    connection: ConnectionDep,
    client: Annotated[BcClient, Depends(get_client)],
    user: Annotated[CurrentUser, Depends(require_roles("ap_manager"))],
    mode: Literal["full", "delta"] = "delta",
) -> SyncResult:
    summary = BcSync(session, client, connection, bank_hash_key=settings.bank_hash_key_bytes()).run(
        mode
    )
    audit.record(
        session,
        audit.actor_for(user),
        "bc.sync",
        "erp_connection",
        connection.id,
        after={
            "mode": summary.mode,
            "ok": summary.ok,
            "written": sum(s.records_written for s in summary.steps),
        },
    )
    if summary.ok:  # new receipts may let waiting invoices match now
        requeue_waiting(session, user.company)
    session.commit()
    return SyncResult(
        ok=summary.ok,
        mode=summary.mode,
        steps=[
            StepOut(
                step=s.step,
                status=s.status,
                records_read=s.records_read,
                records_written=s.records_written,
                warnings=s.warnings,
                error=s.error,
            )
            for s in summary.steps
        ],
    )


@router.get("/vendors", response_model=list[VendorOut])
def vendors(session: SessionDep, connection: ConnectionDep) -> list[VendorOut]:
    rows = session.execute(text(q.LIST_VENDORS), {"company_id": connection.company_id})
    return [
        VendorOut(
            erp_no=r.erp_no,
            name=r.name,
            pan=r.pan,
            gstin=r.gstin,
            bank_account_last4=r.account_last4,
            ifsc=r.ifsc,
            is_blocked=r.is_blocked,
            synced_at=r.synced_at,
            msme_category=r.msme_category,
            msme_activity=r.msme_activity,
            udyam_no=r.udyam_no,
            payment_terms_days=r.payment_terms_days,
            no_po_needed=bool(getattr(r, "no_po_needed", False)),
            gst_vendor_type=getattr(r, "gst_vendor_type", None) or "registered",
            default_location_code=getattr(r, "default_location_code", None),
            default_dimension_1_code=getattr(r, "default_dimension_1_code", None),
            default_dimension_2_code=getattr(r, "default_dimension_2_code", None),
        )
        for r in rows
    ]


@router.put("/vendors/{erp_no}/defaults")
def set_vendor_defaults(
    erp_no: str,
    body: VendorDefaultsIn,
    session: SessionDep,
    connection: ConnectionDep,
    user: Annotated[CurrentUser, Depends(require_roles("vendor_master", "ap_manager"))],
) -> dict[str, Any]:
    """B4b: Division / Location for this vendor's lines that have no PO (kept in our database)."""
    values = {k: (v or "").strip().upper() or None for k, v in body.model_dump().items()}
    row = session.execute(
        text(q.SET_VENDOR_DEFAULTS),
        {**values, "company_id": connection.company_id, "erp_no": erp_no},
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Vendor {erp_no} not found")
    audit.record(session, audit.actor_for(user), "vendor.defaults", "vendor", row.id, after=values)
    session.commit()
    return {"ok": True, "message": f"{erp_no}: defaults saved"}


@router.get("/vendors/{erp_no}/learning")
def vendor_learning(
    erp_no: str, session: SessionDep, connection: ConnectionDep, user: UserDep
) -> dict[str, Any]:
    """B4b: what we learned from people's corrections on this vendor's invoices."""
    from app.services.invoices import learning

    vendor = session.execute(
        text(q.VENDOR_BY_NO), {"company_id": connection.company_id, "erp_no": erp_no}
    ).first()
    if vendor is None:
        raise HTTPException(status_code=404, detail=f"Vendor {erp_no} not found")
    return learning.for_vendor(session, vendor.id)


@router.delete("/vendors/{erp_no}/lessons/{lesson_id}")
def delete_lesson(
    erp_no: str,
    lesson_id: uuid.UUID,
    session: SessionDep,
    connection: ConnectionDep,
    user: Annotated[CurrentUser, Depends(require_roles("vendor_master", "ap_manager"))],
) -> dict[str, Any]:
    from app.services.invoices import learning

    vendor = session.execute(
        text(q.VENDOR_BY_NO), {"company_id": connection.company_id, "erp_no": erp_no}
    ).first()
    if vendor is None or not learning.delete(session, vendor.id, lesson_id):
        raise HTTPException(status_code=404, detail="Lesson not found")
    audit.record(session, audit.actor_for(user), "vendor.lesson_deleted", "vendor", vendor.id,
                 after={"lesson_id": str(lesson_id)})  # fmt: skip
    session.commit()
    return {"ok": True, "message": "Forgotten"}


@router.put("/vendors/{erp_no}/no-po")
def set_no_po_needed(
    erp_no: str,
    body: NoPoIn,
    session: SessionDep,
    connection: ConnectionDep,
    user: Annotated[CurrentUser, Depends(require_roles("vendor_master", "ap_manager"))],
) -> dict[str, Any]:
    """B3: this vendor may bill without a PO (electricity, rent ...): the "no PO" check passes.
    Kept in our database; the BC sync never changes it."""
    row = session.execute(
        text(q.SET_NO_PO_NEEDED),
        {"value": body.no_po_needed, "company_id": connection.company_id, "erp_no": erp_no},
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Vendor {erp_no} not found")
    audit.record(
        session,
        audit.actor_for(user),
        "vendor.no_po_needed",
        "vendor",
        row.id,
        after={"vendor": erp_no, "no_po_needed": body.no_po_needed},
    )
    session.commit()
    return {"ok": True, "message": f"{erp_no}: " + ("may bill without a PO" if body.no_po_needed
                                                    else "needs a PO")}  # fmt: skip


@router.get("/purchase-orders", response_model=list[OrderOut])
def purchase_orders(session: SessionDep, connection: ConnectionDep) -> list[OrderOut]:
    params = {"company_id": connection.company_id}
    lines: dict[object, list[OrderLineOut]] = defaultdict(list)
    claimed = {
        r.purchase_order_line_id: r.claimed
        for r in session.execute(text(mq.CLAIMED_BY_PO_LINE), params)
    }
    for r in session.execute(text(q.LIST_ORDER_LINES), params):
        lines[r.purchase_order_id].append(
            OrderLineOut(
                line_no=r.erp_line_no,
                description=r.description,
                uom=r.uom,
                qty_ordered=r.qty_ordered,
                qty_received=r.qty_received,
                qty_invoiced=r.qty_invoiced,
                qty_claimed=claimed.get(r.id, Decimal(0)),
                unit_cost=r.unit_cost,
                hsn_sac_code=r.hsn_sac_code,
                location_code=r.location_code,
                dimension_1_code=r.dimension_1_code,
                dimension_2_code=r.dimension_2_code,
            )
        )
    receipts: dict[object, list[ReceiptOut]] = defaultdict(list)
    for r in session.execute(text(q.LIST_ORDER_RECEIPTS), params):
        receipts[r.purchase_order_id].append(
            ReceiptOut(
                receipt_no=r.receipt_no,
                receipt_date=r.receipt_date,
                vendor_shipment_no=r.vendor_shipment_no,
            )
        )
    return [
        OrderOut(
            po_no=r.po_no,
            order_date=r.order_date,
            status=r.status,
            vendor_no=r.vendor_no,
            vendor_name=r.vendor_name,
            amount_excl_tax=r.amount_excl_tax,
            lines=lines[r.id],
            receipts=receipts[r.id],
        )
        for r in session.execute(text(q.LIST_ORDERS), params)
    ]
