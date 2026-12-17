"""Runs the BC sync: one step per entity group, in dependency order.

Each step is recorded in sync_run (succeeded / partial = done with warnings / failed). A step
runs inside a savepoint: if it fails, its changes are undone, earlier steps stay, and later
steps are skipped (they depend on it). "delta" reads only what changed since the stored
cursor; "full" reads everything and also closes orders that BC no longer lists.
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.bc.base import BcClient, BcEntity, BcRecord
from app.services.bc_sync import mapping
from app.services.bc_sync import sql as q

SyncMode = Literal["full", "delta"]
MAX_WARNINGS_STORED = 50


@dataclass(frozen=True)
class BcConnection:
    id: uuid.UUID
    company_id: uuid.UUID
    company_name: str
    environment_name: str


@dataclass
class StepResult:
    step: str
    status: str = "succeeded"
    records_read: int = 0
    records_written: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    # A9: records left out on purpose (comment lines, text-only receipt lines): not a problem,
    # but counted, so "read" minus "written" always adds up
    ignored: dict[str, int] = field(default_factory=dict)

    def ignore(self, reason: str) -> None:
        self.ignored[reason] = self.ignored.get(reason, 0) + 1


@dataclass
class SyncSummary:
    mode: SyncMode
    steps: list[StepResult]

    @property
    def ok(self) -> bool:
        return all(s.status in ("succeeded", "partial") for s in self.steps)


def load_connection(session: Session, tenant_code: str, company_name: str) -> BcConnection | None:
    row = session.execute(
        text(q.GET_CONNECTION), {"tenant_code": tenant_code, "company_name": company_name}
    ).first()
    if row is None:
        return None
    return BcConnection(
        id=row.id,
        company_id=row.company_id,
        company_name=row.company_name,
        environment_name=row.environment_name,
    )


class BcSync:
    def __init__(
        self,
        session: Session,
        client: BcClient,
        connection: BcConnection,
        *,
        bank_hash_key: bytes,
        commit: bool = True,
    ) -> None:
        self.session = session
        self.client = client
        self.connection = connection
        self.bank_hash_key = bank_hash_key
        self._commit_enabled = commit  # tests pass False and roll everything back
        self.local_currency = "INR"  # A9: BC's local currency, read in the first step

    # (step name in sync_run, handler) in dependency order: vendors before their orders, etc.
    def _steps(self) -> list[tuple[str, Callable[[StepResult, SyncMode], None]]]:
        return [
            ("gst_setup", self._sync_company_gst_registrations),
            ("vendor", self._sync_vendors),
            ("vendor_bank_account", self._sync_bank_accounts),
            ("item", self._sync_items),
            ("purchase_order", self._sync_purchase_orders),
            ("goods_receipt", self._sync_goods_receipts),
            ("vendor_ledger", self._sync_payments),
        ]

    def run(self, mode: SyncMode = "delta") -> SyncSummary:
        summary = SyncSummary(mode=mode, steps=[])
        for step_name, handler in self._steps():
            result = StepResult(step=step_name)
            summary.steps.append(result)
            run_id = self._scalar(
                q.START_RUN,
                connection_id=self.connection.id,
                entity=step_name,
                mode=mode,
            )
            try:
                with self.session.begin_nested():
                    handler(result, mode)
                result.status = "partial" if result.warnings else "succeeded"
            except Exception as exc:
                result.status = "failed"
                result.error = f"{type(exc).__name__}: {exc}"
            self._finish_run(run_id, result)
            if result.status == "failed":
                self._exec(
                    q.MARK_CONNECTION_ERROR,
                    connection_id=self.connection.id,
                    error=f"{step_name}: {result.error}"[:2000],
                )
                self._commit()
                return summary
            self._commit()
        self._exec(q.MARK_CONNECTION_OK, connection_id=self.connection.id)
        self._commit()
        return summary

    # ------------------------------------------------------------------ steps

    def _sync_company_gst_registrations(self, result: StepResult, mode: SyncMode) -> None:
        self._read_local_currency()
        registrations = self._fetch(BcEntity.COMPANY_GST_REGISTRATIONS, mode, result)
        for record in registrations:
            row, warnings = mapping.map_company_gst_registration(record)
            result.warnings += warnings
            if row is None:
                continue
            written = self._first(
                q.UPSERT_COMPANY_GST_REGISTRATION, company_id=self.connection.company_id, **row
            )
            if written is None:
                result.warnings.append(f"GSTIN {row['gstin']} belongs to another company: skipped")
            else:
                result.records_written += 1
        self._sync_locations(result, mode, registrations)

    def _sync_locations(
        self, result: StepResult, mode: SyncMode, registrations: list[BcRecord]
    ) -> None:
        """B3: locations and their GST state (connector 1.3). Older connectors: a warning, and
        the place-of-supply check is skipped."""
        try:
            records = self._fetch(BcEntity.LOCATIONS, mode, result)
        except Exception as exc:
            if "404" in str(exc):
                result.warnings.append(
                    "locations: not available from BC yet (connector 1.3 adds it): the "
                    "place-of-supply check is skipped"
                )
                return
            raise
        gst_states = {
            mapping.text(r.get("stateCode")).upper(): mapping.text(r.get("gstStateCode"))
            for r in registrations
            if r.get("stateCode") and r.get("gstStateCode")
        }
        for record in records:
            row, warnings = mapping.map_location(record, gst_states)
            result.warnings += warnings
            if row is None:
                continue
            self._exec(q.UPSERT_LOCATION, company_id=self.connection.company_id, **row)
            result.records_written += 1

    def _sync_vendors(self, result: StepResult, mode: SyncMode) -> None:
        for record in self._fetch(BcEntity.VENDORS, mode, result):
            row, warnings = mapping.map_vendor(record)
            result.warnings += warnings
            if row is None:
                continue
            gstin, gstin_state = row.pop("gstin"), row.pop("gstin_state")
            vendor = self._first(q.UPSERT_VENDOR, company_id=self.connection.company_id, **row)
            if vendor is None:
                raise RuntimeError(f"vendor {row['erp_no']} was not saved")
            if gstin:
                self._exec(
                    q.UPSERT_VENDOR_GSTIN, vendor_id=vendor.id, gstin=gstin, state_code=gstin_state
                )
                self._exec(q.UNSET_OTHER_PRIMARY_GSTINS, vendor_id=vendor.id, gstin=gstin)
            result.records_written += 1

    def _sync_bank_accounts(self, result: StepResult, mode: SyncMode) -> None:
        vendors = self._ids(q.VENDOR_IDS)
        for record in self._fetch(BcEntity.VENDOR_BANK_ACCOUNTS, mode, result):
            row, warnings = mapping.map_vendor_bank_account(record, self.bank_hash_key)
            result.warnings += warnings
            if row is None:
                continue
            vendor_no = row.pop("vendor_no")
            vendor_id = vendors.get(vendor_no)
            if vendor_id is None:
                result.warnings.append(f"bank account for unknown vendor {vendor_no}: skipped")
                continue
            account = self._first(q.UPSERT_VENDOR_BANK_ACCOUNT, vendor_id=vendor_id, **row)
            if account is None:
                raise RuntimeError(f"bank account of vendor {vendor_no} was not saved")
            replaced = self.session.execute(
                text(q.DEACTIVATE_REPLACED_BANK_ACCOUNTS),
                {"vendor_id": vendor_id, "erp_id": row["erp_id"], "keep_id": account.id},
            ).all()
            for old in replaced:
                # A changed account in BC is a fraud signal; A4 turns this into an alert.
                result.warnings.append(
                    f"vendor {vendor_no}: bank account changed in BC "
                    f"(…{old.account_last4} -> …{row['account_last4']})"
                )
            result.records_written += 1

    def _sync_items(self, result: StepResult, mode: SyncMode) -> None:
        for record in self._fetch(BcEntity.ITEMS, mode, result):
            row, warnings = mapping.map_item(record)
            result.warnings += warnings
            if row is None:
                continue
            self._exec(q.UPSERT_ITEM, company_id=self.connection.company_id, **row)
            result.records_written += 1
        self._sync_item_units(result, mode)

    def _sync_item_units(self, result: StepResult, mode: SyncMode) -> None:
        """B2: the units each item is bought in (connector 1.2). Older connectors: a warning."""
        try:
            records = self._fetch(BcEntity.ITEM_UNITS_OF_MEASURE, mode, result)
        except Exception as exc:
            if "404" in str(exc):
                result.warnings.append(
                    "itemUnitsOfMeasure: not available from BC yet (connector 1.2 adds it): "
                    "invoices in another unit than the PO aren't converted"
                )
                return
            raise
        items = self._ids(q.ITEM_IDS)
        for record in records:
            row, warnings = mapping.map_item_unit(record)
            result.warnings += warnings
            if row is None:
                continue
            item_id = items.get(row.pop("item_no"))
            if item_id is None:
                result.ignore("units of unknown items")
                continue
            self._exec(q.UPSERT_ITEM_UNIT, item_id=item_id, **row)
            result.records_written += 1

    def _sync_purchase_orders(self, result: StepResult, mode: SyncMode) -> None:
        vendors = self._ids(q.VENDOR_IDS)
        seen: list[uuid.UUID] = []
        for record in self._fetch(BcEntity.PURCHASE_ORDERS, mode, result):
            row, warnings = mapping.map_purchase_order(record)
            result.warnings += warnings
            if row is None:
                continue
            if not mapping.text(record.get("currencyCode")):  # blank in BC = local currency
                row["currency"] = self.local_currency
            seen.append(row["erp_id"])
            vendor_no = row.pop("vendor_no")
            vendor_id = vendors.get(vendor_no)
            if vendor_id is None:
                result.warnings.append(f"order {row['po_no']}: unknown vendor {vendor_no}, skipped")
                continue
            self._exec(
                q.UPSERT_PURCHASE_ORDER,
                company_id=self.connection.company_id,
                vendor_id=vendor_id,
                **row,
            )
            result.records_written += 1

        orders = self._ids(q.ORDER_IDS)
        items = self._ids(q.ITEM_IDS)
        for record in self._fetch(BcEntity.PURCHASE_ORDER_LINES, mode, result):
            row, warnings = mapping.map_purchase_order_line(record)
            result.warnings += warnings
            if row is None:
                if not warnings:
                    result.ignore("comment/text order lines")
                continue
            po_no, item_no = row.pop("po_no"), row.pop("item_no")
            order_id = orders.get(po_no)
            if order_id is None:
                result.warnings.append(
                    f"line {row['erp_line_no']} of unknown order {po_no}: skipped"
                )
                continue
            self._exec(
                q.UPSERT_PURCHASE_ORDER_LINE,
                purchase_order_id=order_id,
                item_id=items.get(item_no) if item_no else None,
                **row,
            )
            result.records_written += 1

        if mode == "full":
            closed = self.session.execute(
                text(q.CLOSE_MISSING_ORDERS),
                {"company_id": self.connection.company_id, "seen_ids": seen},
            ).all()
            if closed:
                result.warnings.append(
                    "closed orders no longer in BC: " + ", ".join(r.po_no for r in closed)
                )

    def _sync_payments(self, result: StepResult, mode: SyncMode) -> None:
        """What's been paid on our posted invoices (MSME payment deadlines, A8).

        Invoices changed since the last run (e.g. closed by a payment), plus every invoice
        still open: a part payment adds an application in BC without changing the invoice's
        own ledger entry, so a delta read alone would miss it (B0).
        """
        records: dict[str, BcRecord] = {}
        for entity in (BcEntity.POSTED_PURCHASE_INVOICES, BcEntity.OPEN_PURCHASE_INVOICES):
            try:
                fetched = (
                    self._fetch(entity, mode, result)
                    if entity == BcEntity.POSTED_PURCHASE_INVOICES
                    else self._fetch_all(entity, result)
                )
            except Exception as exc:
                if "404" in str(exc):  # page not in this connector version yet
                    result.warnings.append(
                        f"{entity}: not available from BC yet (connector 1.1 adds it)"
                    )
                    continue
                raise
            for record in fetched:
                records[str(record.get("number"))] = record
        for record in records.values():
            row, warnings = mapping.map_posted_invoice(record)
            result.warnings += warnings
            if row is None:
                continue
            draft, gst = row.pop("pre_assigned_no"), row.pop("gst_amount")
            tds = row.pop("tds_amount", None)
            if draft and self._finish_created(draft, row["posted_no"], gst, tds):
                result.records_written += 1
            if self._first(q.UPDATE_INVOICE_PAYMENT, company_id=self.connection.company_id, **row):
                result.records_written += 1
        result.records_written += self._finish_credit_memos(result)

    def _company(self) -> Any:
        from app.core.users import CompanyContext

        row = self._first(q.COMPANY_OF_CONNECTION, company_id=self.connection.company_id)
        return None if row is None else CompanyContext(row.tenant_id, row.id, row.name)

    def _finish_created(self, draft_no: str, posted_no: str, gst: Any, tds: Any = None) -> bool:
        """B6a: an invoice we created in BC (ERP_POST_MODE=create) was posted there."""
        from app.services.approvals import posting  # (posting doesn't import the sync)

        company = self._company()
        if company is None:
            return False
        return posting.finish_from_erp(self.session, company, draft_no, posted_no, gst, tds)

    def _finish_credit_memos(self, result: StepResult) -> int:
        """B6b: credit memos we created in BC (ERP_POST_MODE=create) that were posted there:
        asked from the connector's posting requests (only while some are waiting)."""
        from app.services.approvals import posting
        from app.services.approvals import sql as aq

        ask = getattr(self.client, "posting_request", None)
        company = self._company()
        if ask is None or company is None:
            return 0
        done = 0
        for note in self.session.execute(
            text(aq.DEBIT_NOTES_IN_ERP), {"company_id": company.company_id}
        ).all():
            try:
                request = ask(f"create_credit_memo:{note.id}")
            except Exception as exc:  # BC busy or an older connector: try again next sync
                result.warnings.append(f"credit memo of {note.debit_note_no}: {exc}")
                continue
            if request and posting.finish_credit_memo_from_erp(
                self.session, company, note.id, request
            ):
                done += 1
        return done

    def _sync_goods_receipts(self, result: StepResult, mode: SyncMode) -> None:
        vendors = self._ids(q.VENDOR_IDS)
        orders = self._ids(q.ORDER_IDS)
        for record in self._fetch(BcEntity.PURCHASE_RECEIPTS, mode, result):
            row, warnings = mapping.map_purchase_receipt(record)
            result.warnings += warnings
            if row is None:
                continue
            vendor_no, po_no = row.pop("vendor_no"), row.pop("po_no")
            vendor_id = vendors.get(vendor_no)
            if vendor_id is None:
                result.warnings.append(
                    f"receipt {row['receipt_no']}: unknown vendor {vendor_no}, skipped"
                )
                continue
            self._exec(
                q.UPSERT_GOODS_RECEIPT,
                company_id=self.connection.company_id,
                vendor_id=vendor_id,
                purchase_order_id=orders.get(po_no) if po_no else None,
                **row,
            )
            result.records_written += 1

        receipts = self._ids(q.RECEIPT_IDS)
        items = self._ids(q.ITEM_IDS)
        order_lines = {
            (r.po_no, r.erp_line_no): r.id
            for r in self.session.execute(
                text(q.ORDER_LINE_IDS), {"company_id": self.connection.company_id}
            )
        }
        for record in self._fetch(BcEntity.PURCHASE_RECEIPT_LINES, mode, result):
            row, warnings = mapping.map_purchase_receipt_line(record)
            result.warnings += warnings
            if row is None:
                if not warnings:
                    result.ignore("text-only receipt lines (no quantity)")
                continue
            receipt_no, po_no, po_line_no, item_no = (
                row.pop("receipt_no"),
                row.pop("po_no"),
                row.pop("po_line_no"),
                row.pop("item_no"),
            )
            receipt_id = receipts.get(receipt_no)
            if receipt_id is None:
                result.warnings.append(f"line of unknown receipt {receipt_no}: skipped")
                continue
            self._exec(
                q.UPSERT_GOODS_RECEIPT_LINE,
                goods_receipt_id=receipt_id,
                purchase_order_line_id=order_lines.get((po_no, po_line_no)),
                item_id=items.get(item_no) if item_no else None,
                **row,
            )
            result.records_written += 1

    def _read_local_currency(self) -> None:
        """BC's local currency (General Ledger Setup -> LCY Code), kept on the connection.

        Order amounts with a blank currency in BC are in this currency. The quality report
        warns when it isn't INR (a test company copied from another country's demo data).
        """
        read = getattr(self.client, "local_currency", None)
        try:
            code = read() if read else None
        except Exception:  # not allowed or not available: keep assuming INR
            code = None
        if code:
            self.local_currency = str(code).upper()[:3]
            self._exec(q.SET_LOCAL_CURRENCY, connection_id=self.connection.id,
                       currency=self.local_currency)  # fmt: skip

    # ------------------------------------------------------------------ fetching and cursors

    def _fetch(self, entity: BcEntity, mode: SyncMode, result: StepResult) -> list[BcRecord]:
        """Reads an entity (all, or changes since the cursor) and moves its cursor forward.

        The cursor is written inside the step's savepoint, so a failed step keeps the old one.
        """
        since = self._scalar(q.GET_CURSOR, connection_id=self.connection.id, entity=entity.value)
        records = list(self.client.fetch(entity, since if mode == "delta" else None))
        result.records_read += len(records)
        newest = _newest(records)
        if newest is not None:
            self._exec(
                q.SET_CURSOR,
                connection_id=self.connection.id,
                entity=entity.value,
                cursor_value=mapping.cursor_text(newest),
            )
        return records

    def _fetch_all(self, entity: BcEntity, result: StepResult) -> list[BcRecord]:
        """Reads every record of a view that is always read in full (no cursor)."""
        records = list(self.client.fetch(entity, None))
        result.records_read += len(records)
        return records

    # ------------------------------------------------------------------ small helpers

    def _ids(self, statement: str) -> dict[str, uuid.UUID]:
        rows = self.session.execute(text(statement), {"company_id": self.connection.company_id})
        return {str(r[0]): r[1] for r in rows}

    def _exec(self, statement: str, **params: Any) -> None:
        self.session.execute(text(statement), params)

    def _first(self, statement: str, **params: Any) -> Any:
        return self.session.execute(text(statement), params).first()

    def _scalar(self, statement: str, **params: Any) -> Any:
        return self.session.execute(text(statement), params).scalar()

    def _finish_run(self, run_id: uuid.UUID, result: StepResult) -> None:
        ignored = [f"ignored: {count} {reason}" for reason, count in result.ignored.items()]
        details = (
            result.error or "\n".join([*result.warnings[:MAX_WARNINGS_STORED], *ignored]) or None
        )
        if result.warnings[MAX_WARNINGS_STORED:]:
            details = f"{details}\n… and {len(result.warnings) - MAX_WARNINGS_STORED} more"
        self._exec(
            q.FINISH_RUN,
            run_id=run_id,
            status=result.status,
            records_read=result.records_read,
            records_written=result.records_written,
            error=details,
        )

    def _commit(self) -> None:
        if self._commit_enabled:
            self.session.commit()
        else:
            self.session.flush()


def _newest(records: Iterable[BcRecord]) -> datetime | None:
    moments = [mapping.bc_datetime(r.get("lastModifiedDateTime")) for r in records]
    valid = [m for m in moments if m is not None]
    return max(valid) if valid else None
