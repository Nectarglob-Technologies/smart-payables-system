// B4b: one vendor: default Division / Location for lines without a PO, what we learned from
// people's corrections on its invoices, and how often its invoices needed corrections.
import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Field,
  Input,
  MessageBar,
  MessageBarBody,
  Subtitle1,
  Subtitle2,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, deleteJson, formatDateTime, getJson, hasRole, Me, putJson } from "./api";

interface Lesson {
  id: string;
  scope: string;
  field_name: string;
  from_value: string;
  to_value: string;
  times_seen: number;
  times_applied: number;
  status: string;
  last_seen_at: string;
}
interface Learning {
  threshold: number;
  lessons: Lesson[];
  stats: { invoices: number; clean: number; clean_pct: number | null; corrections: number };
}
export interface VendorRow {
  erp_no: string;
  name: string;
  gst_vendor_type?: string;
  default_location_code?: string | null;
  default_dimension_1_code?: string | null;
  default_dimension_2_code?: string | null;
}

const FIELD: Record<string, string> = {
  vendor_gstin: "Vendor GSTIN",
  buyer_gstin: "Our GSTIN",
  place_of_supply: "Place of supply",
  bank_ifsc: "IFSC",
  currency: "Currency",
  reverse_charge: "Reverse charge",
  uom: "Unit (lines)",
  hsn_sac_code: "HSN/SAC (lines)",
  item_code: "Item code (lines)",
};

export default function VendorDetail({ vendor, me, onClose }: { vendor: VendorRow; me: Me | null; onClose: () => void }) {
  const [learning, setLearning] = useState<Learning | null>(null);
  const [defaults, setDefaults] = useState({
    location_code: vendor.default_location_code ?? "",
    dimension_1_code: vendor.default_dimension_1_code ?? "",
    dimension_2_code: vendor.default_dimension_2_code ?? "",
  });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canEdit = hasRole(me, "vendor_master", "ap_manager");
  const no = encodeURIComponent(vendor.erp_no);

  const load = useCallback(() => {
    getJson<Learning>(`/api/v1/vendors/${no}/learning`)
      .then(setLearning)
      .catch((e: ApiError) => setError(e.message));
  }, [no]);
  useEffect(load, [load]);

  const done = (p: Promise<{ message: string }>) =>
    p
      .then((r) => {
        setMessage(r.message);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, maxWidth: 1000 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <Button onClick={onClose}>← Back to vendors</Button>
        <Subtitle1>
          {vendor.erp_no} · {vendor.name}
        </Subtitle1>
        {vendor.gst_vendor_type && vendor.gst_vendor_type !== "registered" && <Badge appearance="outline">{vendor.gst_vendor_type}</Badge>}
      </div>
      {message && (
        <MessageBar intent="success">
          <MessageBarBody>{message}</MessageBarBody>
        </MessageBar>
      )}
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}

      <Subtitle2>Default Division / Location (lines without a PO)</Subtitle2>
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
        {(
          [
            ["location_code", "Location"],
            ["dimension_1_code", "Division (dimension 1)"],
            ["dimension_2_code", "Dimension 2"],
          ] as ["location_code" | "dimension_1_code" | "dimension_2_code", string][]
        ).map(([k, label]) => (
          <Field key={k} label={label} size="small">
            <Input size="small" disabled={!canEdit} value={defaults[k]} onChange={(_, d) => setDefaults({ ...defaults, [k]: d.value })} />
          </Field>
        ))}
        {canEdit && (
          <Button size="small" appearance="primary" onClick={() => done(putJson(`/api/v1/vendors/${no}/defaults`, defaults))}>
            Save defaults
          </Button>
        )}
      </div>

      <Subtitle2>What we learned from corrections</Subtitle2>
      {learning && (
        <Caption1>
          {learning.stats.invoices} invoice(s) read ·{" "}
          {learning.stats.clean_pct === null ? "—" : `${learning.stats.clean_pct}% needed no correction`} · {learning.stats.corrections}{" "}
          correction(s) in all. A change made on {learning.threshold} different invoices is applied by itself (marked "learned", with an undo
          button); fewer than that, it's shown as a hint.
        </Caption1>
      )}
      <Table size="small" aria-label="Lessons">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Field</TableHeaderCell>
            <TableHeaderCell>When read as</TableHeaderCell>
            <TableHeaderCell>Change to</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }}>Seen</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }}>Applied</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
            <TableHeaderCell>Last</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }} />
          </TableRow>
        </TableHeader>
        <TableBody>
          {(learning?.lessons ?? []).map((l) => (
            <TableRow key={l.id}>
              <TableCell>{FIELD[l.field_name] ?? l.field_name}</TableCell>
              <TableCell>{l.from_value || <Caption1>(not found)</Caption1>}</TableCell>
              <TableCell>
                <b>{l.to_value}</b>
              </TableCell>
              <TableCell>{l.times_seen}×</TableCell>
              <TableCell>{l.times_applied}×</TableCell>
              <TableCell>
                <Badge appearance="outline" color={l.status === "off" ? "danger" : l.status === "suggested" ? "warning" : "success"}>
                  {l.status}
                </Badge>
              </TableCell>
              <TableCell>{formatDateTime(l.last_seen_at)}</TableCell>
              <TableCell>
                {canEdit && (
                  <Button size="small" appearance="subtle" onClick={() => done(deleteJson(`/api/v1/vendors/${no}/lessons/${l.id}`))}>
                    Forget
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {learning && learning.lessons.length === 0 && <Caption1>Nothing learned yet: corrections on the review screen teach the system.</Caption1>}
    </div>
  );
}
