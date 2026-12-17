"""B2 matching: units, charges, a person's receipts (no database)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.services.matching import charges, units
from app.services.matching import engine as e
from app.services.matching.workbench import actions_for

D = Decimal
TOL = e.Tolerance(D(2), D(5000), charge_pct=D(2), charge_amount=D(1000))
ROD, BOLT = uuid.uuid4(), uuid.uuid4()


def receipt(no: str, day: int, qty: str) -> e.Receipt:
    return e.Receipt(uuid.uuid4(), no, date(2026, 11, day), D(qty))


def rod_po(*receipts: e.Receipt, uom: str = "KG") -> e.PoLine:
    return e.PoLine(uuid.uuid4(), "PO-1001", date(2026, 11, 1), 10000, "item", ROD, "MS rod",
                    None, D(60), D(0), D(2000), D(2000), receipts, uom, (("MT", D(1000)),))  # fmt: skip


def line(
    no: int, item: uuid.UUID | None, desc: str, qty: str, price: str, **kw: object
) -> e.InvoiceLine:
    base = e.InvoiceLine(
        uuid.uuid4(), no, desc, item, None, D(qty), D(price), D(qty) * D(price), D(18)
    )
    return replace(base, **kw)  # type: ignore[arg-type]


# ------------------------------------------------------------------ units


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [("MT", "KG", D(1000)), ("Kgs.", "kg", D(1)), ("Nos", "PCS", D(1)), ("DOZ", "Nos", D(12)),
     ("KG", "MT", D("0.001")), ("Ton", "Kg", D(1000)), (None, "KG", D(1)), ("BOX", "PCS", None),
     ("KG", "PCS", None)],
)  # fmt: skip
def test_unit_factor(a: str | None, b: str | None, expected: Decimal | None) -> None:
    assert units.factor(a, b, {}) == expected


def test_item_units_from_bc_win() -> None:
    assert units.factor("BOX", "PCS", {"BOX": D(100), "PCS": D(1)}) == D(100)


def test_invoice_in_tonnes_matches_po_in_kg() -> None:
    po = rod_po(receipt("GRN-501", 5, "1200"))
    result = e.match([line(1, ROD, "MS rod", "1.2", "60000", uom="MT")], [po], {"PO-1001"}, TOL)
    assert result.status == "matched"
    assert result.allocations[0].qty == D("1200.000")
    assert "1.2 MT = 1200 KG" in result.notes[0]


def test_unknown_unit_is_noted() -> None:
    po = rod_po(receipt("GRN-501", 5, "1000"))
    result = e.match([line(1, ROD, "MS rod", "10", "6000", uom="BUNDLE")], [po], {"PO-1001"}, TOL)
    assert "no conversion known" in result.notes[0]


# ------------------------------------------------------------------ charges


@pytest.mark.parametrize(
    ("desc", "hsn", "has_item", "expected"),
    [("Freight charges", None, False, "freight"), ("Transportation", "996511", False, "freight"),
     ("Packing & forwarding", None, False, "packing"), ("Loading/unloading charges", None, False, "loading"),
     ("Transit insurance", None, False, "insurance"), ("Service charges", None, False, "other"),
     ("MS rod 12mm", "7214", False, None), ("Freight charges", None, True, None)],
)  # fmt: skip
def test_classify(desc: str, hsn: str | None, has_item: bool, expected: str | None) -> None:
    assert charges.classify(desc, hsn, has_item) == expected


def test_spread_by_value_adds_up() -> None:
    shares = charges.spread(
        D(1000), [("a", D(1), D(100)), ("b", D(1), D(100)), ("c", D(1), D(100))], "value"
    )
    assert [s for _, s in shares] == [D("333.33"), D("333.33"), D("333.34")]


def test_spread_by_quantity() -> None:
    shares = charges.spread(D(900), [("a", D(200), D(5)), ("b", D(100), D(500))], "quantity")
    assert dict(shares) == {"a": D("600.00"), "b": D("300.00")}


def test_small_unplanned_charge_is_within_tolerance() -> None:
    po = rod_po(receipt("GRN-501", 5, "1000"))
    lines = [
        line(1, ROD, "MS rod", "1000", "60"),
        line(2, None, "Loading charges", "1", "500", charge_type="loading"),
    ]
    result = e.match(lines, [po], {"PO-1001"}, TOL)
    v = next(v for v in result.variances if v.variance_type == "extra_charge")
    assert v.within_tolerance and result.status == "within_tolerance"


def test_large_unplanned_charge_needs_a_decision() -> None:
    po = rod_po(receipt("GRN-501", 5, "1000"))
    lines = [
        line(1, ROD, "MS rod", "1000", "60"),
        line(2, None, "Loading charges", "1", "3000", charge_type="loading"),
    ]
    result = e.match(lines, [po], {"PO-1001"}, TOL)
    v = next(v for v in result.variances if v.variance_type == "extra_charge")
    assert not v.within_tolerance and e.EXCEPTION_FOR["extra_charge"] == "missing_po"


def test_assigned_charge_is_left_out() -> None:
    po = rod_po(receipt("GRN-501", 5, "1000"))
    lines = [line(1, ROD, "MS rod", "1000", "60"),
             line(2, None, "Freight", "1", "5000", charge_type="freight", charge_assigned=True)]  # fmt: skip
    result = e.match(lines, [po], {"PO-1001"}, TOL)
    assert result.status == "matched" and not result.variances


# ------------------------------------------------------------------ a person's receipts


def test_persons_receipts_are_used() -> None:
    old, new = receipt("GRN-501", 5, "600"), receipt("GRN-502", 9, "400")
    po = rod_po(old, new)
    picks = (e.ManualPick(new.id, D(400)), e.ManualPick(old.id, D(200)))
    result = e.match([line(1, ROD, "MS rod", "600", "60", manual=picks)], [po], {"PO-1001"}, TOL)
    got = {a.receipt_id: a.qty for a in result.allocations}
    assert got == {new.id: D(400), old.id: D(200)}
    assert {a.method for a in result.allocations} == {"manual"}


def test_picks_of_unknown_receipts_fall_back_to_automatic() -> None:
    old = receipt("GRN-501", 5, "1000")
    picks = (e.ManualPick(uuid.uuid4(), D(1000)),)
    result = e.match(
        [line(1, ROD, "MS rod", "1000", "60", manual=picks)], [rod_po(old)], {"PO-1001"}, TOL
    )
    assert result.allocations[0].receipt_id == old.id and result.allocations[0].method == "auto"


# ------------------------------------------------------------------ actions


def test_actions_per_difference() -> None:
    assert [a for a, _ in actions_for("price", "variance")] == ["accept", "debit_note"]
    assert [a for a, _ in actions_for("quantity", "variance")] == ["debit_note", "wait_for_receipt"]
    assert [a for a, _ in actions_for("quantity", "unmatched")] == ["wait_for_receipt"]
    assert [a for a, _ in actions_for("missing_po_line", "unmatched")] == ["accept", "debit_note"]
