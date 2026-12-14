import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Card,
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
  ToggleButton,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatDateTime, formatMoney, getJson, Me, openFile, postJson } from "./api";
import InvoiceReview from "./InvoiceReview";

interface Row {
  id: string;
  subject_type: "invoice" | "debit_note";
  subject_id: string;
  amount: string;
  status: string;
  requested_at: string;
  completed_at: string | null;
  approver_role: string | null;
  due_at: string | null;
  step_decision: string | null;
  acted_by_name: string | null;
  invoice_no: string | null;
  vendor_name: string | null;
  debit_note_no: string | null;
}

type Scope = "mine" | "pending" | "done";

function overdue(r: { due_at: string | null; status: string }): boolean {
  return r.status === "pending" && !!r.due_at && new Date(r.due_at) < new Date();
}

export default function ApprovalsPanel({ me }: { me: Me | null }) {
  const [scope, setScope] = useState<Scope>("mine");
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(() => {
    getJson<Row[]>(`/api/v1/approvals?scope=${scope}`)
      .then((r) => {
        setRows(r);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [scope]);
  useEffect(load, [load]);

  if (openId) {
    return (
      <ApprovalDetail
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
            ["mine", "My approvals"],
            ["pending", "All waiting"],
            ["done", "Decided"],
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
      <Table size="small" aria-label="Approvals">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Due</TableHeaderCell>
            <TableHeaderCell>What</TableHeaderCell>
            <TableHeaderCell>Vendor</TableHeaderCell>
            <TableHeaderCell>Amount (₹)</TableHeaderCell>
            <TableHeaderCell>Approver</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.id} onClick={() => setOpenId(r.id)} style={{ cursor: "pointer" }}>
              <TableCell>
                <span style={{ color: overdue(r) ? "#d13438" : undefined, fontWeight: overdue(r) ? 700 : undefined }}>
                  {r.status === "pending" ? formatDateTime(r.due_at) : formatDateTime(r.completed_at)}
                  {overdue(r) ? " (overdue)" : ""}
                </span>
              </TableCell>
              <TableCell>{r.subject_type === "invoice" ? `Invoice ${r.invoice_no ?? ""}` : `Debit note ${r.debit_note_no} (invoice ${r.invoice_no})`}</TableCell>
              <TableCell>{r.vendor_name}</TableCell>
              <TableCell style={{ textAlign: "right" }}>{formatMoney(r.amount)}</TableCell>
              <TableCell>{r.approver_role === "auto" ? "automatic" : r.approver_role}</TableCell>
              <TableCell>
                <Badge color={r.status === "pending" ? "warning" : r.status === "approved" ? "success" : "subtle"}>{r.status}</Badge>
                {r.acted_by_name ? ` · ${r.acted_by_name}` : ""}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length === 0 && <Caption1>{scope === "mine" ? "Nothing waiting for you." : "Nothing here."}</Caption1>}
    </div>
  );
}

interface InvoiceDetail {
  id: string;
  status: string;
  filename: string;
  header: Record<string, string | null>;
  vendor: { vendor_no: string; name: string } | null;
  matching: { run: { status: string } | null; variances: { line_no: number | null; variance_type: string; variance_amount: string; within_tolerance: boolean; resolution: string }[] } | null;
  validation: { outcome: string | null; results: { outcome: string; message: string }[] } | null;
  exceptions: { exception_type: string; status: string; summary: string; resolution_code: string | null; resolution_note: string | null }[];
  debit_notes: { id: string; debit_note_no: string; total_amount: string; status: string }[];
  net_payable: string;
}

interface DebitNoteDetail {
  id: string;
  debit_note_no: string;
  debit_note_date: string;
  reason_summary: string;
  vendor_name: string;
  invoice_no: string;
  taxable_amount: string;
  cgst_amount: string;
  sgst_amount: string;
  igst_amount: string;
  total_amount: string;
  created_by_name: string | null;
  lines: { line_no: number; description: string; taxable_amount: string; gst_rate: string; line_total: string }[];
}

interface Data {
  request: Row & { rule_set_id: string | null };
  steps: { approver_role: string | null; decision: string; comment: string | null; decided_at: string | null; acted_by_name: string | null; due_at: string | null }[];
  can_decide: boolean;
  blocked_reason: string | null;
  invoice: InvoiceDetail | null;
  debit_note: DebitNoteDetail | null;
}

function ApprovalDetail({ id, me, onClose }: { id: string; me: Me | null; onClose: () => void }) {
  const [data, setData] = useState<Data | null>(null);
  const [comment, setComment] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showInvoice, setShowInvoice] = useState(false);

  const load = useCallback(() => {
    getJson<Data>(`/api/v1/approvals/${id}`)
      .then(setData)
      .catch((e: ApiError) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);

  const decide = (decision: "approve" | "reject" | "send_back") => {
    postJson<{ message: string }>(`/api/v1/approvals/${id}/decide`, { decision, comment })
      .then((r) => {
        setMessage(r.message);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  if (!data) return error ? <Caption1>{error}</Caption1> : <Caption1>Loading…</Caption1>;
  if (showInvoice && data.invoice) return <InvoiceReview invoiceId={data.invoice.id} me={me} onClose={() => setShowInvoice(false)} />;
  const r = data.request;
  const inv = data.invoice;
  const dn = data.debit_note;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, maxWidth: 1000 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <Button onClick={onClose}>← Back</Button>
        <Subtitle1>{r.subject_type === "invoice" ? `Invoice ${inv?.header.invoice_no ?? ""}` : `Debit note ${dn?.debit_note_no ?? ""}`}</Subtitle1>
        <Badge>{r.status}</Badge>
        <Caption1>₹ {formatMoney(r.amount)}</Caption1>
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
      {data.blocked_reason && (
        <MessageBar intent="warning">
          <MessageBarBody>{data.blocked_reason}</MessageBarBody>
        </MessageBar>
      )}

      {inv && (
        <Card>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "center" }}>
            <div>
              <Caption1>Vendor</Caption1>
              <div>{inv.vendor ? `${inv.vendor.name} (${inv.vendor.vendor_no})` : inv.header.vendor_name}</div>
            </div>
            <div>
              <Caption1>Invoice</Caption1>
              <div>
                {inv.header.invoice_no} · {formatDate(inv.header.invoice_date)} · PO {inv.header.po_reference ?? "—"}
              </div>
            </div>
            <div>
              <Caption1>Total / net payable</Caption1>
              <div>
                ₹ {formatMoney(inv.header.grand_total)} / ₹ {formatMoney(inv.net_payable)}
              </div>
            </div>
            <div>
              <Caption1>Match</Caption1>
              <div>{inv.matching?.run?.status.replace("_", " ") ?? "—"}</div>
            </div>
            <Button onClick={() => setShowInvoice(true)}>Open invoice and PDF</Button>
          </div>
          {inv.matching?.variances.map((v, i) => (
            <Caption1 key={i}>
              Difference line {v.line_no}: {v.variance_type.replace("_", " ")} ₹{formatMoney(v.variance_amount)} ·{" "}
              {v.within_tolerance ? "within tolerance" : v.resolution.replace("_", " ")}
            </Caption1>
          ))}
          {inv.exceptions
            .filter((e) => e.resolution_code !== "auto_cleared")
            .map((e, i) => (
              <Caption1 key={i}>
                Exception {e.exception_type.replace("_", " ")}: {e.status}
                {e.resolution_code ? ` (${e.resolution_code.replace(/_/g, " ")}${e.resolution_note ? `: ${e.resolution_note}` : ""})` : ""}
              </Caption1>
            ))}
          {inv.validation?.results
            .filter((x) => x.outcome === "warn")
            .map((x, i) => (
              <Caption1 key={i}>Warning: {x.message}</Caption1>
            ))}
          {inv.debit_notes.map((d) => (
            <Caption1 key={d.id}>
              Debit note {d.debit_note_no}: ₹{formatMoney(d.total_amount)} ({d.status.replace(/_/g, " ")})
            </Caption1>
          ))}
        </Card>
      )}

      {dn && (
        <Card>
          <Caption1>
            {dn.vendor_name} · against invoice {dn.invoice_no} · decided by {dn.created_by_name ?? "—"}
          </Caption1>
          <Caption1>{dn.reason_summary}</Caption1>
          <Table size="small" aria-label="Debit note lines">
            <TableHeader>
              <TableRow>
                <TableHeaderCell>#</TableHeaderCell>
                <TableHeaderCell>Description</TableHeaderCell>
                <TableHeaderCell>Taxable (₹)</TableHeaderCell>
                <TableHeaderCell>GST</TableHeaderCell>
                <TableHeaderCell>Total (₹)</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {dn.lines.map((l) => (
                <TableRow key={l.line_no}>
                  <TableCell>{l.line_no}</TableCell>
                  <TableCell>{l.description}</TableCell>
                  <TableCell>{formatMoney(l.taxable_amount)}</TableCell>
                  <TableCell>{Number(l.gst_rate)}%</TableCell>
                  <TableCell>{formatMoney(l.line_total)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Caption1>
            <b>Total ₹{formatMoney(dn.total_amount)}</b>{" "}
            <Button size="small" appearance="transparent" onClick={() => openFile(`/api/v1/debit-notes/${dn.id}/pdf`)}>
              Open PDF
            </Button>
          </Caption1>
        </Card>
      )}

      <Subtitle2>Steps</Subtitle2>
      {data.steps.map((st, i) => (
        <Caption1 key={i}>
          {st.approver_role === "auto" ? "Automatic" : st.approver_role}: {st.decision}
          {st.acted_by_name ? ` by ${st.acted_by_name}` : ""}
          {st.decided_at ? ` on ${formatDateTime(st.decided_at)}` : st.due_at ? ` · due ${formatDateTime(st.due_at)}` : ""}
          {st.comment ? ` — "${st.comment}"` : ""}
        </Caption1>
      ))}

      {data.can_decide && (
        <Card>
          <Field label="Comment (required to reject or send back)">
            <Input value={comment} onChange={(_, d) => setComment(d.value)} />
          </Field>
          <div style={{ display: "flex", gap: 8 }}>
            <Button appearance="primary" onClick={() => decide("approve")}>
              Approve
            </Button>
            <Button onClick={() => decide("reject")}>Reject</Button>
            {r.subject_type === "invoice" && <Button onClick={() => decide("send_back")}>Send back to AP</Button>}
          </div>
          <Caption1>Approving an invoice posts it to BC straight away.</Caption1>
        </Card>
      )}
    </div>
  );
}
