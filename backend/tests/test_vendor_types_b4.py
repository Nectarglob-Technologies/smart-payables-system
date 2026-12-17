"""B4a: vendor types, reverse charge, imports, handwritten bills (no database)."""

import json
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.ai.fake import FakeInvoiceExtractor
from app.ai.interpret import handwritten_share
from app.rules import engine
from app.samples.invoices import SAMPLES, printed_header, render
from app.services.bc_sync.mapping import gst_vendor_type
from app.services.invoices import normalize as n
from app.services.validation import checks as c
from tests.test_rules import EVALUATORS

D = Decimal
GTA = c.RcmService("Goods transport by road (GTA)", D(5), True)
LEGAL = c.RcmService("Legal services (advocate)", D(18))


def vendor(kind: str) -> c.VendorFacts:
    return c.VendorFacts(uuid.uuid4(), "SP-V9", "Some vendor", None, frozenset(), gst_type=kind)


def line(no: int, hsn: str, taxable: str, **taxes: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(), line_no=no, hsn_sac_code=hsn, taxable_amount=D(taxable),
        gst_rate=D(taxes.pop("rate", "0")), cgst_amount=D(taxes.get("cgst", "0")),
        sgst_amount=D(taxes.get("sgst", "0")), igst_amount=D(taxes.get("igst", "0")),
    )  # fmt: skip


def invoice(**changes: Any) -> SimpleNamespace:
    base = dict(vendor_gstin=None, buyer_gstin="27AABCS1234K1ZG", buyer_gst_registration_id=1,
                place_of_supply_state=None, invoice_date=date(2026, 11, 20), cgst_amount=D(0),
                sgst_amount=D(0), igst_amount=D(0), cess_amount=D(0), round_off=D(0),
                taxable_amount=D("8000"), grand_total=D("8000"), currency="INR",
                exchange_rate=D(1), irn=None, irn_status=None)  # fmt: skip
    return SimpleNamespace(**(base | changes))


def run(kind: str, inv: Any, lines: list[Any], **facts: Any) -> dict[str, c.Result]:
    f = c.GstFacts(inv, lines, vendor(kind), None, **facts)
    return {r.check_code: r for r in c.gst_checks(f) if r.check_code != "line_rate"}


# ------------------------------------------------------------------ import


def test_import_of_goods_needs_the_bill_of_entry() -> None:
    inv = invoice(currency="USD", exchange_rate=D("84.25"), taxable_amount=D(2100),
                  grand_total=D(2100), buyer_gst_registration_id=None)  # fmt: skip
    results = run("import", inv, [line(1, "820770", "2100")])
    assert results["gst_import"].outcome == "pass"
    assert results["bill_of_entry"].outcome == "fail"
    assert results["bill_of_entry"].exception_type == "gst"
    assert "gstin_present" not in results and "buyer_gstin" not in results
    boe = SimpleNamespace(boe_no="4471901", boe_date=date(2026, 11, 19), igst_paid=D("33000"),
                          basic_customs_duty=D("17700"), social_welfare_surcharge=D("1770"))  # fmt: skip
    assert (
        run("import", inv, [line(1, "820770", "2100")], boe=boe)["bill_of_entry"].outcome == "pass"
    )


def test_import_charging_gst_fails_and_missing_rate_warns() -> None:
    inv = invoice(currency="USD", igst_amount=D(378), grand_total=D(2478), taxable_amount=D(2100))
    results = run("import", inv, [line(1, "820770", "2100", igst="378")])
    assert results["gst_import"].outcome == "fail"
    assert results["exchange_rate"].outcome == "warn"


def test_imported_service_is_reverse_charge() -> None:
    inv = invoice(currency="USD", exchange_rate=D(84), taxable_amount=D(1000), grand_total=D(1000))
    f = c.GstFacts(inv, [line(1, "998313", "1000")], vendor("import"), None)
    assert c.rcm_tax(f) == D("180.00")  # IGST 18% when the rate table doesn't know the SAC
    assert "bill_of_entry" not in {r.check_code for r in c.gst_checks(f)}  # services: no BoE


# ------------------------------------------------------------------ reverse charge


def test_transporter_without_gst_is_reverse_charge() -> None:
    inv = invoice(vendor_gstin="27AAKFS7788N1Z0")
    f = c.GstFacts(inv, [line(1, "996511", "8000")], vendor("registered"), None,
                   rcm={"996511": GTA})  # fmt: skip
    found = {r.check_code: r for r in c.gst_checks(f)}
    assert (
        found["reverse_charge"].outcome == "pass" and "Rs 400.00" in found["reverse_charge"].message
    )
    assert found["tax_type"].outcome == "pass"
    assert c.rcm_tax(f) == D("400.00")


def test_transporter_may_charge_gst_but_a_lawyer_may_not() -> None:
    gta = invoice(vendor_gstin="27AAKFS7788N1Z0", cgst_amount=D(480), sgst_amount=D(480))
    f = c.GstFacts(gta, [line(1, "996511", "8000", cgst="480", sgst="480", rate="12")],
                   vendor("registered"), None, rcm={"996511": GTA})  # fmt: skip
    assert next(r for r in c.gst_checks(f) if r.check_code == "reverse_charge").outcome == "pass"
    assert c.rcm_tax(f) == 0
    lawyer = c.GstFacts(gta, [line(1, "998212", "8000", cgst="720", sgst="720", rate="18")],
                        vendor("registered"), None, rcm={"998212": LEGAL})  # fmt: skip
    rc = next(r for r in c.gst_checks(lawyer) if r.check_code == "reverse_charge")
    assert rc.outcome == "fail" and rc.exception_type == "gst"


# ------------------------------------------------------------------ no-GST vendors


@pytest.mark.parametrize("kind", ["composite", "exempted", "unregistered"])
def test_no_gst_vendors(kind: str) -> None:
    clean = run(kind, invoice(vendor_gstin="27AAKFS7788N1Z0" if kind != "unregistered" else None),
                [line(1, "481910", "8000")])  # fmt: skip
    assert clean["gst_vendor_type"].outcome == "pass"
    charged = run(kind, invoice(igst_amount=D(400), grand_total=D(8400)),
                  [line(1, "481910", "8000", igst="400")])  # fmt: skip
    assert charged["gst_vendor_type"].outcome == "fail"
    assert charged["gst_vendor_type"].exception_type == "gst"


def test_unregistered_with_a_gstin_on_the_invoice_warns() -> None:
    results = run(
        "unregistered", invoice(vendor_gstin="27AAKFS7788N1Z0"), [line(1, "481910", "8000")]
    )
    assert results["gst_vendor_type"].outcome == "warn"


def test_sez_needs_igst() -> None:
    inv = invoice(vendor_gstin="27AAKFS7788N1Z0", cgst_amount=D(720), sgst_amount=D(720))
    assert run("sez", inv, [line(1, "481910", "8000")])["tax_type"].outcome == "fail"


# ------------------------------------------------------------------ BC, rules, reading


@pytest.mark.parametrize(
    ("bc", "gstin", "expected"),
    [("Import", None, "import"), ("Composite", "27AAKFS7788N1Z0", "composite"),
     ("", "27AAKFS7788N1Z0", "registered"), ("", None, "unregistered"), ("SEZ", "x", "sez")],
)  # fmt: skip
def test_vendor_type_from_bc(bc: str, gstin: str | None, expected: str) -> None:
    assert gst_vendor_type(bc, gstin) == expected


TEMPLATE = json.loads(
    (Path(__file__).resolve().parents[1] / "rule_templates" / "reverse_charge_services.json")
    .read_text(encoding="utf-8")
)  # fmt: skip


@pytest.mark.parametrize("use_zen", EVALUATORS)
def test_reverse_charge_rule_table(use_zen: bool) -> None:
    gta = engine.evaluate(TEMPLATE, {"sac": "996511"}, use_zen=use_zen)
    assert gta["reverseCharge"] is True and gta["gstRate"] == 5
    it = engine.evaluate(TEMPLATE, {"sac": "998313"}, use_zen=use_zen)
    assert it["reverseCharge"] is False


def test_currency_and_yes() -> None:
    assert [n.currency(v) for v in ("USD", "US$", "$", "Rs.", "eur", "Total")] == [
        "USD", "USD", "USD", "INR", "EUR", None,
    ]  # fmt: skip
    assert n.yes("Yes") and n.yes("Applicable") and not n.yes("No") and not n.yes(None)
    assert n.parse_money("USD 2,100.00") == D("2100.00")


def test_handwritten_share() -> None:
    result = {
        "content": "x" * 100,
        "styles": [{"isHandwritten": True, "spans": [{"offset": 0, "length": 60}]}],
    }
    assert handwritten_share(result) == 0.6
    assert handwritten_share({"content": "abc"}) == 0.0


def test_new_samples_are_read_as_printed() -> None:
    reader = FakeInvoiceExtractor()
    imp = reader.extract(render(SAMPLES["IMP"]).pdf, filename="imp.pdf")
    assert imp.get("currency").value == "USD" and imp.get("vendor_gstin").value is None
    rcm = reader.extract(render(SAMPLES["RCM"]).pdf, filename="rcm.pdf")
    assert rcm.get("reverse_charge").value == "Yes"
    hw = reader.extract(render(SAMPLES["HW"]).pdf, filename="hw.pdf")
    assert hw.handwritten and hw.get("invoice_no").confidence < 0.9
    assert "igst_amount" not in printed_header(SAMPLES["RCM"])
