"""BC data-quality report (B0): what in the synced BC data will stop invoices from being
matched or checked. Run after a full sync of a real BC (scripts\\bc_quality.ps1, or the
BC sync tab). Read only: fixes are made in BC, then the next sync brings them in.
"""

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

Severity = Literal["error", "warning", "info"]
MAX_EXAMPLES = 10


@dataclass(frozen=True)
class Check:
    code: str
    severity: Severity
    title: str
    why: str  # what goes wrong for invoices if it isn't fixed
    sql: str  # returns one row per problem, first column = the example shown


CHECKS: tuple[Check, ...] = (
    Check(
        "local_currency_not_inr",
        "warning",
        "BC's local currency isn't INR",
        "Order amounts without a currency are in BC's local currency; the app expects rupees.",
        """SELECT 'LCY Code in BC is ' || ec.local_currency FROM pay.erp_connection ec
           WHERE ec.company_id = :company_id AND ec.local_currency IS NOT NULL
             AND ec.local_currency <> 'INR'""",
    ),
    Check(
        "local_currency_unknown",
        "info",
        "BC's local currency couldn't be read",
        "Order amounts without a currency are taken as INR. Connector 1.1.1 lets the app read "
        "it (Company Information, General Ledger Setup).",
        """SELECT 'not read yet: publish connector 1.1.1, then sync' FROM pay.erp_connection ec
           WHERE ec.company_id = :company_id AND ec.local_currency IS NULL
             AND ec.last_success_at IS NOT NULL""",
    ),
    Check(
        "no_company_gstin",
        "error",
        "No GSTIN of our own company",
        "Invoices can't be checked against the GSTIN they're billed to.",
        """SELECT 'company has no GST registration' FROM pay.company c
           WHERE c.id = :company_id AND NOT EXISTS (
               SELECT 1 FROM pay.company_gst_registration g WHERE g.company_id = c.id)""",
    ),
    Check(
        "vendor_no_gstin_no_pan",
        "error",
        "Vendors with neither GSTIN nor PAN",
        "The vendor can't be recognised on an invoice, and duplicates can't be checked.",
        """SELECT v.erp_no || ' ' || v.name FROM pay.vendor v
           WHERE v.company_id = :company_id AND NOT v.is_blocked AND v.pan IS NULL
             AND v.gst_vendor_type <> 'import'
             AND NOT EXISTS (SELECT 1 FROM pay.vendor_gstin g WHERE g.vendor_id = v.id)
           ORDER BY v.erp_no""",
    ),
    Check(
        "vendor_gst_type",
        "info",
        "Vendors that aren't regular GST-registered (B4)",
        "Import, unregistered, composition, exempted and SEZ vendors get their own GST checks; "
        "from BC's GST Vendor Type.",
        """SELECT v.erp_no || ' ' || v.name || ': ' || v.gst_vendor_type FROM pay.vendor v
           WHERE v.company_id = :company_id AND v.gst_vendor_type <> 'registered'
           ORDER BY v.erp_no""",
    ),
    Check(
        "gstin_pan_mismatch",
        "error",
        "GSTIN doesn't contain the vendor's PAN",
        "Characters 3-12 of a GSTIN are the PAN: one of the two is wrong in BC.",
        """SELECT v.erp_no || ' ' || g.gstin || ' vs PAN ' || v.pan FROM pay.vendor v
           JOIN pay.vendor_gstin g ON g.vendor_id = v.id
           WHERE v.company_id = :company_id AND v.pan IS NOT NULL
             AND substr(g.gstin, 3, 10) <> CAST(v.pan AS text)
           ORDER BY v.erp_no""",
    ),
    Check(
        "pan_several_vendors",
        "warning",
        "Same PAN on several vendor codes",
        "The same invoice could be booked twice under two codes (client rule: flag these).",
        """SELECT CAST(v.pan AS text) || ': ' || string_agg(v.erp_no, ', ' ORDER BY v.erp_no)
           FROM pay.vendor v
           WHERE v.company_id = :company_id AND v.pan IS NOT NULL AND NOT v.is_blocked
           GROUP BY v.pan HAVING count(*) > 1 ORDER BY 1""",
    ),
    Check(
        "vendor_no_bank",
        "warning",
        "Vendors without a bank account",
        "The invoice's bank account can't be compared with the vendor master (fraud check).",
        """SELECT v.erp_no || ' ' || v.name FROM pay.vendor v
           WHERE v.company_id = :company_id AND NOT v.is_blocked
             AND NOT EXISTS (SELECT 1 FROM pay.vendor_bank_account b
                             WHERE b.vendor_id = v.id AND b.is_active)
           ORDER BY v.erp_no""",
    ),
    Check(
        "msme_no_udyam",
        "warning",
        "MSME vendors without a Udyam number",
        "Without Udyam registration the 45/15-day MSME payment rule isn't applied.",
        """SELECT v.erp_no || ' ' || v.name || ' (' || v.msme_category || ')' FROM pay.vendor v
           WHERE v.company_id = :company_id AND v.msme_category IN ('micro', 'small')
             AND coalesce(v.udyam_no, '') = '' ORDER BY v.erp_no""",
    ),
    Check(
        "item_no_hsn",
        "warning",
        "Items without an HSN/SAC code",
        "The GST rate on invoice lines for these items can't be checked.",
        """SELECT i.erp_no || ' ' || i.description FROM pay.item i
           WHERE i.company_id = :company_id AND NOT i.is_blocked AND i.hsn_sac_code IS NULL
           ORDER BY i.erp_no""",
    ),
    Check(
        "open_po_line_no_hsn",
        "warning",
        "Open order lines without an HSN/SAC code",
        "Matching falls back to the description only; GST rate checks are weaker.",
        """SELECT po.po_no || ' line ' || l.erp_line_no || ' ' || l.description
           FROM pay.purchase_order_line l JOIN pay.purchase_order po ON po.id = l.purchase_order_id
           WHERE po.company_id = :company_id AND po.status NOT IN ('closed', 'cancelled')
             AND l.qty_invoiced < l.qty_ordered AND l.hsn_sac_code IS NULL
           ORDER BY po.po_no, l.erp_line_no""",
    ),
    Check(
        "receipt_line_unlinked",
        "warning",
        "Receipt lines not linked to an order line",
        "These receipts can't be used in the 3-way match.",
        """SELECT gr.receipt_no || ' line ' || rl.erp_line_no || ' ' || rl.description
           FROM pay.goods_receipt_line rl JOIN pay.goods_receipt gr ON gr.id = rl.goods_receipt_id
           WHERE gr.company_id = :company_id AND rl.purchase_order_line_id IS NULL
             AND rl.qty_invoiced < rl.qty_received
           ORDER BY gr.receipt_no, rl.erp_line_no""",
    ),
    Check(
        "open_po_line_no_dimension",
        "info",
        "Open order lines without a Division (global dimension 1)",
        "Division can't be taken from the order for the invoice line (client requirement 4).",
        """SELECT po.po_no || ' line ' || l.erp_line_no
           FROM pay.purchase_order_line l JOIN pay.purchase_order po ON po.id = l.purchase_order_id
           WHERE po.company_id = :company_id AND po.status NOT IN ('closed', 'cancelled')
             AND l.qty_invoiced < l.qty_ordered AND l.dimension_1_code IS NULL
           ORDER BY po.po_no, l.erp_line_no""",
    ),
    Check(
        "receipt_without_order",
        "info",
        "Receipts without a purchase order",
        "Invoices for these go the non-PO way.",
        """SELECT gr.receipt_no FROM pay.goods_receipt gr
           WHERE gr.company_id = :company_id AND gr.purchase_order_id IS NULL
           ORDER BY gr.receipt_no""",
    ),
)

TOTALS = """
SELECT
  (SELECT count(*) FROM pay.vendor WHERE company_id = :company_id) AS vendors,
  (SELECT count(*) FROM pay.item WHERE company_id = :company_id) AS items,
  (SELECT count(*) FROM pay.purchase_order WHERE company_id = :company_id
     AND status NOT IN ('closed', 'cancelled')) AS open_orders,
  (SELECT count(*) FROM pay.goods_receipt WHERE company_id = :company_id) AS receipts,
  (SELECT count(*) FROM pay.company_gst_registration WHERE company_id = :company_id)
     AS company_gstins
"""


def report(session: Session, company_id: Any) -> dict[str, Any]:
    params = {"company_id": company_id}
    totals = session.execute(text(TOTALS), params).one()
    results = []
    for check in CHECKS:
        rows = session.execute(text(check.sql), params).all()
        results.append(
            {
                "code": check.code,
                "severity": check.severity,
                "title": check.title,
                "why": check.why,
                "count": len(rows),
                "examples": [str(r[0]) for r in rows[:MAX_EXAMPLES]],
            }
        )
    return {
        "totals": dict(totals._mapping) if hasattr(totals, "_mapping") else dict(vars(totals)),
        "checks": results,
        "errors": sum(r["count"] for r in results if r["severity"] == "error"),
        "warnings": sum(r["count"] for r in results if r["severity"] == "warning"),
    }
