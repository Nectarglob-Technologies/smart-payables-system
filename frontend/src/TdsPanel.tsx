// B6b: TDS (the tax we deduct when we pay the vendor). Each line's section is suggested by the
// rule table tds_sections; Tax can change it. BC works out the amount when the invoice is
// posted (it knows the vendor's yearly totals and thresholds); this shows what we expect.
import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Dropdown,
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
} from "@fluentui/react-components";
import { ApiError, formatMoney, getJson, hasRole, Me, putJson } from "./api";

interface TdsLine {
  line_no: number;
  description: string | null;
  sac: string | null;
  taxable: string;
  section: string | null;
  rate: string | null;
  nature: string | null;
  source: "rule" | "manual" | null;
}

interface Section {
  section: string;
  nature: string;
  rate: number;
  old_section: string;
}

interface Tds {
  lines: TdsLine[];
  expected: string | null;
  in_bc: string | null;
  payee: string;
  warnings: string[];
  sections: Section[];
}

const NONE = "__none__";

export default function TdsPanel({ invoiceId, status, me }: { invoiceId: string; status: string; me: Me | null }) {
  const [tds, setTds] = useState<Tds | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showLines, setShowLines] = useState(false);
  const canEdit =
    hasRole(me, "tax", "ap_manager") && ["needs_review", "validating", "exception", "pending_approval"].includes(status);

  const load = useCallback(() => {
    getJson<Tds>(`/api/v1/invoices/${invoiceId}/tds`)
      .then(setTds)
      .catch((e: ApiError) => setError(e.message));
  }, [invoiceId]);
  useEffect(load, [load]);

  const change = (lineNo: number, body: { section?: string | null; automatic?: boolean }) =>
    putJson<Tds>(`/api/v1/invoices/${invoiceId}/lines/${lineNo}/tds`, body)
      .then((t) => {
        setTds(t);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));

  if (!tds) return null;
  const any = tds.lines.some((l) => l.section);
  const label = (s: Section) => `${s.section} · ${s.nature} · ${s.rate}% (was ${s.old_section})`;

  return (
    <div style={{ border: "1px solid #c7e0f4", borderRadius: 6, padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
      <Subtitle2>TDS (deducted when we pay)</Subtitle2>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {tds.warnings.map((w, i) => (
        <MessageBar key={i} intent="warning">
          <MessageBarBody>{w}</MessageBarBody>
        </MessageBar>
      ))}
      <Caption1>
        {!any && !showLines && (
          <Button size="small" appearance="transparent" onClick={() => setShowLines(true)} style={{ float: "right" }}>
            {canEdit ? "Set a section…" : "Show lines"}
          </Button>
        )}
        {any
          ? `Expected TDS ₹${formatMoney(tds.expected)}; BC works out the final amount when posting (thresholds, the vendor's yearly total).`
          : "No TDS on this invoice."}
        {tds.in_bc !== null && ` BC deducted ₹${formatMoney(tds.in_bc)}.`}
      </Caption1>
      {(any || showLines) && (
      <Table size="extra-small" aria-label="TDS per line" style={{ tableLayout: "auto" }}>
        <TableHeader>
          <TableRow>
            <TableHeaderCell style={{ width: 48 }}>Line</TableHeaderCell>
            <TableHeaderCell style={{ minWidth: 220 }}>Description</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }}>SAC/HSN</TableHeaderCell>
            <TableHeaderCell style={{ width: 110, textAlign: "right" }}>Taxable (₹)</TableHeaderCell>
            <TableHeaderCell style={{ width: 330 }}>TDS section</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {tds.lines.map((l) => {
            const current = tds.sections.find((s) => s.section === l.section);
            return (
              <TableRow key={l.line_no}>
                <TableCell>{l.line_no}</TableCell>
                <TableCell>{l.description}</TableCell>
                <TableCell>{l.sac ?? "—"}</TableCell>
                <TableCell style={{ textAlign: "right" }}>{formatMoney(l.taxable)}</TableCell>
                <TableCell>
                  {canEdit ? (
                    <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
                      <Dropdown
                        size="small"
                        style={{ minWidth: 240 }}
                        value={current ? label(current) : l.section ?? "No TDS"}
                        selectedOptions={[l.section ?? NONE]}
                        onOptionSelect={(_, d) =>
                          change(l.line_no, { section: d.optionValue === NONE ? null : d.optionValue })
                        }
                      >
                        <Option value={NONE}>No TDS</Option>
                        {tds.sections.map((s) => (
                          <Option key={s.section} value={s.section}>
                            {label(s)}
                          </Option>
                        ))}
                      </Dropdown>
                      {l.source === "manual" && (
                        <Button size="small" title="Back to the rule table's suggestion" onClick={() => change(l.line_no, { automatic: true })}>
                          ↶
                        </Button>
                      )}
                    </div>
                  ) : (
                    <span>{current ? label(current) : l.section ?? "No TDS"}</span>
                  )}
                  {l.source && (
                    <Badge size="small" appearance="outline" color={l.source === "manual" ? "warning" : "informative"} style={{ marginLeft: 4 }}>
                      {l.source === "manual" ? "set by Tax" : "suggested"}
                    </Badge>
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
