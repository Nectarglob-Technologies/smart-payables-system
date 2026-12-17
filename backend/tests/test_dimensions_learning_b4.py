"""B4b: Division / Location split, per-vendor learning (no database)."""

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.ai.base import ExtractedInvoice, ExtractedLine, Field
from app.services.invoices import learning
from app.services.matching.dimensions import split

D = Decimal


def part(location: str, division: str, qty: str, amount: str, source: str = "receipt") -> Any:
    return SimpleNamespace(location_code=location, dimension_1_code=division, dimension_2_code=None,
                           qty=D(qty), amount=D(amount), source=source)  # fmt: skip


LINE = SimpleNamespace(qty=D(1000), taxable_amount=D("60000.00"))


def test_one_place_takes_the_whole_line() -> None:
    rows = split(LINE, [part("PUNE", "AUTO", "600", "36000"), part("PUNE", "AUTO", "400", "24000")])
    assert len(rows) == 1 and rows[0]["amount"] == D("60000.00") and rows[0]["qty"] == D(1000)


def test_two_locations_split_by_amount_and_add_up() -> None:
    rows = split(LINE, [part("PUNE", "AUTO", "600", "36000"), part("BLR", "AUTO", "400", "24000")])
    assert [(r["location_code"], r["amount"], r["qty"]) for r in rows] == [
        ("PUNE", D("36000.00"), D(600)),
        ("BLR", D("24000.00"), D(400)),
    ]
    odd = SimpleNamespace(qty=D(3), taxable_amount=D("100.00"))
    thirds = split(odd, [part(c, "X", "1", "1") for c in ("A", "B", "C")])
    assert sum(r["amount"] for r in thirds) == D("100.00")


def test_learning_keys() -> None:
    assert learning.key("uom", " nos ") == "NOS"
    assert learning.key("place_of_supply", "27-Maharashtra") == "27"
    assert learning.key("reverse_charge", "Applicable") == "Yes"
    assert learning.key("currency", "US$") == "USD"
    assert learning.key("uom", None) == ""
    assert "grand_total" not in learning.LEARNABLE["header"]  # amounts are never learned
    assert "qty" not in learning.LEARNABLE["line"]


class FakeSession:
    def __init__(self, lessons: list[Any]) -> None:
        self.lessons = lessons
        self.applied: list[Any] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        if "times_applied = times_applied + 1" in str(statement):
            self.applied.append(params)
            return []
        return iter(self.lessons)


def lesson(field: str, read: str, to: str, seen: int, scope: str = "line") -> Any:
    return SimpleNamespace(id=uuid.uuid4(), scope=scope, field_name=field, from_value=read,
                           to_value=to, times_seen=seen)  # fmt: skip


def reading(uom: str | None) -> ExtractedInvoice:
    fields = {"uom": Field(uom, 0.97, 1)} if uom else {}
    return ExtractedInvoice("invoice", {"invoice_no": Field("X1", 0.99)}, [ExtractedLine(fields)])


def test_three_corrections_are_applied_and_marked() -> None:
    session = FakeSession([lesson("uom", "PCS", "NOS", 3)])
    result, printed = learning.apply(session, uuid.uuid4(), reading("PCS"))  # type: ignore[arg-type]
    uom = result.lines[0].get("uom")
    assert uom.value == "NOS" and uom.source == "learned" and uom.confidence <= 0.85
    assert printed == {("line", 0, "uom"): "PCS"} and len(session.applied) == 1


def test_fewer_corrections_are_only_a_hint() -> None:
    session = FakeSession([lesson("uom", "PCS", "NOS", 2)])
    result, printed = learning.apply(session, uuid.uuid4(), reading("PCS"))  # type: ignore[arg-type]
    uom = result.lines[0].get("uom")
    assert uom.value == "PCS" and "last time changed to 'NOS'" in (uom.note or "")
    assert printed == {} and session.applied == []


def test_a_missing_field_can_be_learned() -> None:
    session = FakeSession([lesson("place_of_supply", "", "27", 4, scope="header")])
    result, printed = learning.apply(session, uuid.uuid4(), reading(None))  # type: ignore[arg-type]
    assert result.get("place_of_supply").value == "27"
    assert printed == {("header", "place_of_supply"): None}


def test_fresh_copy_of_a_sample_is_a_new_invoice() -> None:
    from app.samples.invoices import SAMPLES, fresh_copy, render, sample_in

    copy = fresh_copy(SAMPLES["F"], "1530121")
    pdf = render(copy).pdf
    assert pdf != render(SAMPLES["F"]).pdf  # a new file: not rejected as already uploaded
    found = sample_in(pdf)
    assert found is not None and found.invoice_no == "PF/26-27/1163-1530121"
    assert found.lines == SAMPLES["F"].lines
