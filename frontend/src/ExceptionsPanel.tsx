import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Card,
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
  Textarea,
  ToggleButton,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatDateTime, formatMoney, getJson, Me, postJson } from "./api";
import InvoiceReview from "./InvoiceReview";
import AgeingView from "./AgeingView";

interface Row {
  id: string;
  invoice_id: string;
  exception_type: string;
  severity: string;
  status: string;
  summary: string;
  assigned_role: string | null;
  assigned_user_name: string | null;
  sla_due_at: string | null;
  created_at: string;
  resolved_at: string | null;
  resolution_code: string | null;
  resolution_label?: string | null; // B3
  team_label?: string | null; // B3
  escalation_level?: number;
  invoice_no: string | null;
  grand_total: string | null;
  invoice_status: string;
  vendor_name: string | null;
}

type Scope = "mine" | "open" | "closed" | "ageing";
type Color = "danger" | "warning" | "informative" | "subtle" | "severe" | "success";

const TYPE_LABEL: Record<string, string> = {
  gst: "GST",
  duplicate: "Duplicate?",
  bank_change: "Bank change",
  vendor_unknown: "Unknown vendor",
  price_variance: "Price difference",
  quantity_variance: "Quantity difference",
  missing_receipt: "Not received",
  missing_po: "Not on PO",
  po_problem: "PO problem",
  invoice_date: "Invoice date",
  posting_failed: "Posting failed",
  tds: "TDS",
  exchange_rate: "Exchange rate",
  itc_risk: "ITC at risk",
  msme_due: "MSME payment due",
  other: "Other",
};
const SEVERITY_COLOR: Record<string, Color> = { critical: "danger", high: "severe", medium: "warning", low: "informative" };

function overdue(r: { sla_due_at: string | null; status: string }): boolean {
  return !!r.sla_due_at && ["open", "in_progress", "waiting_vendor"].includes(r.status) && new Date(r.sla_due_at) < new Date();
}

export default function ExceptionsPanel({ me }: { me: Me | null }) {
  const [scope, setScope] = useState<Scope>("mine");
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(() => {
    if (scope === "ageing") return;
    getJson<Row[]>(`/api/v1/exceptions?scope=${scope}`)
      .then((r) => {
        setRows(r);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [scope]);

  useEffect(load, [load]);

  if (openId) {
    return (
      <ExceptionDetail
        id={openId}
        me={me}
        onClose={() => {
          setOpenId(null);
          load();
        }}
      />
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", gap: 8 }}>
        {(
          [
            ["mine", "My queue"],
            ["open", "All open"],
            ["closed", "Closed"],
            ["ageing", "Ageing"],
          ] as [Scope, string][]
        ).map(([s, label]) => (
          <ToggleButton key={s} checked={scope === s} onClick={() => setScope(s)}>
            {label}
          </ToggleButton>
        ))}
        <Button appearance="subtle" onClick={load}>
          Refresh
        </Button>
      </div>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {scope === "ageing" ? (
        <AgeingView onOpen={setOpenId} />
      ) : (
        <>
      <Table size="small" aria-label="Exceptions">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Due</TableHeaderCell>
            <TableHeaderCell>Severity</TableHeaderCell>
            <TableHeaderCell>Type</TableHeaderCell>
            <TableHeaderCell>Vendor</TableHeaderCell>
            <TableHeaderCell>Invoice</TableHeaderCell>
            <TableHeaderCell>Total (₹)</TableHeaderCell>
            <TableHeaderCell>Problem</TableHeaderCell>
            <TableHeaderCell>Team</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.id} onClick={() => setOpenId(r.id)} style={{ cursor: "pointer" }}>
              <TableCell>
                <span style={{ color: overdue(r) ? "#d13438" : undefined, fontWeight: overdue(r) ? 700 : undefined }}>
                  {r.resolved_at ? `closed ${formatDateTime(r.resolved_at)}` : formatDateTime(r.sla_due_at)}
                  {overdue(r) ? " (overdue)" : ""}
                </span>
              </TableCell>
              <TableCell>
                <Badge color={SEVERITY_COLOR[r.severity] ?? "informative"}>{r.severity}</Badge>
              </TableCell>
              <TableCell>
                {TYPE_LABEL[r.exception_type] ?? r.exception_type}
                {!!r.escalation_level && !r.resolved_at && (
                  <Badge color="warning" style={{ marginLeft: 4 }}>
                    escalated {r.escalation_level === 1 ? "to AP manager" : "to finance head"}
                  </Badge>
                )}
              </TableCell>
              <TableCell>{r.vendor_name ?? "—"}</TableCell>
              <TableCell>{r.invoice_no ?? "—"}</TableCell>
              <TableCell style={{ textAlign: "right" }}>{formatMoney(r.grand_total)}</TableCell>
              <TableCell>
                <Caption1>{r.summary.length > 120 ? r.summary.slice(0, 120) + "…" : r.summary}</Caption1>
              </TableCell>
              <TableCell>{r.team_label ?? r.assigned_role}</TableCell>
              <TableCell>
                {r.status.replace("_", " ")}
                {r.assigned_user_name ? ` · ${r.assigned_user_name}` : ""}
                {r.resolution_code ? ` (${r.resolution_label ?? r.resolution_code.replace(/_/g, " ")})` : ""}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length === 0 && <Caption1>{scope === "mine" ? "Nothing in your queue." : "Nothing here."}</Caption1>}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ detail

interface InvoiceSummary {
  id: string;
  invoice_no: string | null;
  invoice_date: string | null;
  grand_total: string;
  po_reference: string | null;
  status: string;
  payment_hold: boolean;
  vendor_no: string | null;
  vendor_name: string | null;
  vendor_gstin: string | null;
  bank_account_last4: string | null;
  bank_ifsc: string | null;
  original_filename: string | null;
  created_at: string;
}

interface Candidate {
  id: string;
  score: string;
  reasons: Record<string, unknown>;
  decision: string;
  decided_by_name: string | null;
  other: InvoiceSummary | null;
}

interface Verification {
  status: string;
  name_at_bank: string | null;
  name_match_score: string | null;
  provider_ref: string | null;
  requested_at: string;
  requested_by_name: string | null;
}

interface Bank {
  vendor_name: string;
  vendor_no: string;
  phone_on_file: string | null;
  previous_account_last4: string | null;
  new_account_last4: string;
  new_ifsc: string | null;
  status: string;
  verifications: Verification[];
}

interface Reason {
  code: string;
  label: string;
  team: string;
  team_label: string;
  close_as: string; // resolved, waived or "" (either)
  note_required: boolean;
}

interface Holder {
  assigned_role: string | null;
  team_label: string | null;
  user_name: string | null;
  by_name: string | null;
  note: string | null;
  from_at: string;
  hours: number;
}

interface ExceptionData {
  exception: Row & { resolution_note: string | null; escalation_level: number };
  reasons?: Reason[]; // B3
  history?: Holder[];
  teams?: { role: string; label: string }[];
  members?: { id: string; name: string; roles: string[] }[];
  invoice: InvoiceSummary;
  results: { check_code: string; outcome: string; message: string; line_no: number | null }[];
  comments: { body: string; created_at: string; author: string }[];
  can_act: boolean;
  can_decide_bank: boolean;
  itc?: Record<string, unknown> | null;
  duplicates: Candidate[];
  bank: Bank | null;
  variances: VarianceRow[];
  variance_actions?: string[];
  posting_actions?: string[];
  hint?: string;
}

interface VarianceRow {
  line_no: number | null;
  description: string | null;
  variance_type: string;
  expected_value: string | null;
  actual_value: string | null;
  variance_amount: string;
  variance_pct: string | null;
  gst_rate: string | null;
  resolution: string;
  debit_note_gst: string;
  debit_note_total: string;
}

const ACTION_LABEL: Record<string, string> = {
  accept: "Accept as billed",
  debit_note: "Debit note for the difference",
  wait_for_receipt: "Wait for receipt",
};

interface BankResult {
  status: string;
  name_at_bank: string | null;
  vendor_name: string;
  name_match: number | null;
  looks_genuine: boolean;
  message: string;
}

function ExceptionDetail({ id, me, onClose }: { id: string; me: Me | null; onClose: () => void }) {
  const [data, setData] = useState<ExceptionData | null>(null);
  const [note, setNote] = useState("");
  const [comment, setComment] = useState("");
  const [account, setAccount] = useState("");
  const [ifsc, setIfsc] = useState("");
  const [method, setMethod] = useState("bank_verification");
  const [bankResult, setBankResult] = useState<BankResult | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showInvoice, setShowInvoice] = useState(false);
  const [reason, setReason] = useState<string>("");
  const [team, setTeam] = useState<string>("");
  const [person, setPerson] = useState<string>("");
  const [passNote, setPassNote] = useState("");

  const load = useCallback(() => {
    getJson<ExceptionData>(`/api/v1/exceptions/${id}`)
      .then(setData)
      .catch((e: ApiError) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);

  const act = (url: string, body?: unknown) => {
    postJson<{ message: string }>(url, body)
      .then((r) => {
        setMessage(r.message);
        setError(null);
        setNote("");
        setReason("");
        setPassNote("");
      })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  if (!data) return error ? <Caption1>{error}</Caption1> : <Caption1>Loading…</Caption1>;
  if (showInvoice) return <InvoiceReview invoiceId={data.invoice.id} me={me} onClose={() => setShowInvoice(false)} />;

  const e = data.exception;
  const isOpen = ["open", "in_progress", "waiting_vendor"].includes(e.status);
  const base = `/api/v1/exceptions/${id}`;
  const inv = data.invoice;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, maxWidth: 1100 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <Button onClick={onClose}>← Back to queue</Button>
        <Subtitle1>{TYPE_LABEL[e.exception_type] ?? e.exception_type}</Subtitle1>
        <Badge color={SEVERITY_COLOR[e.severity] ?? "informative"}>{e.severity}</Badge>
        <Badge appearance="outline">{e.status.replace("_", " ")}</Badge>
        <Caption1>
          Team: {e.team_label ?? e.assigned_role}
          {e.assigned_user_name ? ` · ${e.assigned_user_name}` : ""} · due {formatDateTime(e.sla_due_at)}
          {overdue(e) ? " (overdue)" : ""}
          {!isOpen && e.resolution_code ? ` · closed: ${e.resolution_label ?? e.resolution_code}` : ""}
          {!isOpen && e.resolution_note ? ` (${e.resolution_note})` : ""}
        </Caption1>
        <div style={{ flex: 1 }} />
        {isOpen && data.can_act && <Button onClick={() => act(`${base}/take`)}>Take it</Button>}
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

      <Card>
        <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "center" }}>
          <div>
            <Caption1>Vendor</Caption1>
            <div>
              {inv.vendor_name} {inv.vendor_no ? `(${inv.vendor_no})` : ""}
            </div>
          </div>
          <div>
            <Caption1>Invoice</Caption1>
            <div>
              {inv.invoice_no} · {formatDate(inv.invoice_date)}
            </div>
          </div>
          <div>
            <Caption1>Total</Caption1>
            <div>₹ {formatMoney(inv.grand_total)}</div>
          </div>
          <div>
            <Caption1>Invoice status</Caption1>
            <div>
              {inv.status} {inv.payment_hold && <Badge color="danger">Payment hold</Badge>}
            </div>
          </div>
          <Button onClick={() => setShowInvoice(true)}>Open invoice</Button>
        </div>
      </Card>

      <MessageBar intent={isOpen ? "warning" : "info"}>
        <MessageBarBody>
          {e.summary}
          {!isOpen && ` — closed: ${e.resolution_code ?? ""}${e.resolution_note ? `, "${e.resolution_note}"` : ""}`}
        </MessageBarBody>
      </MessageBar>

      {e.exception_type === "duplicate" &&
        data.duplicates.map((c) => (
          <Card key={c.id}>
            <Subtitle2>
              Possible duplicate: {Math.round(Number(c.score) * 100)}% likely{" "}
              {c.decision !== "pending" && <Badge>{`${c.decision.replace("_", " ")} (${c.decided_by_name ?? ""})`}</Badge>}
            </Subtitle2>
            <Table size="small" aria-label="Compare">
              <TableHeader>
                <TableRow>
                  <TableHeaderCell />
                  <TableHeaderCell>This invoice</TableHeaderCell>
                  <TableHeaderCell>Already in the system</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(
                  [
                    ["Invoice no.", inv.invoice_no, c.other?.invoice_no],
                    ["Date", formatDate(inv.invoice_date), formatDate(c.other?.invoice_date ?? null)],
                    ["Total (₹)", formatMoney(inv.grand_total), formatMoney(c.other?.grand_total ?? null)],
                    ["PO", inv.po_reference, c.other?.po_reference],
                    ["Status", inv.status, c.other?.status],
                    ["File", inv.original_filename, c.other?.original_filename],
                    ["Uploaded", formatDateTime(inv.created_at), formatDateTime(c.other?.created_at ?? null)],
                  ] as [string, string | null | undefined, string | null | undefined][]
                ).map(([label, a, b]) => (
                  <TableRow key={label}>
                    <TableCell>{label}</TableCell>
                    <TableCell style={{ fontWeight: a === b ? 700 : undefined }}>{a ?? "—"}</TableCell>
                    <TableCell style={{ fontWeight: a === b ? 700 : undefined }}>{b ?? "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Caption1>Bold = same on both. Why flagged: {JSON.stringify(c.reasons)}</Caption1>
            {isOpen && data.can_act && c.decision === "pending" && (
              <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                <Field label="Note" style={{ flex: 1 }}>
                  <Input value={note} onChange={(_, d) => setNote(d.value)} />
                </Field>
                <Button appearance="primary" onClick={() => act(`${base}/duplicate-decision`, { candidate_id: c.id, decision: "duplicate", note })}>
                  It's a duplicate
                </Button>
                <Button onClick={() => act(`${base}/duplicate-decision`, { candidate_id: c.id, decision: "not_duplicate", note })}>
                  Not a duplicate
                </Button>
              </div>
            )}
          </Card>
        ))}

      {e.exception_type === "itc_risk" && (
        <Card>
          <Subtitle2>ITC at risk</Subtitle2>
          <Caption1>
            Found by the GSTR-2B reconciliation
            {data.itc ? ` (${String(data.itc.return_period).slice(4)}/${String(data.itc.return_period).slice(0, 4)}: ${String(data.itc.status).replace(/_/g, " ")}, difference ₹ ${formatMoney(data.itc.tax_difference as string)})` : ""}
            . The tax team decides on the ITC tab: follow up with the vendor, hold the payment, accept the 2B values or mark
            it not eligible. It closes by itself when a later 2B matches.
          </Caption1>
        </Card>
      )}

      {e.exception_type === "msme_due" && (
        <Card>
          <Subtitle2>MSME payment deadline</Subtitle2>
          <Caption1>
            Pay this invoice in BC by the date above (MSME tab). It closes by itself when the payment comes from BC with the next
            sync. Waive it only if there's a reason not to pay (e.g. a dispute), and write it down.
          </Caption1>
        </Card>
      )}

      {e.exception_type === "bank_change" && data.bank && (
        <Card>
          <Subtitle2>Bank account change: {data.bank.status.replace("_", " ")}</Subtitle2>
          <Caption1>
            Account in BC: …{data.bank.previous_account_last4 ?? "none"} · On the invoice: …{data.bank.new_account_last4} (IFSC{" "}
            {data.bank.new_ifsc ?? "—"}) · Vendor phone on file: {data.bank.phone_on_file ?? "—"} (call this number, never one on the
            invoice)
          </Caption1>
          {isOpen && (data.can_act || data.can_decide_bank) && (
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
              <Field label="Account number (from the invoice)">
                <Input value={account} onChange={(_, d) => setAccount(d.value)} />
              </Field>
              <Field label="IFSC">
                <Input value={ifsc} onChange={(_, d) => setIfsc(d.value)} />
              </Field>
              <Button
                onClick={() =>
                  postJson<BankResult>(`${base}/bank-verify`, { account_no: account, ifsc })
                    .then((r) => {
                      setBankResult(r);
                      setError(null);
                    })
                    .catch((err: ApiError) => setError(err.message))
                    .finally(load)
                }
              >
                Verify with bank (penny drop)
              </Button>
            </div>
          )}
          {bankResult && (
            <MessageBar intent={bankResult.looks_genuine ? "success" : "error"}>
              <MessageBarBody>
                {bankResult.status === "success"
                  ? `Account holder at the bank: ${bankResult.name_at_bank} — vendor: ${bankResult.vendor_name} — name match ${Math.round(
                      (bankResult.name_match ?? 0) * 100,
                    )}%. ${bankResult.looks_genuine ? "Looks genuine." : "Names don't match: likely fraud."}`
                  : bankResult.message}
              </MessageBarBody>
            </MessageBar>
          )}
          {data.bank.verifications.map((v, i) => (
            <Caption1 key={i}>
              {formatDateTime(v.requested_at)} · {v.requested_by_name}: {v.status}
              {v.name_at_bank ? ` · ${v.name_at_bank} (${Math.round(Number(v.name_match_score ?? 0) * 100)}% match)` : ""} · ref{" "}
              {v.provider_ref}
            </Caption1>
          ))}
          {isOpen && data.can_decide_bank && (
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
              <Field label="How was it verified?">
                <Dropdown value={method.replace("_", " ")} selectedOptions={[method]} onOptionSelect={(_, d) => setMethod(d.optionValue ?? method)}>
                  <Option value="bank_verification">bank verification</Option>
                  <Option value="phone_callback">phone callback</Option>
                  <Option value="vendor_portal">vendor portal</Option>
                  <Option value="other">other</Option>
                </Dropdown>
              </Field>
              <Field label="Note (who you spoke to, which number)" style={{ flex: 1 }}>
                <Input value={note} onChange={(_, d) => setNote(d.value)} />
              </Field>
              <Button appearance="primary" onClick={() => act(`${base}/bank-decision`, { decision: "genuine", method, note })}>
                Genuine: lift hold
              </Button>
              <Button onClick={() => act(`${base}/bank-decision`, { decision: "fraud", note })}>Fraud: reject invoice</Button>
            </div>
          )}
          {isOpen && !data.can_decide_bank && <Caption1>Only the vendor master team can decide on a bank change.</Caption1>}
        </Card>
      )}

      {data.hint && isOpen && (
        <MessageBar intent="warning">
          <MessageBarBody>{data.hint}</MessageBarBody>
        </MessageBar>
      )}

      {isOpen && data.can_act && (data.posting_actions ?? []).length > 0 && (
        <Card>
          <Subtitle2>Posting to BC failed</Subtitle2>
          <Caption1>Fix the cause in BC (see the error above), then send it again. It can never be posted twice.</Caption1>
          <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
            <Field label="Note" style={{ flex: 1 }}>
              <Input value={note} onChange={(_, d) => setNote(d.value)} />
            </Field>
            <Button appearance="primary" onClick={() => act(`${base}/retry-posting`, { note })}>
              Retry posting
            </Button>
          </div>
        </Card>
      )}

      {data.variances.length > 0 && (
        <Card>
          <Subtitle2>Differences</Subtitle2>
          <Table size="small" aria-label="Differences">
            <TableHeader>
              <TableRow>
                <TableHeaderCell>Line</TableHeaderCell>
                <TableHeaderCell>Expected (PO / received)</TableHeaderCell>
                <TableHeaderCell>Billed</TableHeaderCell>
                <TableHeaderCell>Difference (₹)</TableHeaderCell>
                <TableHeaderCell>Debit note incl. GST (₹)</TableHeaderCell>
                <TableHeaderCell>Decision</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.variances.map((v, i) => (
                <TableRow key={i}>
                  <TableCell>
                    {v.line_no} · {v.description}
                  </TableCell>
                  <TableCell>{v.expected_value !== null ? Number(v.expected_value) : "—"}</TableCell>
                  <TableCell>{v.actual_value !== null ? Number(v.actual_value) : "—"}</TableCell>
                  <TableCell>
                    {formatMoney(v.variance_amount)}
                    {v.variance_pct ? ` (${Number(v.variance_pct)}%)` : ""}
                  </TableCell>
                  <TableCell>
                    {formatMoney(v.debit_note_total)} <Caption1>(GST {v.gst_rate ? Number(v.gst_rate) : 0}%)</Caption1>
                  </TableCell>
                  <TableCell>{v.resolution.replace("_", " ")}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {isOpen && data.can_act && (data.variance_actions ?? []).length > 0 && (
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
              <Field label="Note" style={{ flex: 1 }}>
                <Input value={note} onChange={(_, d) => setNote(d.value)} />
              </Field>
              {(data.variance_actions ?? []).map((a) => (
                <Button key={a} appearance={a === "debit_note" ? "primary" : "secondary"} onClick={() => act(`${base}/variance-decision`, { decision: a, note })}>
                  {ACTION_LABEL[a] ?? a}
                </Button>
              ))}
            </div>
          )}
          <Caption1>
            Accept: pay as billed (update the PO in BC). Debit note: recover the difference (the debit note is created in the approval step). Wait
            for receipt: matched again automatically after the BC sync that brings the goods.
          </Caption1>
        </Card>
      )}

      {isOpen && data.can_act && !["duplicate", "bank_change", "posting_failed"].includes(e.exception_type) && (
        <Card>
          {(() => {
            const reasons = data.reasons ?? [];
            const chosen = reasons.find((r) => r.code === reason);
            const canResolve = !!chosen && chosen.close_as !== "waived";
            const canWaive = !!chosen && chosen.close_as !== "resolved";
            const noteMissing = !!chosen && chosen.note_required && !note.trim();
            return (
              <>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Field label="Reason (required to close)" style={{ minWidth: 340 }}>
                    <Dropdown
                      placeholder="Choose the reason"
                      value={chosen?.label ?? ""}
                      selectedOptions={reason ? [reason] : []}
                      onOptionSelect={(_, d) => setReason(d.optionValue ?? "")}
                    >
                      {reasons.map((r) => (
                        <Option key={r.code} value={r.code} text={r.label}>
                          {r.label}
                          {r.team_label ? ` · ${r.team_label}` : ""}
                          {r.close_as ? ` · ${r.close_as === "resolved" ? "resolves" : "waives"}` : ""}
                        </Option>
                      ))}
                    </Dropdown>
                  </Field>
                  <Field label={chosen?.note_required ? "Note (required for this reason)" : "Note (required to reject)"} style={{ flex: 1 }}>
                    <Input value={note} onChange={(_, d) => setNote(d.value)} />
                  </Field>
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <Button appearance="primary" disabled={!canResolve || noteMissing} onClick={() => act(`${base}/resolve`, { note, reason_code: reason })}>
                    Resolved (check again)
                  </Button>
                  <Button disabled={!canWaive || noteMissing} onClick={() => act(`${base}/waive`, { note, reason_code: reason })}>
                    Waive (accept as is)
                  </Button>
                  <Button onClick={() => act(`${base}/reject-invoice`, { note })}>Reject invoice</Button>
                </div>
              </>
            );
          })()}
          <Caption1>
            To correct the invoice data, ask the AP manager to send it back to review: after resubmitting, fixed problems close by
            themselves.
          </Caption1>
        </Card>
      )}

      {isOpen && data.can_act && (data.teams ?? []).length > 0 && (
        <Card>
          <Caption1>Pass it on: to another team, or to one person (the deadline stays).</Caption1>
          <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
            <Field label="Team">
              <Dropdown
                placeholder="Team"
                value={(data.teams ?? []).find((t) => t.role === team)?.label ?? ""}
                selectedOptions={team ? [team] : []}
                onOptionSelect={(_, d) => {
                  setTeam(d.optionValue ?? "");
                  setPerson("");
                }}
              >
                {(data.teams ?? []).map((t) => (
                  <Option key={t.role} value={t.role}>
                    {t.label}
                  </Option>
                ))}
              </Dropdown>
            </Field>
            <Field label="Person (optional)">
              <Dropdown
                placeholder="Anyone in the team"
                value={(data.members ?? []).find((m) => m.id === person)?.name ?? ""}
                selectedOptions={person ? [person] : []}
                onOptionSelect={(_, d) => setPerson(d.optionValue === "any" ? "" : d.optionValue ?? "")}
              >
                <Option value="any">Anyone in the team</Option>
                {(data.members ?? [])
                  .filter((m) => team && (m.roles.includes(team) || m.roles.includes("admin")))
                  .map((m) => (
                    <Option key={m.id} value={m.id}>
                      {m.name}
                    </Option>
                  ))}
              </Dropdown>
            </Field>
            <Field label="Why" style={{ flex: 1 }}>
              <Input value={passNote} onChange={(_, d) => setPassNote(d.value)} />
            </Field>
            <Button disabled={!team} onClick={() => act(`${base}/reassign`, { role: team, user_id: person || null, note: passNote })}>
              Pass on
            </Button>
          </div>
        </Card>
      )}

      {(data.history ?? []).length > 0 && (
        <>
          <Subtitle2>Who held it</Subtitle2>
          {(data.history ?? []).map((h, i) => (
            <Caption1 key={i}>
              {formatDateTime(h.from_at)} · <b>{h.team_label ?? h.assigned_role ?? "—"}</b>
              {h.user_name ? ` · ${h.user_name}` : ""} · {h.hours} h{h.by_name ? ` · by ${h.by_name}` : ""}
              {h.note ? `: ${h.note}` : ""}
            </Caption1>
          ))}
        </>
      )}

      <Subtitle2>Check results</Subtitle2>
      {data.results
        .filter((r) => r.outcome !== "pass")
        .map((r, i) => (
          <Caption1 key={i}>
            <b>{r.outcome}</b> · {r.message}
          </Caption1>
        ))}

      <Subtitle2>Comments</Subtitle2>
      {data.comments.map((c, i) => (
        <Caption1 key={i}>
          <b>{c.author}</b> · {formatDateTime(c.created_at)}: {c.body}
        </Caption1>
      ))}
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
        <Textarea style={{ flex: 1 }} value={comment} onChange={(_, d) => setComment(d.value)} placeholder="Add a comment" />
        <Button
          onClick={() => {
            postJson(`${base}/comments`, { body: comment })
              .then(() => setComment(""))
              .catch((err: ApiError) => setError(err.message))
              .finally(load);
          }}
        >
          Add
        </Button>
      </div>
    </div>
  );
}
