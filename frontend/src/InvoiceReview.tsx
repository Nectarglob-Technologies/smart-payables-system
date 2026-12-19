import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Dropdown,
  Field,
  Input,
  MessageBar,
  MessageBarBody,
  Option,
  Subtitle1,
  Subtitle2,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import Workbench from "./Workbench";
import BillOfEntry from "./BillOfEntry";
import TdsPanel from "./TdsPanel";
import { ApiError, deleteJson, formatDateTime, formatMoney, getBlob, getJson, hasRole, Me, openFile, postJson } from "./api";

interface FieldInfo {
  raw: string | null;
  confidence: number | null;
  corrected: boolean;
  corrected_by: string | null;
  corrected_at: string | null;
  source?: "page" | "qr" | "microsoft" | "calculated" | "learned" | null; // B1: where the value came from
  note?: string | null;
}

interface Line {
  line_no: number;
  item_no: string | null;
  values: Record<string, string | null>;
  fields: Record<string, FieldInfo | null>;
}

interface Check {
  level: "error" | "warning" | "info";
  field: string | null;
  message: string;
}

interface ValidationResult {
  check_code: string;
  outcome: "pass" | "warn" | "fail" | "skipped";
  message: string;
  line_no: number | null;
}

interface InvoiceException {
  id: string;
  exception_type: string;
  severity: string;
  status: string;
  summary: string;
  assigned_role: string | null;
  resolution_code: string | null;
  resolution_note: string | null;
}

interface DimensionRow {
  line_no: number;
  location_code: string | null;
  dimension_1_code: string | null;
  dimension_2_code: string | null;
  amount: string;
  source: string;
}

interface Detail {
  id: string;
  status: string;
  document_id: string;
  filename: string;
  content_type: string;
  vendor: { vendor_no: string; name: string } | null;
  supply_type: string | null;
  extraction_confidence: number | null;
  duplicate_of: { invoice_id: string; invoice_no: string } | null;
  email?: {
    sender_email: string | null;
    sender_name: string | null;
    subject: string | null;
    received_at: string | null;
    sender_known: boolean;
    sender_matches_vendor: boolean;
  } | null;
  vendor_match?: "gstin" | "pan" | "name" | "manual" | null;
  gst_vendor_type?: string | null; // B4
  is_handwritten?: boolean;
  rcm_tax_amount?: string | null;
  dimensions?: { rows: DimensionRow[]; warnings: string[] }; // B4b
  irn_status?: string | null;
  reading?: { model: string | null; notes: string[] };
  can_edit: boolean;
  header: Record<string, string | null>;
  fields: Record<string, FieldInfo | null>;
  lines: Line[];
  checks: Check[];
  payment_hold: boolean;
  payment_hold_reason: string | null;
  validation: { outcome: string | null; started_at: string; results: ValidationResult[] } | null;
  exceptions: InvoiceException[];
  matching: Matching | null;
  approval: Approval | null;
  debit_notes: DebitNoteSummary[];
  net_payable: string;
  posting: PostingMessage[];
  bc_document_no: string | null;
  bc_posted_no: string | null;
  posted_at: string | null;
  payment?: { status: string; amount_paid: string; last_paid_at: string | null; msme_pay_by_date: string | null; due_date: string | null };
  itc?: { status: string; latest: { return_period: string; status: string; tax_difference: string; decision: string | null } | null };
}

interface Approval {
  status: string;
  amount: string;
  requested_at: string;
  steps: { approver_role: string | null; decision: string; comment: string | null; due_at: string | null; decided_at: string | null; acted_by_name: string | null }[];
}

interface DebitNoteSummary {
  id: string;
  debit_note_no: string;
  total_amount: string;
  status: string;
  erp_credit_memo_no: string | null;
}

interface PostingMessage {
  message_type: string;
  status: string;
  attempts: number;
  last_error: string | null;
  sent_at: string | null;
}

const ITC_TEXT: Record<string, string> = {
  not_checked: "not checked yet",
  matched: "matches GSTR-2B",
  mismatch: "differs from GSTR-2B",
  missing_in_2b: "not in GSTR-2B",
  not_eligible: "not eligible",
  claimed: "claimed",
};

function PaymentPanel({ detail }: { detail: Detail }) {
  const p = detail.payment;
  const itc = detail.itc;
  if (!p || !itc || !["pending_approval", "approved", "posting", "posted"].includes(detail.status)) return null;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, border: "1px solid #e0e0e0", borderRadius: 6, padding: 12 }}>
      <Subtitle2>Payment, MSME and ITC</Subtitle2>
      <Caption1>
        Payment (from BC): <b>{p.status.replace(/_/g, " ")}</b>
        {Number(p.amount_paid) > 0 ? ` · ₹${formatMoney(p.amount_paid)} paid` : ""}
        {p.last_paid_at ? ` · last on ${formatDateTime(p.last_paid_at)}` : ""}
      </Caption1>
      {p.msme_pay_by_date && (
        <Caption1>
          MSME vendor: pay by <b>{new Date(p.msme_pay_by_date + "T00:00:00").toLocaleDateString("en-IN")}</b> (section 43B(h))
        </Caption1>
      )}
      <Caption1>
        ITC: <b>{ITC_TEXT[itc.status] ?? itc.status}</b>
        {itc.latest && ` (${itc.latest.return_period.slice(4)}/${itc.latest.return_period.slice(0, 4)} 2B: ${itc.latest.status.replace(/_/g, " ")}${
          Number(itc.latest.tax_difference) !== 0 ? `, difference ₹${formatMoney(itc.latest.tax_difference)}` : ""
        }${itc.latest.decision ? `, decided: ${itc.latest.decision.replace(/_/g, " ")}` : ""})`}
      </Caption1>
    </div>
  );
}

function ApprovalPanel({ detail }: { detail: Detail }) {
  if (!detail.approval && detail.debit_notes.length === 0 && detail.posting.length === 0) return null;
  const a = detail.approval;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, border: "1px solid #e0e0e0", borderRadius: 6, padding: 12 }}>
      <Subtitle2>
        Approval and posting{" "}
        {detail.bc_posted_no && <Badge color="success">Posted in BC: {detail.bc_posted_no}</Badge>}
        {!detail.bc_posted_no && detail.status === "in_erp" && (
          <Badge color="informative">Created in BC as {detail.bc_document_no}: to be posted there</Badge>
        )}
      </Subtitle2>
      {a?.steps.map((st, i) => (
        <Caption1 key={i}>
          {st.approver_role === "auto" ? "Approved automatically" : `${st.approver_role}: ${st.decision}`}
          {st.acted_by_name ? ` by ${st.acted_by_name}` : ""}
          {st.decided_at ? ` on ${formatDateTime(st.decided_at)}` : st.due_at ? ` (due ${formatDateTime(st.due_at)})` : ""}
          {st.comment ? ` — "${st.comment}"` : ""}
        </Caption1>
      ))}
      {detail.debit_notes.map((d) => (
        <Caption1 key={d.id}>
          Debit note {d.debit_note_no}: ₹{formatMoney(d.total_amount)} · {d.status.replace(/_/g, " ")}
          {d.erp_credit_memo_no ? ` · BC credit memo ${d.erp_credit_memo_no}` : ""}{" "}
          <Button size="small" appearance="transparent" onClick={() => openFile(`/api/v1/debit-notes/${d.id}/pdf`)}>
            PDF
          </Button>
        </Caption1>
      ))}
      {detail.debit_notes.length > 0 && (
        <Caption1>
          <b>Net payable: ₹{formatMoney(detail.net_payable)}</b> (invoice ₹{formatMoney(detail.header.grand_total)} minus debit notes)
        </Caption1>
      )}
      {detail.posting.map((m, i) => (
        <Caption1 key={i}>
          {m.message_type.replace(/_/g, " ")}: {m.status}
          {m.attempts ? ` after ${m.attempts} attempt(s)` : ""}
          {m.last_error ? ` — ${m.last_error}` : ""}
        </Caption1>
      ))}
    </div>
  );
}



interface Allocation {
  line_no: number;
  qty_allocated: string;
  amount_allocated: string;
  method: string;
  po_no: string;
  po_line_no: number;
  po_description: string;
  unit_cost: string;
  receipt_no: string | null;
  receipt_date: string | null;
}

interface MatchVariance {
  line_no: number | null;
  variance_type: string;
  expected_value: string | null;
  actual_value: string | null;
  variance_amount: string;
  variance_pct: string | null;
  within_tolerance: boolean;
  resolution: string;
  resolved_by_name: string | null;
}

interface PickablePoLine {
  id: string;
  po_no: string;
  line_no: number;
  description: string;
  unit_cost: string;
  qty_ordered: string;
  qty_received: string;
  qty_invoiced: string;
}

interface Matching {
  run: { status: string; created_at: string; tolerance_snapshot: Record<string, string> } | null;
  allocations: Allocation[];
  variances: MatchVariance[];
  po_lines: PickablePoLine[];
}

const MATCH_COLOR: Record<string, "success" | "warning" | "danger" | "informative"> = {
  matched: "success",
  within_tolerance: "warning",
  variance: "danger",
  unmatched: "danger",
};
const VARIANCE_LABEL: Record<string, string> = {
  price: "Price",
  quantity: "Quantity",
  missing_receipt: "Not received",
  missing_po_line: "Not on PO",
  extra_charge: "Extra charge",
};

function MatchingPanel(props: { detail: Detail; canPick: boolean; onPick: (lineNo: number, poLineId: string | null) => void }) {
  const m = props.detail.matching;
  if (!m || (!m.run && !props.canPick)) return null;
  const tol = m.run?.tolerance_snapshot;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, border: "1px solid #e0e0e0", borderRadius: 6, padding: 12 }}>
      <Subtitle2>
        Matching (invoice ↔ PO ↔ receipt){" "}
        {m.run ? <Badge color={MATCH_COLOR[m.run.status] ?? "informative"}>{m.run.status.replace("_", " ")}</Badge> : <Badge>not yet</Badge>}
      </Subtitle2>
      {tol && (
        <Caption1>
          Tolerance: price {tol.price_pct}% and at most ₹{tol.price_amount}; quantity {tol.qty_pct}%
        </Caption1>
      )}
      <Table size="extra-small" aria-label="Matching">
        <TableHeader>
          <TableRow>
            <TableHeaderCell style={{ width: 40 }}>Line</TableHeaderCell>
            <TableHeaderCell>Matched to</TableHeaderCell>
            <TableHeaderCell style={{ width: 80 }}>Qty</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }}>PO rate</TableHeaderCell>
            <TableHeaderCell style={{ width: 70 }}>How</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {m.allocations.map((a, i) => (
            <TableRow key={i}>
              <TableCell>{a.line_no}</TableCell>
              <TableCell>
                {a.po_no} line {a.po_line_no} · {a.receipt_no ?? "no receipt"} <Caption1>({a.po_description})</Caption1>
              </TableCell>
              <TableCell>{Number(a.qty_allocated)}</TableCell>
              <TableCell>{formatMoney(a.unit_cost)}</TableCell>
              <TableCell>{a.method}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {m.variances.map((v, i) => (
        <Caption1 key={i}>
          <Badge appearance="outline" color={v.within_tolerance ? "warning" : "danger"}>
            {VARIANCE_LABEL[v.variance_type] ?? v.variance_type}
          </Badge>{" "}
          Line {v.line_no}: expected {v.expected_value !== null ? Number(v.expected_value) : "—"}, billed{" "}
          {v.actual_value !== null ? Number(v.actual_value) : "—"} · difference ₹{formatMoney(v.variance_amount)}
          {v.variance_pct ? ` (${Number(v.variance_pct)}%)` : ""} · {v.within_tolerance ? "within tolerance" : "over tolerance"} ·{" "}
          {v.resolution.replace("_", " ")}
          {v.resolved_by_name ? ` by ${v.resolved_by_name}` : ""}
        </Caption1>
      ))}
      {props.canPick && m.po_lines.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <Caption1>Wrong pairing? Pick the PO line for an invoice line (it is matched again):</Caption1>
          {props.detail.lines.map((line) => (
            <div key={line.line_no} style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <Caption1 style={{ width: 220 }}>
                Line {line.line_no}: {line.values.description}
              </Caption1>
              <Dropdown
                size="small"
                placeholder="Automatic"
                style={{ minWidth: 380 }}
                onOptionSelect={(_, d) => props.onPick(line.line_no, d.optionValue === "auto" ? null : d.optionValue ?? null)}
              >
                <Option value="auto">Automatic</Option>
                {m.po_lines.map((p) => (
                  <Option key={p.id} value={p.id} text={`${p.po_no} line ${p.line_no}`}>
                    {p.po_no} line {p.line_no} · {p.description} · ₹{formatMoney(p.unit_cost)} · received {Number(p.qty_received)}, invoiced{" "}
                    {Number(p.qty_invoiced)}
                  </Option>
                ))}
              </Dropdown>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const OUTCOME_ICON: Record<string, string> = { pass: "✓", warn: "!", fail: "✕", skipped: "–" };
const OUTCOME_COLOR: Record<string, string> = { pass: "#107c10", warn: "#f7630c", fail: "#d13438", skipped: "#8a8886" };

function ValidationPanel({ detail }: { detail: Detail }) {
  const v = detail.validation;
  if (!v && detail.status !== "validating") return null;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, border: "1px solid #e0e0e0", borderRadius: 6, padding: 12 }}>
      <Subtitle2>
        Validation{" "}
        {v ? (
          <Badge color={v.outcome === "failed" ? "danger" : v.outcome === "warnings" ? "warning" : "success"}>{v.outcome ?? "running"}</Badge>
        ) : (
          <Badge color="informative">running…</Badge>
        )}
      </Subtitle2>
      {detail.payment_hold && (
        <MessageBar intent="error">
          <MessageBarBody>Payment hold: {detail.payment_hold_reason}</MessageBarBody>
        </MessageBar>
      )}
      {detail.exceptions.map((e) => (
        <Caption1 key={e.id}>
          <Badge appearance="outline" color={e.status === "open" || e.status === "in_progress" ? "danger" : "subtle"}>
            {e.exception_type.replace("_", " ")} · {e.status.replace("_", " ")}
          </Badge>{" "}
          {e.summary} {e.assigned_role ? `→ ${e.assigned_role}` : ""}
          {e.resolution_note ? ` (${e.resolution_code}: ${e.resolution_note})` : e.resolution_code ? ` (${e.resolution_code})` : ""}
        </Caption1>
      ))}
      {v?.results.map((r, i) => (
        <div key={i} style={{ display: "flex", gap: 8 }}>
          <span style={{ color: OUTCOME_COLOR[r.outcome], fontWeight: 700, width: 14 }}>{OUTCOME_ICON[r.outcome]}</span>
          <Caption1>{r.message}</Caption1>
        </div>
      ))}
    </div>
  );
}

interface Vendor {
  erp_no: string;
  name: string;
}

// Green = read with confidence, amber = check it, red = missing or doubtful, blue = checked by a person.
function colorOf(info: FieldInfo | null | undefined, value: string | null): string {
  if (info?.corrected) return "#0f6cbd";
  if (!info) return value ? "#c7c7c7" : "#d13438";
  const c = info.confidence ?? 0;
  if (c >= 0.9) return "#107c10";
  if (c >= 0.7) return "#f7630c";
  return "#d13438";
}

const SOURCES: Record<string, string> = {
  qr: "from the e-invoice QR",
  microsoft: "from Microsoft's invoice model",
  calculated: "worked out",
  page: "read from the page",
  learned: "learned from earlier corrections on this vendor's invoices",
};

function hint(info: FieldInfo | null | undefined): string {
  if (!info) return "Not found on the document";
  if (info.corrected) return `Checked by ${info.corrected_by ?? "someone"}${info.raw ? ` (AI read "${info.raw}")` : ""}`;
  const pct = info.confidence !== null ? `${Math.round(info.confidence * 100)}%` : "";
  const from = info.source ? ` · ${SOURCES[info.source] ?? info.source}` : "";
  const note = info.note ? ` · ${info.note}` : "";
  return info.raw ? `Read as "${info.raw}" ${pct}${from}${note}` : `Not found ${pct}${note}`;
}

const VENDOR_MATCH: Record<string, string> = {
  gstin: "vendor found by GSTIN",
  pan: "vendor found by PAN",
  name: "vendor found by name: please confirm",
  manual: "vendor chosen by a person",
};
const VENDOR_TYPE: Record<string, string> = {
  import: "Import (foreign supplier: no GST on the invoice, IGST at customs)",
  unregistered: "Unregistered (no GST; reverse charge for some services)",
  composite: "Composition dealer (can't charge GST)",
  exempted: "Exempted (no GST)",
  sez: "SEZ unit (IGST only)",
};
const QR_STATUS: Record<string, string> = {
  verified: "e-invoice QR signature verified",
  invalid: "e-invoice QR signature INVALID",
};

const HEADER: [string, string][] = [
  ["invoice_no", "Invoice number"],
  ["invoice_date", "Invoice date (YYYY-MM-DD or DD-MM-YYYY)"],
  ["due_date", "Due date"],
  ["po_reference", "PO reference"],
  ["vendor_name", "Vendor name (as printed)"],
  ["vendor_gstin", "Vendor GSTIN"],
  ["buyer_gstin", "Our GSTIN (buyer)"],
  ["place_of_supply", "Place of supply (state code)"],
  ["currency", "Currency (INR, USD, EUR …)"],
  ["exchange_rate", "Exchange rate (₹ per 1 unit of the currency)"],
  ["reverse_charge", "Reverse charge (Yes / No)"],
];
const AMOUNTS: [string, string][] = [
  ["taxable_amount", "Taxable value"],
  ["cgst_amount", "CGST"],
  ["sgst_amount", "SGST"],
  ["igst_amount", "IGST"],
  ["cess_amount", "Cess"],
  ["round_off", "Round off"],
  ["grand_total", "Grand total"],
];
const BANK: [string, string][] = [
  ["bank_account_no", "Bank account (only last 4 digits kept)"],
  ["bank_ifsc", "IFSC"],
];
const LINE_COLS: [string, string, number][] = [
  ["description", "Description", 220],
  ["item_code", "Item code", 105],
  ["hsn_sac_code", "HSN/SAC", 95],
  ["qty", "Qty", 70],
  ["uom", "UOM", 80],
  ["unit_price", "Rate", 80],
  ["taxable_amount", "Taxable", 95],
  ["gst_rate", "GST %", 60],
  ["cgst_amount", "CGST", 80],
  ["sgst_amount", "SGST", 80],
  ["igst_amount", "IGST", 80],
];

// A text box that saves when you leave it (only if the value changed).
// B4b: a value learned from earlier corrections shows a ↶ inside the box: one click puts back
// what was printed (and switches that lesson off).
function EditBox(props: {
  value: string | null;
  info: FieldInfo | null | undefined;
  disabled: boolean;
  width?: number;
  onSave: (value: string) => void;
}) {
  const [text, setText] = useState(props.value ?? "");
  useEffect(() => setText(props.value ?? ""), [props.value]);
  const learned = props.info?.source === "learned" && !props.info.corrected && !props.disabled;
  return (
    <Input
      size="small"
      value={text}
      disabled={props.disabled}
      title={hint(props.info)}
      style={{
        width: props.width ?? "100%",
        minWidth: 0,
        borderLeft: `4px solid ${colorOf(props.info, props.value)}`,
      }}
      contentAfter={
        learned ? (
          <Button
            size="small"
            appearance="transparent"
            title={`Learned value: undo (back to "${props.info?.raw ?? ""}" as printed)`}
            style={{ minWidth: 0, padding: "0 2px", color: "#8764b8", fontWeight: 600 }}
            onClick={() => props.onSave(props.info?.raw ?? "")}
          >
            ↶
          </Button>
        ) : undefined
      }
      onChange={(_, d) => setText(d.value)}
      onBlur={() => {
        if (text !== (props.value ?? "")) props.onSave(text);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
      }}
    />
  );
}

export default function InvoiceReview({ invoiceId, me, onClose }: { invoiceId: string; me: Me | null; onClose: () => void }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [fileUrl, setFileUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const isReviewer = hasRole(me, "ap_clerk", "ap_manager");
  const isManager = hasRole(me, "ap_manager");

  const load = useCallback(() => {
    getJson<Detail>(`/api/v1/invoices/${invoiceId}`)
      .then((d) => setDetail(d))
      .catch((e: ApiError) => setError(e.message));
  }, [invoiceId]);

  useEffect(load, [load]);
  useEffect(() => {
    getJson<Vendor[]>("/api/v1/vendors")
      .then(setVendors)
      .catch(() => setVendors([]));
  }, []);

  // The file needs the user header, so it's fetched here and shown from a local blob URL.
  const documentId = detail?.document_id;
  useEffect(() => {
    if (!documentId) return;
    let url: string | null = null;
    getBlob(`/api/v1/documents/${documentId}/file`)
      .then((blob) => {
        url = URL.createObjectURL(blob);
        setFileUrl(url);
      })
      .catch((e: ApiError) => setError(`Can't show the file: ${e.message}`));
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [documentId]);

  const save = (field: string, value: string | null, lineNo?: number) => {
    postJson(`/api/v1/invoices/${invoiceId}/fields`, { field, value, line_no: lineNo ?? null })
      .then(() => setError(null))
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  const action = (promise: Promise<{ message: string }>, close = false) => {
    promise
      .then((r) => {
        setMessage(r.message);
        setError(null);
        if (close) onClose();
      })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  if (!detail) {
    return error ? (
      <MessageBar intent="error">
        <MessageBarBody>{error}</MessageBarBody>
      </MessageBar>
    ) : (
      <Caption1>Loading…</Caption1>
    );
  }

  const editable = detail.can_edit && isReviewer;
  const box = (name: string, label: string) => (
    <Field key={name} label={label} hint={hint(detail.fields[name])} size="small">
      <EditBox value={detail.header[name]} info={detail.fields[name]} disabled={!editable} onSave={(v) => save(name, v)} />
    </Field>
  );
  const errors = detail.checks.filter((c) => c.level === "error");
  const isImage = detail.content_type.startsWith("image/");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <Button onClick={onClose}>← Back to list</Button>
        <Subtitle1>{detail.header.invoice_no ?? "(no invoice number)"}</Subtitle1>
        <Badge>{detail.status.replace("_", " ")}</Badge>
        <Caption1>
          {detail.filename} · AI confidence{" "}
          {detail.extraction_confidence !== null ? `${Math.round(detail.extraction_confidence * 100)}%` : "—"}
          {detail.supply_type ? ` · ${detail.supply_type.replace("_", "-")}` : ""}
          {detail.vendor_match ? ` · ${VENDOR_MATCH[detail.vendor_match] ?? detail.vendor_match}` : ""}
          {detail.reading?.model ? ` · ${detail.reading.model}` : ""}
        </Caption1>
        {detail.irn_status && QR_STATUS[detail.irn_status] && (
          <Badge color={detail.irn_status === "verified" ? "success" : "danger"}>{QR_STATUS[detail.irn_status]}</Badge>
        )}
        <div style={{ flex: 1 }} />
        {editable && (
          <Button
            appearance="primary"
            disabled={errors.length > 0}
            title={errors.map((e) => e.message).join("; ")}
            onClick={() => action(postJson(`/api/v1/invoices/${invoiceId}/submit`), true)}
          >
            Submit
          </Button>
        )}
        {hasRole(me, "ap_manager", "tax", "vendor_master") && ["validating", "exception"].includes(detail.status) && (
          <Button onClick={() => action(postJson(`/api/v1/invoices/${invoiceId}/recheck`))}>Check again</Button>
        )}
        {isManager && ["validating", "exception", "pending_approval"].includes(detail.status) && (
          <Button onClick={() => action(postJson(`/api/v1/invoices/${invoiceId}/send-back`, { reason: null }))}>Send back to review</Button>
        )}
        {isManager && ["needs_review", "duplicate"].includes(detail.status) && (
          <Button onClick={() => action(postJson(`/api/v1/documents/${detail.document_id}/not-invoice`), true)}>Not an invoice</Button>
        )}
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
      {detail.reading && detail.reading.notes.length > 0 && (
        <MessageBar intent="info">
          <MessageBarBody>{detail.reading.notes.join(" · ")}</MessageBarBody>
        </MessageBar>
      )}
      {detail.email && (
        <MessageBar intent={detail.email.sender_matches_vendor ? "info" : "warning"}>
          <MessageBarBody>
            Received by email from {detail.email.sender_email}
            {detail.email.subject ? ` ("${detail.email.subject}")` : ""} on {formatDateTime(detail.email.received_at)}.
            {!detail.email.sender_matches_vendor &&
              " Unknown sender: this address is not the vendor's email in BC. Check the invoice is genuine before approving."}
          </MessageBarBody>
        </MessageBar>
      )}
      {detail.duplicate_of && (
        <MessageBar intent="error">
          <MessageBarBody>
            Duplicate: this vendor's invoice {detail.duplicate_of.invoice_no} is already in the system. It can't be edited; an AP manager can mark it "not an invoice".
          </MessageBarBody>
        </MessageBar>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "minmax(380px, 1fr) minmax(460px, 1fr)", gap: 16, alignItems: "start" }}>
        <div style={{ position: "sticky", top: 8 }}>
          {fileUrl &&
            (isImage ? (
              <img src={fileUrl} alt={detail.filename} style={{ width: "100%", border: "1px solid #ddd" }} />
            ) : (
              <iframe src={fileUrl} title={detail.filename} style={{ width: "100%", height: "80vh", border: "1px solid #ddd" }} />
            ))}
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <ApprovalPanel detail={detail} />
          <PaymentPanel detail={detail} />
          <ValidationPanel detail={detail} />
          <MatchingPanel
            detail={detail}
            canPick={hasRole(me, "ap_clerk", "ap_manager", "purchase") && ["exception", "pending_approval"].includes(detail.status)}
            onPick={(lineNo, poLineId) =>
              action(postJson(`/api/v1/invoices/${invoiceId}/lines/${lineNo}/po-line`, { po_line_id: poLineId }))
            }
          />
          {["validating", "exception", "pending_approval"].includes(detail.status) && (
            <Workbench invoiceId={invoiceId} me={me} onChanged={load} />
          )}
          {detail.is_handwritten && (
            <MessageBar intent="warning">
              <MessageBarBody>Handwritten bill: compare every value with the image before submitting.</MessageBarBody>
            </MessageBar>
          )}
          {detail.gst_vendor_type && detail.gst_vendor_type !== "registered" && (
            <Caption1>
              Vendor type in BC: <b>{VENDOR_TYPE[detail.gst_vendor_type] ?? detail.gst_vendor_type}</b>
            </Caption1>
          )}
          {Number(detail.rcm_tax_amount ?? 0) > 0 && (
            <Caption1>
              Reverse charge: we pay GST of ₹{formatMoney(detail.rcm_tax_amount ?? "0")} ourselves (not to the vendor).
            </Caption1>
          )}
          {(detail.gst_vendor_type === "import" || (detail.header.currency ?? "INR") !== "INR") && (
            <BillOfEntry invoiceId={invoiceId} me={me} />
          )}
          {(detail.dimensions?.warnings ?? []).map((w, i) => (
            <MessageBar key={`dim${i}`} intent="warning">
              <MessageBarBody>{w}</MessageBarBody>
            </MessageBar>
          ))}
          {detail.can_edit && detail.checks.map((c, i) => (
            <MessageBar key={i} intent={c.level === "error" ? "error" : c.level === "warning" ? "warning" : "info"}>
              <MessageBarBody>{c.message}</MessageBarBody>
            </MessageBar>
          ))}

          <Subtitle2>Vendor</Subtitle2>
          <Field
            size="small"
            label="Vendor in Business Central"
            hint={detail.vendor ? `Matched: ${detail.vendor.vendor_no}` : "Not matched: pick the vendor"}
          >
            <Dropdown
              size="small"
              disabled={!editable}
              value={detail.vendor ? `${detail.vendor.vendor_no} · ${detail.vendor.name}` : ""}
              selectedOptions={detail.vendor ? [detail.vendor.vendor_no] : []}
              placeholder="Pick the vendor"
              onOptionSelect={(_, d) => save("vendor_no", d.optionValue ?? null)}
              style={{ borderLeft: `4px solid ${detail.vendor ? "#107c10" : "#d13438"}` }}
            >
              {vendors.map((v) => (
                <Option key={v.erp_no} value={v.erp_no} text={`${v.erp_no} · ${v.name}`}>
                  {v.erp_no} · {v.name}
                </Option>
              ))}
            </Dropdown>
          </Field>

          <Subtitle2>Invoice</Subtitle2>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>{HEADER.map(([n, l]) => box(n, l))}</div>

          <Subtitle2>Amounts ({(detail.header.currency ?? "INR") === "INR" ? "₹" : detail.header.currency})</Subtitle2>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>{AMOUNTS.map(([n, l]) => box(n, l))}</div>

          <Subtitle2>Bank details on the invoice</Subtitle2>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>{BANK.map(([n, l]) => box(n, l))}</div>
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <Subtitle2>Lines</Subtitle2>
        {editable && (
          <Button size="small" onClick={() => action(postJson(`/api/v1/invoices/${invoiceId}/lines`))}>
            + Add line
          </Button>
        )}
      </div>
      <div style={{ overflowX: "auto" }}>
        <Table size="extra-small" aria-label="Lines" style={{ minWidth: 1250 }}>
          <TableHeader>
            <TableRow>
              <TableHeaderCell style={{ width: 30 }}>#</TableHeaderCell>
              {LINE_COLS.map(([n, l, w]) => (
                <TableHeaderCell key={n} style={{ width: w }}>
                  {l}
                </TableHeaderCell>
              ))}
              <TableHeaderCell style={{ width: 90 }}>Total</TableHeaderCell>
              <TableHeaderCell style={{ width: 80 }}>BC item</TableHeaderCell>
              <TableHeaderCell style={{ width: 130 }}>Location · Division</TableHeaderCell>
              <TableHeaderCell style={{ width: 40 }} />
            </TableRow>
          </TableHeader>
          <TableBody>
            {detail.lines.map((line) => (
              <TableRow key={line.line_no}>
                <TableCell>{line.line_no}</TableCell>
                {LINE_COLS.map(([n, , w]) => (
                  <TableCell key={n}>
                    <EditBox
                      value={line.values[n]}
                      info={line.fields[n]}
                      disabled={!editable}
                      width={w - 8}
                      onSave={(v) => save(n, v, line.line_no)}
                    />
                  </TableCell>
                ))}
                <TableCell style={{ textAlign: "right" }}>{formatMoney(line.values.line_total)}</TableCell>
                <TableCell>{line.item_no ?? <Caption1>—</Caption1>}</TableCell>
                <TableCell>
                  <Caption1>
                    {(detail.dimensions?.rows ?? [])
                      .filter((d) => d.line_no === line.line_no)
                      .map((d) => `${d.location_code ?? "—"} · ${d.dimension_1_code ?? "—"}${d.source === "manual" ? " (set)" : ""}`)
                      .join(" / ") || "—"}
                  </Caption1>
                </TableCell>
                <TableCell>
                  {editable && (
                    <Button
                      size="small"
                      appearance="subtle"
                      title="Delete line"
                      onClick={() => action(deleteJson(`/api/v1/invoices/${invoiceId}/lines/${line.line_no}`))}
                    >
                      ✕
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {/* B6b: TDS per line, under the lines it is about */}
        {detail.vendor && <TdsPanel invoiceId={invoiceId} status={detail.status} me={me} />}
      </div>
      <Caption1>
        Colours: green = read with confidence · orange = please check (also values learned from earlier corrections, with ↶ to undo) · red = missing or doubtful · blue = checked by a person. Hover a box to
        see what the AI read. Changes save when you leave a box.
      </Caption1>
    </div>
  );
}
