import { useEffect, useState } from "react";
import {
  Badge,
  Caption1,
  Card,
  MessageBar,
  MessageBarBody,
  Subtitle2,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatMoney, getJson } from "./api";

// MSME payment deadlines (A8): section 15 MSMED Act / section 43B(h) Income Tax Act.

interface Row {
  invoice_id: string;
  invoice_no: string;
  invoice_date: string;
  grand_total: string;
  amount_paid: string;
  outstanding: string;
  status: string;
  payment_status: string;
  last_paid_at: string | null;
  msme_pay_by_date: string;
  payment_hold: boolean;
  erp_posted_document_no: string | null;
  vendor_name: string;
  msme_category: string;
  days_left: number;
  bucket: "paid" | "overdue" | "due_soon" | "ok";
  allowed_days: number;
}
interface Vendor {
  id: string;
  erp_no: string;
  name: string;
  msme_category: string;
  msme_activity: string | null;
  udyam_no: string | null;
  msme_written_agreement: boolean;
  payment_terms_days: number | null;
  covered: boolean;
  allowed_days: number;
}
interface Overview {
  rows: Row[];
  vendors: Vendor[];
  summary: {
    unpaid_count: number;
    unpaid_amount: string;
    due_soon_count: number;
    due_soon_amount: string;
    overdue_count: number;
    overdue_amount: string;
    deduction_delayed_if_unpaid_by: string;
  };
}

const BUCKET: Record<Row["bucket"], { text: string; color: "danger" | "warning" | "success" | "informative" }> = {
  overdue: { text: "Overdue", color: "danger" },
  due_soon: { text: "Due soon", color: "warning" },
  ok: { text: "On time", color: "informative" },
  paid: { text: "Paid", color: "success" },
};

export default function MsmePanel() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getJson<Overview>("/api/v1/msme")
      .then(setData)
      .catch((e: ApiError) => setError(e.message));
  }, []);

  const s = data?.summary;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <Caption1>
        Micro and small enterprises on Udyam (not traders) must be paid within 45 days of accepting the goods with a written
        agreement, 15 days without. Paid late: the tax deduction waits until payment (section 43B(h)) and interest is owed. The
        deadline counts from the goods receipt; payments come from BC with each sync.
      </Caption1>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {s && (
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
          <Card style={{ minWidth: 180 }}>
            <Caption1>Unpaid MSME invoices</Caption1>
            <Subtitle2>
              {s.unpaid_count} · ₹ {formatMoney(s.unpaid_amount)}
            </Subtitle2>
          </Card>
          <Card style={{ minWidth: 180 }}>
            <Caption1>Due in 7 days</Caption1>
            <Subtitle2>
              {s.due_soon_count} · ₹ {formatMoney(s.due_soon_amount)}
            </Subtitle2>
          </Card>
          <Card style={{ minWidth: 180 }}>
            <Caption1>Overdue</Caption1>
            <Subtitle2 style={{ color: s.overdue_count ? "#c50f1f" : undefined }}>
              {s.overdue_count} · ₹ {formatMoney(s.overdue_amount)}
            </Subtitle2>
          </Card>
          <Card style={{ minWidth: 220 }}>
            <Caption1>Deduction moves to a later year if still unpaid on</Caption1>
            <Subtitle2>{formatDate(s.deduction_delayed_if_unpaid_by)}</Subtitle2>
          </Card>
        </div>
      )}
      {data && data.rows.length === 0 && <Caption1>No invoices from MSME vendors with a payment deadline.</Caption1>}
      {data && data.rows.length > 0 && (
        <Table size="small" aria-label="MSME deadlines">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>Vendor</TableHeaderCell>
              <TableHeaderCell>Invoice</TableHeaderCell>
              <TableHeaderCell>Total (₹)</TableHeaderCell>
              <TableHeaderCell>Still owed (₹)</TableHeaderCell>
              <TableHeaderCell>Pay by</TableHeaderCell>
              <TableHeaderCell>Days left</TableHeaderCell>
              <TableHeaderCell>State</TableHeaderCell>
              <TableHeaderCell>Invoice status</TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.rows.map((r) => (
              <TableRow key={r.invoice_id}>
                <TableCell>
                  {r.vendor_name}
                  <br />
                  <Caption1>
                    {r.msme_category}, {r.allowed_days} days
                  </Caption1>
                </TableCell>
                <TableCell>
                  {r.invoice_no}
                  <Caption1> {formatDate(r.invoice_date)}</Caption1>
                </TableCell>
                <TableCell style={{ textAlign: "right" }}>{formatMoney(r.grand_total)}</TableCell>
                <TableCell style={{ textAlign: "right" }}>{formatMoney(r.outstanding)}</TableCell>
                <TableCell>{formatDate(r.msme_pay_by_date)}</TableCell>
                <TableCell style={{ textAlign: "right" }}>{r.payment_status === "paid" ? "—" : r.days_left}</TableCell>
                <TableCell>
                  <Badge color={BUCKET[r.bucket].color}>{BUCKET[r.bucket].text}</Badge>
                  {r.payment_hold && <Badge color="danger"> on hold</Badge>}
                </TableCell>
                <TableCell>
                  {r.status.replace(/_/g, " ")}
                  {r.erp_posted_document_no && <Caption1> {r.erp_posted_document_no}</Caption1>}
                  {r.payment_status !== "unpaid" && <Caption1> · {r.payment_status.replace(/_/g, " ")}</Caption1>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {data && data.vendors.length > 0 && (
        <>
          <Subtitle2>MSME vendors (from BC)</Subtitle2>
          <Table size="small" aria-label="MSME vendors">
            <TableHeader>
              <TableRow>
                <TableHeaderCell>Vendor</TableHeaderCell>
                <TableHeaderCell>Category</TableHeaderCell>
                <TableHeaderCell>Activity</TableHeaderCell>
                <TableHeaderCell>Udyam no.</TableHeaderCell>
                <TableHeaderCell>Written agreement</TableHeaderCell>
                <TableHeaderCell>Terms</TableHeaderCell>
                <TableHeaderCell>Rule</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.vendors.map((v) => (
                <TableRow key={v.id}>
                  <TableCell>
                    {v.erp_no} {v.name}
                  </TableCell>
                  <TableCell>{v.msme_category}</TableCell>
                  <TableCell>{v.msme_activity ?? "—"}</TableCell>
                  <TableCell>{v.udyam_no ?? "—"}</TableCell>
                  <TableCell>{v.msme_written_agreement ? "Yes" : "No"}</TableCell>
                  <TableCell>{v.payment_terms_days ? `${v.payment_terms_days} days` : "—"}</TableCell>
                  <TableCell>
                    {v.covered ? (
                      <Badge color="warning">pay within {v.allowed_days} days</Badge>
                    ) : (
                      <Badge color="subtle">not covered{v.msme_activity === "trading" ? " (trader)" : ""}</Badge>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </>
      )}
    </div>
  );
}
