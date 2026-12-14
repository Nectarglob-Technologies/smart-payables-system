"""Fake Business Central: the test scenarios from docs\\bc_test_data.md, no BC needed.

Same JSON shape as the real connector APIs. Tests can change records (update / remove);
each change gets a later lastModifiedDateTime, so delta syncs pick it up like in real BC.
"""

import copy
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.integrations.bc.base import BcEntity, BcRecord

_NAMESPACE = uuid.UUID("6f1d3c2a-5b8e-4a7d-9c3e-2a1b0c9d8e7f")
_START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

# Key field per entity, used to address records in update() / remove()
_KEYS: dict[BcEntity, tuple[str, ...]] = {
    BcEntity.COMPANY_GST_REGISTRATIONS: ("gstRegistrationNo",),
    BcEntity.VENDORS: ("number",),
    BcEntity.VENDOR_BANK_ACCOUNTS: ("vendorNumber", "code"),
    BcEntity.ITEMS: ("number",),
    BcEntity.PURCHASE_ORDERS: ("number",),
    BcEntity.PURCHASE_ORDER_LINES: ("documentNumber", "lineNo"),
    BcEntity.PURCHASE_RECEIPTS: ("number",),
    BcEntity.PURCHASE_RECEIPT_LINES: ("documentNumber", "lineNo"),
}


def _d(value: str) -> Decimal:
    return Decimal(value)


class FakeBcClient:
    def __init__(self) -> None:
        self._clock = _START
        self._data: dict[BcEntity, list[BcRecord]] = {entity: [] for entity in BcEntity}
        self._load_scenarios()

    # ------------------------------------------------------------------ BcClient

    def describe(self) -> str:
        return "fake (built-in test data)"

    def fetch(self, entity: BcEntity, modified_since: str | None = None) -> Iterator[BcRecord]:
        since = _parse(modified_since) if modified_since else None
        for record in self._data[entity]:
            if since is None or _parse(record["lastModifiedDateTime"]) > since:
                yield copy.deepcopy(record)

    # ------------------------------------------------------------------ test helpers

    def update(self, entity: BcEntity, key: tuple[Any, ...], **changes: Any) -> None:
        """Changes a record, as a user would in BC, e.g.
        update(BcEntity.VENDORS, ("SP-V001",), displayName="Apex Steel Ltd")."""
        record = self._find(entity, key)
        record.update(changes)
        record["lastModifiedDateTime"] = self._tick()

    def add(self, entity: BcEntity, record: BcRecord) -> None:
        key = tuple(record[k] for k in _KEYS[entity])
        record.setdefault("id", str(uuid.uuid5(_NAMESPACE, f"{entity}:{key}")))
        record["lastModifiedDateTime"] = self._tick()
        self._data[entity].append(record)

    def remove(self, entity: BcEntity, key: tuple[Any, ...]) -> None:
        self._data[entity].remove(self._find(entity, key))

    def _find(self, entity: BcEntity, key: tuple[Any, ...]) -> BcRecord:
        for record in self._data[entity]:
            if tuple(record[k] for k in _KEYS[entity]) == key:
                return record
        raise KeyError(f"{entity} {key} not found")

    def _tick(self) -> str:
        self._clock += timedelta(minutes=1)
        return self._clock.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    # ------------------------------------------------------------------ scenarios

    def _load_scenarios(self) -> None:
        add = self.add
        e = BcEntity

        add(e.COMPANY_GST_REGISTRATIONS, {"gstRegistrationNo": "27AABCS1234K1ZG", "stateCode": "MH",
            "gstStateCode": "27", "description": "Pune (main)"})  # fmt: skip
        add(e.COMPANY_GST_REGISTRATIONS, {"gstRegistrationNo": "29AABCS1234K1ZC", "stateCode": "KA",
            "gstStateCode": "29", "description": "Bengaluru"})  # fmt: skip

        for number, name, state, pan, gstin, email in [
            ("SP-V001", "Apex Steel Supplies", "GJ", "AAACA5678M", "24AAACA5678M1ZD", "accounts@apexsteel.example"),
            ("SP-V002", "Pune Fasteners Pvt Ltd", "MH", "AADCP4321Q", "27AADCP4321Q1Z3", "billing@punefasteners.example"),
            ("SP-V003", "Bright IT Services Pvt Ltd", "KA", "AAFCB8765R", "29AAFCB8765R1ZL", "finance@brightit.example"),
        ]:  # fmt: skip
            add(e.VENDORS, {"number": number, "displayName": name, "panNo": pan,
                "gstRegistrationNo": gstin, "gstVendorType": "Registered", "stateCode": state,
                "email": email, "phoneNumber": "+91 20 0000 0000", "blocked": " "})  # fmt: skip

        for vendor, name, account, ifsc in [
            ("SP-V001", "Apex Steel - Test Bank", "50100012349087", "SPTB0000101"),
            ("SP-V002", "Pune Fasteners - Test Bank", "000405012345", "SPTB0000202"),
            ("SP-V003", "Bright IT - Test Bank", "30123456789", "SPTB0000303"),
        ]:
            add(e.VENDOR_BANK_ACCOUNTS, {"vendorNumber": vendor, "code": "MAIN", "name": name,
                "bankAccountNo": account, "ifscCode": ifsc})  # fmt: skip

        for number, description, uom, item_type, hsn, group in [
            ("SP-ROD12", "MS steel rod 12mm", "KG", "Inventory", "7214", "SP-G18"),
            ("SP-PLATE5", "Steel plate 5mm", "PCS", "Inventory", "7208", "SP-G18"),
            ("SP-BOLT10", "Hex bolt M10", "PCS", "Inventory", "7318", "SP-G18"),
            ("SP-ITSUP", "IT support services", "HOUR", "Service", "998313", "SP-S18"),
        ]:
            add(e.ITEMS, {"number": number, "displayName": description, "type": item_type,
                "baseUnitOfMeasure": uom, "hsnSacCode": hsn, "gstGroupCode": group,
                "blocked": False})  # fmt: skip

        items = {r["number"]: r for r in self._data[e.ITEMS]}

        # Scenario A (worked example), B + C (two POs, one invoice), D (service, no receipt)
        orders = [
            ("PO-1001", "SP-V001", "SP-TEST-A", [("SP-ROD12", "1000", "1000", "60"), ("SP-PLATE5", "50", "40", "1200")]),
            ("PO-1002", "SP-V002", "SP-TEST-B", [("SP-BOLT10", "500", "500", "12")]),
            ("PO-1003", "SP-V002", "SP-TEST-C", [("SP-BOLT10", "300", "300", "12")]),
            ("PO-1004", "SP-V003", "SP-TEST-D", [("SP-ITSUP", "40", "0", "1500")]),
        ]  # fmt: skip
        for number, vendor, tag, lines in orders:
            amount = sum((_d(qty) * _d(cost) for _, qty, _, cost in lines), Decimal(0))
            add(e.PURCHASE_ORDERS, {"number": number, "vendorNumber": vendor, "vendorOrderNo": tag,
                "orderDate": "2026-11-01", "status": "Released", "currencyCode": "",
                "amountExcludingTax": amount})  # fmt: skip
            for index, (item_no, qty, received, cost) in enumerate(lines, start=1):
                item = items[item_no]
                add(e.PURCHASE_ORDER_LINES, {"documentNumber": number, "lineNo": 10000 * index,
                    "lineType": "Item", "itemNumber": item_no, "glAccountNumber": "",
                    "description": item["displayName"], "unitOfMeasure": item["baseUnitOfMeasure"],
                    "quantity": _d(qty), "quantityReceived": _d(received),
                    "quantityInvoiced": Decimal(0), "directUnitCost": _d(cost),
                    "lineDiscountPercent": Decimal(0), "hsnSacCode": item["hsnSacCode"],
                    "gstGroupCode": item["gstGroupCode"],
                    "expectedReceiptDate": "2026-11-08"})  # fmt: skip

        receipts = [
            ("GRN-501", "PO-1001", "DC-501", "2026-11-08", [(1, "SP-ROD12", 10000, "600"), (2, "SP-PLATE5", 20000, "40")]),
            ("GRN-502", "PO-1001", "DC-502", "2026-11-10", [(1, "SP-ROD12", 10000, "400")]),
            ("GRN-611", "PO-1002", "DC-611", "2026-11-09", [(1, "SP-BOLT10", 10000, "500")]),
            ("GRN-612", "PO-1003", "DC-612", "2026-11-11", [(1, "SP-BOLT10", 10000, "300")]),
        ]  # fmt: skip
        orders_by_no = {o["number"]: o for o in self._data[e.PURCHASE_ORDERS]}
        for number, order_no, challan, posting_date, receipt_lines in receipts:
            add(e.PURCHASE_RECEIPTS, {"number": number, "vendorNumber": orders_by_no[order_no]["vendorNumber"],
                "orderNumber": order_no, "postingDate": posting_date,
                "vendorShipmentNo": challan})  # fmt: skip
            for index, item_no, order_line, qty in receipt_lines:
                item = items[item_no]
                add(e.PURCHASE_RECEIPT_LINES, {"documentNumber": number, "lineNo": 10000 * index,
                    "orderNumber": order_no, "orderLineNo": order_line, "itemNumber": item_no,
                    "description": item["displayName"], "unitOfMeasure": item["baseUnitOfMeasure"],
                    "quantity": _d(qty), "quantityInvoiced": Decimal(0),
                    "directUnitCost": self._find(e.PURCHASE_ORDER_LINES, (order_no, order_line))["directUnitCost"]})  # fmt: skip


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
