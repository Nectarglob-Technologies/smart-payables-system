"""B3: PO, date, GST-credit-deadline and place-of-supply checks; reason codes; ageing."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.rules import engine
from app.services.bc_sync.mapping import map_location
from app.services.exceptions import ageing
from app.services.exceptions import reasons as rs
from app.services.validation import checks as c
from tests.test_rules import EVALUATORS

D = Decimal
TODAY = date(2026, 12, 16)
APEX_ID, OTHER_ID = uuid.uuid4(), uuid.uuid4()
APEX = c.VendorFacts(APEX_ID, "SP-V001", "Apex Steel", "AAACA5678M", frozenset({"24AAACA5678M1ZD"}))
PO_1001 = c.PoFacts("PO-1001", APEX_ID, "SP-V001", "released", date(2026, 11, 1),
                    frozenset({"PUNE"}), frozenset({"27"}))  # fmt: skip


def invoice(**changes: Any) -> SimpleNamespace:
    base = dict(invoice_date=date(2026, 11, 12), buyer_gstin="27AABCS1234K1ZG",
                place_of_supply_state=None, cgst_amount=D(0), sgst_amount=D(0),
                igst_amount=D("10800"))  # fmt: skip
    return SimpleNamespace(**(base | changes))


def facts(inv: Any = None, **changes: Any) -> c.OrderFacts:
    base: dict[str, Any] = dict(invoice=inv or invoice(), vendor=APEX, today=TODAY,
                                referenced=("PO-1001",), pos={"PO-1001": PO_1001}, open_pos=2)  # fmt: skip
    return c.OrderFacts(**(base | changes))


def outcome(results: list[c.Result], code: str) -> tuple[str, str | None]:
    found = [r for r in results if r.check_code == code]
    assert found, f"no {code} result"
    worst = next((r for r in found if r.outcome == "fail"), found[0])
    return worst.outcome, worst.exception_type


def test_clean_invoice_passes() -> None:
    results = c.order_checks(facts())
    assert {r.outcome for r in results} == {"pass"}


@pytest.mark.parametrize(
    ("changes", "code", "expected"),
    [
        ({"referenced": ("PO-9999",), "pos": {}}, "po", ("fail", "po_problem")),
        ({"pos": {"PO-1001": PO_1001.__class__(**{**PO_1001.__dict__, "vendor_id": OTHER_ID,
                                                    "vendor_no": "SP-V002"})}},
         "po", ("fail", "po_problem")),
        ({"pos": {"PO-1001": PO_1001.__class__(**{**PO_1001.__dict__, "status": "closed"})}},
         "po", ("fail", "po_problem")),
        ({"referenced": (), "pos": {}, "open_pos": 0}, "po", ("fail", "po_problem")),
        ({"referenced": (), "pos": {}, "open_pos": 1}, "po", ("pass", None)),
        ({"referenced": (), "pos": {}, "open_pos": 0, "no_po_needed": True}, "po", ("pass", None)),
        ({"vendor": None}, "po", ("skipped", None)),
    ],
)  # fmt: skip
def test_po_checks(changes: dict[str, Any], code: str, expected: tuple[str, str | None]) -> None:
    assert outcome(c.order_checks(facts(**changes)), code) == expected


def test_dates() -> None:
    future = c.order_checks(facts(invoice(invoice_date=TODAY + timedelta(days=1))))
    assert outcome(future, "invoice_date") == ("fail", "invoice_date")
    before_po = c.order_checks(facts(invoice(invoice_date=date(2026, 10, 30))))
    assert outcome(before_po, "po_date") == ("fail", "po_problem")
    old = facts(invoice(invoice_date=date(2026, 5, 1)), referenced=(), pos={})
    assert outcome(c.order_checks(old), "invoice_age") == ("warn", None)


@pytest.mark.parametrize(
    ("invoice_date", "deadline"),
    [(date(2026, 11, 15), date(2027, 11, 30)), (date(2027, 3, 31), date(2027, 11, 30)),
     (date(2027, 4, 1), date(2028, 11, 30))],
)  # fmt: skip
def test_itc_deadline(invoice_date: date, deadline: date) -> None:
    assert c.itc_deadline(invoice_date) == deadline


def test_itc_deadline_check() -> None:
    late = facts(invoice(invoice_date=date(2025, 3, 10)), referenced=(), pos={})
    assert outcome(c.order_checks(late), "itc_deadline") == ("fail", "gst")
    soon = facts(invoice(invoice_date=date(2026, 1, 10)), referenced=(), pos={},
                 today=date(2026, 11, 10))  # fmt: skip
    assert outcome(c.order_checks(soon), "itc_deadline") == ("warn", None)
    no_gst = facts(invoice(invoice_date=date(2025, 3, 10), igst_amount=D(0)), referenced=(), pos={})
    assert outcome(c.order_checks(no_gst), "itc_deadline") == ("skipped", None)


def test_place_of_supply() -> None:
    wrong_gstin = c.order_checks(facts(invoice(buyer_gstin="29AABCS1234K1ZC")))
    assert outcome(wrong_gstin, "place_of_supply") == ("fail", "gst")
    wrong_place = c.order_checks(facts(invoice(place_of_supply_state="29")))
    assert outcome(wrong_place, "place_of_supply") == ("fail", "gst")
    unknown = PO_1001.__class__(**{**PO_1001.__dict__, "states": frozenset()})
    assert outcome(c.order_checks(facts(pos={"PO-1001": unknown})), "place_of_supply") == (
        "skipped",
        None,
    )


def test_same_pan_on_several_codes_asks_a_person() -> None:
    f = c.GstFacts(SimpleNamespace(), [], None, None, pan_codes=("SP-V001", "SP-V901"))
    found = c._vendor_checks(f)[0]
    assert found.outcome == "fail" and found.exception_type == "vendor_unknown"
    assert "SP-V001, SP-V901" in found.message


def test_location_state() -> None:
    row, _ = map_location(
        {"code": "pune", "stateCode": "MH", "gstRegistrationNo": ""}, {"MH": "27"}
    )
    assert row is not None and row["gst_state_code"] == "27" and row["code"] == "PUNE"
    row, _ = map_location({"code": "BLR", "gstRegistrationNo": "29AABCS1234K1ZC"}, {})
    assert row is not None and row["gst_state_code"] == "29"


# ------------------------------------------------------------------ reasons and ageing

TEMPLATE = json.loads(
    (Path(__file__).resolve().parents[1] / "rule_templates" / "resolution_reasons.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("use_zen", EVALUATORS)
def test_reasons_per_type(use_zen: bool) -> None:
    rows = engine.evaluate(TEMPLATE, {"exceptionType": "po_problem"}, use_zen=use_zen)
    codes = [r["code"] for r in rows]
    assert codes[-1] == "OTHER" and "PO_RAISED" in codes and "PRICE_ACCEPTED" not in codes
    other = rows[-1]
    assert other["noteRequired"] is True and other["closeAs"] == ""


def test_every_exception_type_has_its_own_reasons() -> None:
    for t in ("gst", "po_problem", "invoice_date", "price_variance", "quantity_variance",
              "missing_po", "missing_receipt", "vendor_unknown", "other", "itc_risk"):  # fmt: skip
        rows = engine.evaluate(TEMPLATE, {"exceptionType": t}, use_zen=False)
        assert len(rows) >= 2, t


def test_reason_labels() -> None:
    reasons = [
        rs.Reason("PO_RAISED", "PO raised or corrected in BC", "purchase", "resolved", False)
    ]
    assert rs.label("PO_RAISED", reasons) == "PO raised or corrected in BC"
    assert rs.label("auto_cleared") == rs.SYSTEM["auto_cleared"]
    assert rs.label("waived") == rs.BEFORE_B3  # closed before B3
    assert rs.label(None) is None
    assert reasons[0].fits("resolved") and not reasons[0].fits("waived")


def test_ageing_buckets_and_time_per_team() -> None:
    assert [ageing.bucket(d) for d in (0, 2, 3, 8, 16, 30, 31)] == [
        "0-2 days", "0-2 days", "3-7 days", "8-15 days", "16-30 days", "16-30 days",
        "over 30 days",
    ]  # fmt: skip
    t0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
    held = ageing.held_by_team(
        [
            ("purchase", t0),
            ("stores", t0 + timedelta(hours=5)),
            ("purchase", t0 + timedelta(hours=7)),
        ],
        t0 + timedelta(hours=10),
    )
    assert held == {"Purchase": 8.0, "Stores": 2.0}


def test_ageing_csv() -> None:
    text = ageing.to_csv(
        [
            {
                "invoice_no": "INV/1",
                "overdue": True,
                "held_hours": {"Purchase": 3.5},
                "created_at": datetime(2026, 12, 1, 9, 30),
            }
        ]  # fmt: skip
    )
    lines = text.lstrip("﻿").splitlines()
    assert lines[0].startswith("Invoice,") and "INV/1" in lines[1] and "Purchase 3.5h" in lines[1]
    assert ",yes," in lines[1] and "01-12-2026 09:30" in lines[1]
