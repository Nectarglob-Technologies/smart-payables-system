import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  MessageBar,
  MessageBarBody,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatMoney, getJson, hasRole, Me, openFile, postJson } from "./api";

interface Row {
  id: string;
  debit_note_no: string;
  debit_note_date: string;
  reason_summary: string;
  total_amount: string;
  status: string;
  erp_credit_memo_no: string | null;
  sent_to_vendor_at: string | null;
  vendor_name: string;
  invoice_no: string | null;
  vendor_credit_note_no?: string | null;
  erp_document_no?: string | null;
}

const COLOR: Record<string, "warning" | "success" | "informative" | "subtle"> = {
  pending_approval: "warning",
  approved: "informative",
  in_erp: "informative",
  posted: "success",
  sent_to_vendor: "success",
  vendor_credit_note_received: "success",
  cancelled: "subtle",
};

export default function DebitNotesPanel({ me }: { me: Me | null }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const canMarkSent = hasRole(me, "ap_manager", "purchase");

  const load = useCallback(() => {
    getJson<Row[]>("/api/v1/debit-notes")
      .then(setRows)
      .catch((e: ApiError) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      <Table size="small" aria-label="Debit notes">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Number</TableHeaderCell>
            <TableHeaderCell>Date</TableHeaderCell>
            <TableHeaderCell>Vendor</TableHeaderCell>
            <TableHeaderCell>Invoice</TableHeaderCell>
            <TableHeaderCell>Total (₹)</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
            <TableHeaderCell>BC credit memo</TableHeaderCell>
            <TableHeaderCell />
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.id}>
              <TableCell>{r.debit_note_no}</TableCell>
              <TableCell>{formatDate(r.debit_note_date)}</TableCell>
              <TableCell>{r.vendor_name}</TableCell>
              <TableCell>{r.invoice_no}</TableCell>
              <TableCell style={{ textAlign: "right" }}>{formatMoney(r.total_amount)}</TableCell>
              <TableCell>
                <Badge color={COLOR[r.status] ?? "informative"}>
                  {r.status === "in_erp" ? "created in BC" : r.status.replace(/_/g, " ")}
                </Badge>
              </TableCell>
              <TableCell>
                {r.erp_credit_memo_no ??
                  (r.erp_document_no ? `${r.erp_document_no} (to be posted in BC)` : "—")}
                {r.vendor_credit_note_no && <Caption1> · vendor credit note {r.vendor_credit_note_no} (in GSTR-2B)</Caption1>}
              </TableCell>
              <TableCell>
                <div style={{ display: "flex", gap: 4 }}>
                  <Button size="small" onClick={() => openFile(`/api/v1/debit-notes/${r.id}/pdf`)}>
                    PDF
                  </Button>
                  {canMarkSent && r.status === "posted" && (
                    <Button
                      size="small"
                      onClick={() =>
                        postJson(`/api/v1/debit-notes/${r.id}/sent`)
                          .catch((e: ApiError) => setError(e.message))
                          .finally(load)
                      }
                    >
                      Mark sent to vendor
                    </Button>
                  )}
                </div>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length === 0 && <Caption1>No debit notes yet. They are created from "Debit note" decisions on price or quantity differences.</Caption1>}
    </div>
  );
}
