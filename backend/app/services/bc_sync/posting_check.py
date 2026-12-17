"""Is Business Central ready for Smart Payables to create purchase invoices? (B6a)

Two halves:
- what BC says (connector 1.4, postingSetupChecks): local currency INR, number series, the
  India GST fields, every location with a GST registration, item charges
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
            hint = "publish connector 1.4.0.0 and give the app SP CONNECTOR POST"
            add("connector", "BC connector 1.4 answers", False, f"{exc} ({hint})")
        for c in bc_checks:
            add(str(c.get("code")), str(c.get("title")), bool(c.get("ok")), str(c.get("detail")))
        charges = next(
            (str(c.get("detail")) for c in bc_checks if c.get("code") == "item_charges"), ""
        )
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
