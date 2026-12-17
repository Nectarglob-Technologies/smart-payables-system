import { useCallback, useEffect, useState } from "react";
import {
  Checkbox,
  MessageBar,
  MessageBarBody,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatDateTime, getJson, hasRole, Me, putJson } from "./api";

interface Vendor {
  erp_no: string;
  name: string;
  pan: string | null;
  gstin: string | null;
  bank_account_last4: string | null;
  ifsc: string | null;
  is_blocked: boolean;
  synced_at: string;
  msme_category: string;
  msme_activity: string | null;
  udyam_no: string | null;
  payment_terms_days: number | null;
  no_po_needed?: boolean; // B3
}

export default function VendorsPanel({ me }: { me?: Me | null }) {
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [error, setError] = useState<string | null>(null);
  const canSet = hasRole(me ?? null, "vendor_master", "ap_manager");

  const load = useCallback(() => {
    getJson<Vendor[]>("/api/v1/vendors")
      .then(setVendors)
      .catch((e: ApiError) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const setNoPo = (v: Vendor, value: boolean) =>
    putJson(`/api/v1/vendors/${encodeURIComponent(v.erp_no)}/no-po`, { no_po_needed: value })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);

  if (error) {
    return (
      <MessageBar intent="error">
        <MessageBarBody>{error}</MessageBarBody>
      </MessageBar>
    );
  }
  if (vendors.length === 0) return <p>No vendors yet: run a sync on the BC sync tab.</p>;

  return (
    <Table size="small" aria-label="Vendors">
      <TableHeader>
        <TableRow>
          <TableHeaderCell>No.</TableHeaderCell>
          <TableHeaderCell>Name</TableHeaderCell>
          <TableHeaderCell>GSTIN</TableHeaderCell>
          <TableHeaderCell>PAN</TableHeaderCell>
          <TableHeaderCell>Verified bank account</TableHeaderCell>
          <TableHeaderCell>MSME</TableHeaderCell>
          <TableHeaderCell>Terms</TableHeaderCell>
          <TableHeaderCell>Blocked</TableHeaderCell>
          <TableHeaderCell>Bills without PO</TableHeaderCell>
          <TableHeaderCell>Synced</TableHeaderCell>
        </TableRow>
      </TableHeader>
      <TableBody>
        {vendors.map((v) => (
          <TableRow key={v.erp_no}>
            <TableCell>{v.erp_no}</TableCell>
            <TableCell>{v.name}</TableCell>
            <TableCell>{v.gstin ?? "—"}</TableCell>
            <TableCell>{v.pan ?? "—"}</TableCell>
            <TableCell>{v.bank_account_last4 ? `…${v.bank_account_last4} (${v.ifsc})` : "—"}</TableCell>
            <TableCell>
              {v.msme_category === "none" ? "—" : `${v.msme_category}${v.msme_activity ? `, ${v.msme_activity}` : ""}`}
              {v.udyam_no && <div style={{ fontSize: 11, color: "#666" }}>{v.udyam_no}</div>}
            </TableCell>
            <TableCell>{v.payment_terms_days ? `${v.payment_terms_days} days` : "—"}</TableCell>
            <TableCell>{v.is_blocked ? "Yes" : "No"}</TableCell>
            <TableCell>
              <Checkbox
                checked={!!v.no_po_needed}
                disabled={!canSet}
                title="Electricity, rent ...: the 'no PO' check passes for this vendor"
                onChange={(_, d) => setNoPo(v, !!d.checked)}
              />
            </TableCell>
            <TableCell>{formatDateTime(v.synced_at)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
