"""Is Business Central ready for Smart Payables to create purchase invoices? (B6a)

Two halves:
- what BC says (connector 1.4, postingSetupChecks): local currency INR, number series, the
  India GST fields, every location with a GST registration, item charges; 1.5 (B6b): TAN,
  TDS sections, exchange rates
- what our synced copy and settings say: ERP_POST_MODE, BC_ITEM_CHARGE_NO (and is it in
  BC?), BC_CHARGE_GL_ACCOUNT, items and order lines without HSN/SAC or GST group, locations
  without a GST state

Read only: nothing is changed in BC or here.
"""

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings

ITEMS_WITHOUT_GST = """
SELECT erp_no || ' ' || description FROM pay.item
WHERE company_id = :company_id AND NOT is_blocked
  AND (coalesce(hsn_sac_code, '') = '' OR coalesce(gst_group_code, '') = '')
ORDER BY erp_no
"""
GL_LINES_WITHOUT_GST = """
SELECT po.po_no || ' line ' || l.erp_line_no || ' ' || coalesce(l.description, '')
FROM pay.purchase_order_line l JOIN pay.purchase_order po ON po.id = l.purchase_order_id
WHERE po.company_id = :company_id AND po.status NOT IN ('closed', 'cancelled')
  AND l.line_type = 'gl_account'
  AND (coalesce(l.hsn_sac_code, '') = '' OR coalesce(l.gst_group_code, '') = '')
ORDER BY 1
"""
FOREIGN_CURRENCIES = """
SELECT upper(currency) FROM pay.invoice
WHERE company_id = :company_id AND currency <> 'INR'
  AND status NOT IN ('posted', 'rejected', 'duplicate', 'cancelled')
UNION
SELECT upper(currency) FROM pay.purchase_order
WHERE company_id = :company_id AND currency <> 'INR' AND status NOT IN ('closed', 'cancelled')
ORDER BY 1
"""
IMPORT_VENDORS = """
SELECT count(*) FROM pay.vendor
WHERE company_id = :company_id AND NOT is_blocked AND gst_vendor_type = 'import'
"""
VENDOR_EXISTS = "SELECT 1 FROM pay.vendor WHERE company_id = :company_id AND erp_no = :no"
# connector checks that only matter for some invoices
CONNECTOR_LEVELS = {"tan": "warning", "tds_sections": "warning", "exchange_rates": "warning"}
LOCATIONS_WITHOUT_STATE = """
SELECT code FROM pay.location WHERE company_id = :company_id AND gst_state_code IS NULL
ORDER BY code
"""


def check(session: Session, settings: Settings, company_id: uuid.UUID) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(code: str, title: str, ok: bool, detail: str, level: str = "error") -> None:
        out.append({"code": code, "title": title, "ok": ok, "detail": detail,
                    "level": "ok" if ok else level})  # fmt: skip

    if settings.bc_mode != "sandbox":
        add("bc_mode", "Connected to a real BC (BC_MODE=sandbox)", False,
            "BC_MODE=fake: invoices are posted to the built-in fake BC", "info")  # fmt: skip
    else:
        from app.integrations.bc.http import HttpBcClient

        try:
            bc_checks = HttpBcClient(settings).posting_setup_checks()
        except Exception as exc:  # BC not reachable, or the connector is older than 1.4
            bc_checks = []
            hint = "publish connector 1.5.0.0 and give the app SP CONNECTOR POST"
            add("connector", "BC connector 1.5 answers", False, f"{exc} ({hint})")
        for c in bc_checks:
            add(str(c.get("code")), str(c.get("title")), bool(c.get("ok")), str(c.get("detail")),
                CONNECTOR_LEVELS.get(str(c.get("code")), "error"))  # fmt: skip
        detail = {str(c.get("code")): str(c.get("detail") or "") for c in bc_checks}
        charges = detail.get("item_charges", "")
        if bc_checks:
            _b6b_bc_checks(session, settings, company_id, detail, add)
        if settings.bc_item_charge_no:
            known = settings.bc_item_charge_no.upper() in charges.upper().split()
            add("item_charge_setting",
                f"BC_ITEM_CHARGE_NO={settings.bc_item_charge_no} is in BC",
                known or not charges, charges or "item charges not read from BC")  # fmt: skip
        else:
            why = "Needed for freight spread over receipts (B2), e.g. P-FREIGHT"
            add("item_charge_setting", "BC_ITEM_CHARGE_NO is set", False, why, "warning")

    add("post_mode", f"ERP_POST_MODE={settings.erp_post_mode}", True,
        "create: an accountant posts the invoice in BC" if settings.erp_post_mode == "create"
        else "post: invoices are posted in BC at once")  # fmt: skip
    add("charge_gl_account", "BC_CHARGE_GL_ACCOUNT is set", bool(settings.bc_charge_gl_account),
        "G/L account for charges and lines that aren't on a PO line", "warning")  # fmt: skip
    add("difference_gl_account", "BC_DIFFERENCE_GL_ACCOUNT is set",
        bool(settings.bc_difference_gl_account),
        "Quantity billed but not received (recovered by a debit note) is booked here and "
        "cleared by the credit memo; empty = BC_CHARGE_GL_ACCOUNT", "info")  # fmt: skip
    imports = int(session.execute(text(IMPORT_VENDORS), {"company_id": company_id}).scalar() or 0)
    if imports:
        customs = settings.bc_customs_vendor_no and settings.bc_customs_charge_no
        known = bool(customs) and session.execute(
            text(VENDOR_EXISTS), {"company_id": company_id, "no": settings.bc_customs_vendor_no}
        ).first() is not None  # fmt: skip
        add("customs_settings", "Customs duty: BC_CUSTOMS_VENDOR_NO and BC_CUSTOMS_CHARGE_NO",
            known, f"{imports} import vendor(s); the customs vendor must exist in BC (synced)"
            if customs else f"{imports} import vendor(s): set both to post customs duty",
            "warning")  # fmt: skip
    for code, title, sql, level in (
        ("items_gst", "Items with HSN/SAC and GST group", ITEMS_WITHOUT_GST, "error"),
        ("gl_lines_gst", "Open G/L order lines with HSN/SAC and GST group", GL_LINES_WITHOUT_GST,
         "error"),
        ("locations_state", "Locations with a GST state", LOCATIONS_WITHOUT_STATE, "warning"),
    ):  # fmt: skip
        missing = [str(r[0]) for r in session.execute(text(sql), {"company_id": company_id})]
        add(code, title, not missing,
            "Missing: " + ", ".join(missing[:10]) + (" …" if len(missing) > 10 else "")
            if missing else "all set", level)  # fmt: skip
    return out


def _b6b_bc_checks(
    session: Session, settings: Settings, company_id: uuid.UUID, detail: dict[str, str], add: Any
) -> None:
    """B6b: the rule table's TDS sections exist in BC; BC has rates for the currencies of
    open invoices and orders; the customs item charge exists."""
    from app.services import tds

    if "tds_sections" in detail:
        in_bc = set(detail["tds_sections"].upper().replace("TDS SECTIONS IN BC:", "").split())
        ours = [s["section"] for s in tds.sections(session, company_id)]
        missing = [code for code in ours if code.upper() not in in_bc]
        add("tds_sections_match", "TDS sections of the rule table tds_sections are in BC",
            not missing, "Not in BC's TDS Sections: " + ", ".join(missing) + " (add them in "
            "BC, or change the codes in the rule table)" if missing else "all in BC",
            "warning")  # fmt: skip
    if "exchange_rates" in detail:
        rates = detail["exchange_rates"].upper()
        needed = [str(r[0]) for r in session.execute(text(FOREIGN_CURRENCIES),
                                                     {"company_id": company_id})]  # fmt: skip
        missing = [code for code in needed if f"{code} " not in rates + " "]
        add("currencies", "Exchange rates for foreign-currency invoices and orders", not missing,
            "No exchange rate in BC for: " + ", ".join(missing) if missing
            else "currencies in use: " + (", ".join(needed) or "none"))  # fmt: skip
    if settings.bc_customs_charge_no and "item_charges" in detail:
        known = settings.bc_customs_charge_no.upper() in detail["item_charges"].upper().split()
        add("customs_charge", f"BC_CUSTOMS_CHARGE_NO={settings.bc_customs_charge_no} is in BC",
            known, detail["item_charges"])  # fmt: skip
