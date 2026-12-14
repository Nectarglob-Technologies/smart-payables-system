"""The 3-way match as a pure function (no database)."""

import uuid
from datetime import date
from decimal import Decimal

from app.services.matching import engine as e

D = Decimal
TOL = e.Tolerance(D(2), D(5000))
ROD, PLATE, BOLT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def receipt(no: str, day: int, qty: str) -> e.Receipt:
    return e.Receipt(uuid.uuid4(), no, date(2026, 11, day), D(qty))


def po_line(po: str, line: int, item: uuid.UUID | None, desc: str, cost: str, ordered: str, received: str,
            *receipts: e.Receipt, line_type: str = "item", hsn: str | None = None) -> e.PoLine:  # fmt: skip
    return e.PoLine(uuid.uuid4(), po, date(2026, 11, int(po[-1])), line, line_type, item, desc, hsn, D(cost), D(0),
                    D(ordered), D(received), receipts)  # fmt: skip


def inv_line(no: int, item: uuid.UUID | None, desc: str, qty: str, price: str, manual: uuid.UUID | None = None,
             hsn: str | None = None) -> e.InvoiceLine:  # fmt: skip
    return e.InvoiceLine(
        uuid.uuid4(), no, desc, item, hsn, D(qty), D(price), D(qty) * D(price), D(18), manual
    )


def test_exact_three_way_match_uses_oldest_receipts_first() -> None:
    rod = po_line(
        "PO-1001",
        10000,
        ROD,
        "MS rod",
        "60",
        "1000",
        "1000",
        receipt("GRN-502", 10, "400"),
        receipt("GRN-501", 8, "600"),
    )
    plate = po_line(
        "PO-1001", 20000, PLATE, "Plate", "1200", "50", "40", receipt("GRN-501", 8, "40")
    )
    result = e.match([inv_line(1, ROD, "MS rod", "1000", "60"), inv_line(2, PLATE, "Plate", "40", "1200")],
                     [rod, plate], {"PO-1001"}, TOL)  # fmt: skip
    assert result.status == "matched" and not result.variances
    assert [(a.qty, a.receipt_id == rod.receipts[1].id) for a in result.allocations[:2]] == [
        (D(600), True),
        (D(400), False),
    ]


def test_two_lines_of_the_same_item_go_to_two_pos() -> None:
    p2 = po_line("PO-1002", 10000, BOLT, "Bolt", "12", "500", "500", receipt("GRN-611", 9, "500"))
    p3 = po_line("PO-1003", 10000, BOLT, "Bolt", "12", "300", "300", receipt("GRN-612", 11, "300"))
    result = e.match([inv_line(1, BOLT, "Bolt", "500", "12"), inv_line(2, BOLT, "Bolt", "300", "12")], [p2, p3],
                     {"PO-1002", "PO-1003"}, TOL)  # fmt: skip
    assert result.status == "matched"
    assert [a.po_line_id for a in result.allocations] == [p2.id, p3.id]


def test_nothing_received_is_a_missing_receipt() -> None:
    service = po_line("PO-1004", 10000, None, "IT support services", "1500", "40", "0")
    result = e.match(
        [inv_line(1, None, "IT support services - November", "40", "1500")],
        [service],
        {"PO-1004"},
        TOL,
    )
    assert result.status == "unmatched"
    assert result.variances[0].variance_type == "missing_receipt" and result.variances[
        0
    ].amount == D(60000)


def test_already_invoiced_is_a_quantity_variance() -> None:
    nut = po_line("PO-1007", 10000, BOLT, "Nut", "5", "500", "500", receipt("GRN-803", 14, "0"))
    v = e.match([inv_line(1, BOLT, "Nut", "500", "5")], [nut], {"PO-1007"}, TOL).variances[0]
    assert v.variance_type == "quantity" and v.amount == D(2500) and "already invoiced" in v.message


def test_partly_received() -> None:
    p = po_line("PO-1001", 20000, PLATE, "Plate", "1200", "50", "40", receipt("GRN-501", 8, "40"))
    result = e.match([inv_line(1, PLATE, "Plate", "50", "1200")], [p], {"PO-1001"}, TOL)
    v = result.variances[0]
    assert (v.variance_type, v.expected, v.actual, v.amount) == ("quantity", D(40), D(50), D(12000))
    assert result.allocations[0].qty == D(40)


def test_price_over_and_within_tolerance() -> None:
    p = po_line(
        "PO-1006", 10000, BOLT, "Bolt", "12", "1000", "1000", receipt("GRN-802", 13, "1000")
    )
    over = e.match([inv_line(1, BOLT, "Bolt", "1000", "12.50")], [p], {"PO-1006"}, TOL).variances[0]
    assert (over.amount, over.pct, over.within_tolerance) == (D("500.00"), D("4.17"), False)
    within = e.match([inv_line(1, BOLT, "Bolt", "1000", "12.20")], [p], {"PO-1006"}, TOL)
    assert within.status == "within_tolerance" and within.variances[0].within_tolerance
    cheaper = e.match([inv_line(1, BOLT, "Bolt", "1000", "11.90")], [p], {"PO-1006"}, TOL)
    assert cheaper.status == "matched"


def test_both_limits_must_hold() -> None:
    big = po_line(
        "PO-1001", 10000, ROD, "Rod", "100", "10000", "10000", receipt("GRN-1", 1, "10000")
    )
    v = e.match([inv_line(1, ROD, "Rod", "10000", "101")], [big], {"PO-1001"}, TOL).variances[0]
    assert (
        v.pct == D("1.00") and v.amount == D(10000) and not v.within_tolerance
    )  # 1% but over Rs 5,000


def test_freight_line_matches_the_po_charge_line_by_description() -> None:
    rod = po_line(
        "PO-1005", 10000, ROD, "MS rod", "60", "200", "200", receipt("GRN-801", 12, "200")
    )
    freight = po_line(
        "PO-1005",
        20000,
        None,
        "Freight charges",
        "2500",
        "1",
        "1",
        receipt("GRN-801", 12, "1"),
        line_type="gl_account",
    )
    result = e.match([inv_line(1, ROD, "MS rod", "200", "60"), inv_line(2, None, "Freight charges", "1", "2500")],
                     [rod, freight], {"PO-1005"}, TOL)  # fmt: skip
    assert result.status == "matched" and result.allocations[1].po_line_id == freight.id


def test_line_not_on_the_po() -> None:
    rod = po_line(
        "PO-1005", 10000, ROD, "MS rod", "60", "200", "200", receipt("GRN-801", 12, "200")
    )
    result = e.match(
        [inv_line(1, None, "Packing and forwarding", "1", "750")], [rod], {"PO-1005"}, TOL
    )
    assert result.status == "unmatched" and result.variances[0].variance_type == "missing_po_line"


def test_a_persons_choice_wins() -> None:
    p2 = po_line("PO-1002", 10000, BOLT, "Bolt", "12", "500", "500", receipt("GRN-611", 9, "500"))
    p3 = po_line("PO-1003", 10000, BOLT, "Bolt", "12", "300", "300", receipt("GRN-612", 11, "300"))
    result = e.match([inv_line(1, BOLT, "Bolt", "300", "12", manual=p3.id)], [p2, p3], set(), TOL)
    assert result.allocations[0].po_line_id == p3.id and result.allocations[0].method == "manual"


def test_without_a_po_number_the_vendors_open_pos_are_used() -> None:
    p6 = po_line(
        "PO-1006", 10000, BOLT, "Bolt", "12", "1000", "1000", receipt("GRN-802", 13, "1000")
    )
    result = e.match([inv_line(1, BOLT, "Bolt", "100", "12")], [p6], set(), TOL)
    assert result.status == "matched"
