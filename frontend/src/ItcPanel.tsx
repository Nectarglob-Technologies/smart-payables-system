import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Card,
  Dropdown,
  Input,
  MessageBar,
  MessageBarBody,
  Option,
  Subtitle2,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatMoney, getJson, hasRole, Me, postJson } from "./api";

// ITC reconciliation (A8): our invoices against the GSTR-2B. The tax team decides on problems.

interface Registration {
  id: string;
  gstin: string;
  state_code: string;
  is_default: boolean;
}
interface ReturnRow {
  return_period: string;
  registration_id: string;
  gstin: string;
  generated_on: string | null;
  entry_count: number | null;
  status: string;
  downloaded_at: string;
}
interface Overview {
  registrations: Registration[];
  returns: ReturnRow[];
  suggested_period: string;
}
interface ResultRow {
  id: string;
  status: string;
  tax_difference: string;
  details: Record<string, unknown> | null;
  ims_suggestion: string | null;
  decision: string | null;
  decision_note: string | null;
  decided_by_name: string | null;
  invoice_id: string | null;
  invoice_no: string | null;
  invoice_date: string | null;
  invoice_status: string | null;
  payment_hold: boolean | null;
  payment_hold_reason: string | null;
  our_tax: string | null;
  document_no: string | null;
  document_type: string | null;
  document_date: string | null;
  entry_tax: string | null;
  vendor_name: string | null;
  gstin: string | null;
  decisions: string[];
}
interface Results {
  return: ReturnRow | null;
  rows: ResultRow[];
  summary: { counts: Record<string, number>; itc_in_2b: string; itc_at_risk: string };
}

const STATUS_COLOR: Record<string, "success" | "warning" | "danger" | "informative" | "subtle"> = {
  matched: "success",
  date_mismatch: "informative",
  amount_mismatch: "danger",
  gstin_mismatch: "warning",
  missing_in_2b: "danger",
  missing_in_books: "warning",
  itc_unavailable: "danger",
};
const STATUS_TEXT: Record<string, string> = {
  matched: "Matched",
  date_mismatch: "Date differs",
  amount_mismatch: "Amount differs",
  gstin_mismatch: "Other GSTIN",
  missing_in_2b: "Not in 2B",
  missing_in_books: "Not in our books",
  itc_unavailable: "ITC not available",
};
const DECISION_TEXT: Record<string, string> = {
  follow_up: "Follow up",
  accept_2b: "Accept 2B",
  not_eligible: "Not eligible",
  linked: "Linked",
  reject_in_ims: "Reject in IMS",
  hold_payment: "Hold payment",
};
const NEEDS_NOTE = ["not_eligible", "reject_in_ims", "linked", "accept_2b"];

function periodLabel(p: string): string {
  return new Date(Number(p.slice(0, 4)), Number(p.slice(4)) - 1, 1).toLocaleDateString("en-IN", {
    month: "short",
    year: "numeric",
  });
}

function lastPeriods(n: number): string[] {
  const out: string[] = [];
  const d = new Date();
  for (let i = 0; i < n; i++) {
    const m = new Date(d.getFullYear(), d.getMonth() - i, 1);
    out.push(`${m.getFullYear()}${String(m.getMonth() + 1).padStart(2, "0")}`);
  }
  return out;
}

export default function ItcPanel({ me }: { me: Me | null }) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [registration, setRegistration] = useState<string>("");
  const [period, setPeriod] = useState<string>("");
  const [results, setResults] = useState<Results | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isTax = hasRole(me, "tax");

  useEffect(() => {
    getJson<Overview>("/api/v1/itc")
      .then((o) => {
        setOverview(o);
        setRegistration((r) => r || o.registrations[0]?.id || "");
        setPeriod((p) => p || o.returns[0]?.return_period || o.suggested_period);
      })
      .catch((e: ApiError) => setError(e.message));
  }, []);

  const load = useCallback(() => {
    if (!registration || !period) return;
    getJson<Results>(`/api/v1/itc/results?registration_id=${registration}&period=${period}`)
      .then(setResults)
      .catch((e: ApiError) => setError(e.message));
  }, [registration, period]);
  useEffect(load, [load]);

  const act = (p: Promise<{ message?: string }>, done?: string) => {
    setBusy(true);
    setError(null);
    p.then((r) => {
      setMessage(r.message ?? done ?? "Done");
      load();
      getJson<Overview>("/api/v1/itc").then(setOverview).catch(() => undefined);
    })
      .catch((e: ApiError) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const fetch2b = () =>
    act(
      postJson<{ counts: Record<string, number> }>("/api/v1/itc/fetch", { registration_id: registration, period }).then(
        (r) => ({
          message:
            "GSTR-2B fetched and reconciled: " +
            Object.entries(r.counts)
              .map(([k, v]) => `${v} ${STATUS_TEXT[k] ?? k}`)
              .join(", "),
        }),
      ),
    );

  const decide = (row: ResultRow, decision: string) => {
    const note = notes[row.id]?.trim() || null;
    if (NEEDS_NOTE.includes(decision) && !note) {
      setError("Write a reason in the note box first");
      return;
    }
    act(postJson(`/api/v1/itc/results/${row.id}/decision`, { decision, note }));
  };

  const periods = Array.from(new Set([...lastPeriods(6), ...(overview?.returns.map((r) => r.return_period) ?? [])])).sort().reverse();
  const regGstin = overview?.registrations.find((r) => r.id === registration)?.gstin ?? "";
  const s = results?.summary;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <Caption1>
        Our invoices compared with the GSTR-2B (what vendors reported in their GSTR-1). The 2B for a month comes on the 14th of
        the next month and is fetched automatically from the 15th. Nothing is put on hold automatically: the tax team decides.
      </Caption1>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {message && (
        <MessageBar intent="success">
          <MessageBarBody>{message}</MessageBarBody>
        </MessageBar>
      )}
      <div style={{ display: "flex", gap: 12, alignItems: "end", flexWrap: "wrap" }}>
        <div>
          <Caption1>Our GSTIN</Caption1>
          <br />
          <Dropdown
            value={regGstin}
            selectedOptions={[registration]}
            onOptionSelect={(_, d) => setRegistration(d.optionValue ?? "")}
          >
            {overview?.registrations.map((r) => (
              <Option key={r.id} value={r.id}>
                {r.gstin}
              </Option>
            ))}
          </Dropdown>
        </div>
        <div>
          <Caption1>Month</Caption1>
          <br />
          <Dropdown value={period ? periodLabel(period) : ""} selectedOptions={[period]} onOptionSelect={(_, d) => setPeriod(d.optionValue ?? "")}>
            {periods.map((p) => (
              <Option key={p} value={p} text={periodLabel(p)}>
                {periodLabel(p)}
                {overview?.returns.some((r) => r.return_period === p && r.registration_id === registration) ? " ✓" : ""}
              </Option>
            ))}
          </Dropdown>
        </div>
        {isTax && (
          <Button appearance="primary" disabled={busy || !registration || !period} onClick={fetch2b}>
            {results?.return ? "Fetch GSTR-2B again" : "Fetch GSTR-2B"}
          </Button>
        )}
        {results?.return && (
          <Caption1>
            2B generated {formatDate(results.return.generated_on)}, {results.return.entry_count} entries, fetched{" "}
            {new Date(results.return.downloaded_at).toLocaleString("en-IN")}
          </Caption1>
        )}
      </div>

      {results && !results.return && results.rows.length === 0 && (
        <Caption1>No GSTR-2B for this GSTIN and month yet{isTax ? ": use Fetch GSTR-2B." : "."}</Caption1>
      )}

      {s && results.rows.length > 0 && (
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
          <Card style={{ minWidth: 160 }}>
            <Caption1>ITC in 2B</Caption1>
            <Subtitle2>₹ {formatMoney(s.itc_in_2b)}</Subtitle2>
          </Card>
          <Card style={{ minWidth: 160 }}>
            <Caption1>ITC at risk</Caption1>
            <Subtitle2 style={{ color: Number(s.itc_at_risk) > 0 ? "#c50f1f" : undefined }}>₹ {formatMoney(s.itc_at_risk)}</Subtitle2>
          </Card>
          {Object.entries(s.counts).map(([k, v]) => (
            <Card key={k} style={{ minWidth: 120 }}>
              <Caption1>{STATUS_TEXT[k] ?? k}</Caption1>
              <Subtitle2>{v}</Subtitle2>
            </Card>
          ))}
        </div>
      )}

      {results && results.rows.length > 0 && (
        <Table size="small" aria-label="ITC reconciliation">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>Result</TableHeaderCell>
              <TableHeaderCell>Vendor</TableHeaderCell>
              <TableHeaderCell>Our invoice</TableHeaderCell>
              <TableHeaderCell>In 2B</TableHeaderCell>
              <TableHeaderCell>Our tax (₹)</TableHeaderCell>
              <TableHeaderCell>2B tax (₹)</TableHeaderCell>
              <TableHeaderCell>Difference</TableHeaderCell>
              <TableHeaderCell>IMS</TableHeaderCell>
              <TableHeaderCell>Decision</TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {results.rows.map((r) => {
              const ours = r.details?.our_invoice as { invoice_no: string; status: string } | undefined;
              const debitNote = r.details?.debit_note as { debit_note_no: string } | undefined;
              const month = r.details?.invoice_month as string | undefined;
              return (
                <TableRow key={r.id}>
                  <TableCell>
                    <Badge color={STATUS_COLOR[r.status] ?? "informative"}>{STATUS_TEXT[r.status] ?? r.status}</Badge>
                    {r.document_type === "credit_note" && <Caption1> credit note</Caption1>}
                  </TableCell>
                  <TableCell>
                    {r.vendor_name}
                    <br />
                    <Caption1>{r.gstin}</Caption1>
                  </TableCell>
                  <TableCell>
                    {r.invoice_no ?? "—"}
                    {r.invoice_date && <Caption1> {formatDate(r.invoice_date)}</Caption1>}
                    {month && <Caption1> (from {periodLabel(month)})</Caption1>}
                    {r.payment_hold && (
                      <>
                        <br />
                        <Badge color="danger">payment on hold</Badge>
                      </>
                    )}
                    {ours && <Caption1>ours: {ours.invoice_no} is {ours.status.replace(/_/g, " ")}</Caption1>}
                    {debitNote && <Caption1>for debit note {debitNote.debit_note_no}</Caption1>}
                  </TableCell>
                  <TableCell>
                    {r.document_no ?? "—"}
                    {r.document_date && <Caption1> {formatDate(r.document_date)}</Caption1>}
                  </TableCell>
                  <TableCell style={{ textAlign: "right" }}>{formatMoney(r.our_tax)}</TableCell>
                  <TableCell style={{ textAlign: "right" }}>{formatMoney(r.entry_tax)}</TableCell>
                  <TableCell style={{ textAlign: "right" }}>{Number(r.tax_difference) === 0 ? "—" : formatMoney(r.tax_difference)}</TableCell>
                  <TableCell>{r.ims_suggestion ?? "—"}</TableCell>
                  <TableCell>
                    {r.decision && (
                      <Text size={200}>
                        <b>{DECISION_TEXT[r.decision] ?? r.decision}</b>
                        {r.decided_by_name && ` (${r.decided_by_name})`}
                        {r.decision_note && `: ${r.decision_note}`}
                        <br />
                      </Text>
                    )}
                    {isTax && r.decisions.length > 0 && (
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center" }}>
                        <Input
                          size="small"
                          placeholder="Note / reason"
                          value={notes[r.id] ?? ""}
                          onChange={(_, d) => setNotes((n) => ({ ...n, [r.id]: d.value }))}
                        />
                        {r.decisions.map((d) => (
                          <Button key={d} size="small" disabled={busy} onClick={() => decide(r, d)}>
                            {DECISION_TEXT[d] ?? d}
                          </Button>
                        ))}
                      </div>
                    )}
                    {isTax && r.payment_hold && r.payment_hold_reason?.startsWith("ITC: ") && r.invoice_id && (
                      <Button
                        size="small"
                        appearance="subtle"
                        disabled={busy}
                        onClick={() => act(postJson(`/api/v1/invoices/${r.invoice_id}/release-hold`))}
                      >
                        Release hold
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
