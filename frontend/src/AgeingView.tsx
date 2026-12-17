// B3: exception ageing. Open problems by age and team (overdue first), how long each team held
// them; closed ones (last 90 days) also by reason. CSV download for Excel.
import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  MessageBar,
  MessageBarBody,
  Subtitle2,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  ToggleButton,
} from "@fluentui/react-components";
import { ApiError, formatDateTime, formatMoney, getBlob, getJson } from "./api";

interface AgeRow {
  id: string;
  invoice_no: string | null;
  vendor: string | null;
  grand_total: string | null;
  exception_type: string;
  severity: string;
  team: string | null;
  person: string | null;
  age_days: number;
  bucket: string;
  overdue: boolean;
  sla_due_at: string | null;
  resolved_at: string | null;
  reason: string | null;
  held_hours: Record<string, number>;
  summary: string;
}
interface Group {
  name: string;
  total: number;
  overdue: number;
  [bucket: string]: string | number;
}
interface Report {
  status: "open" | "closed";
  buckets: string[];
  rows: AgeRow[];
  by_team: Group[];
  by_type: Group[];
  by_reason: Group[];
}

function GroupTable({ title, groups, buckets }: { title: string; groups: Group[]; buckets: string[] }) {
  if (groups.length === 0) return null;
  return (
    <div>
      <Subtitle2>{title}</Subtitle2>
      <Table size="extra-small" aria-label={title}>
        <TableHeader>
          <TableRow>
            <TableHeaderCell>{title.replace("By ", "")}</TableHeaderCell>
            {buckets.map((b) => (
              <TableHeaderCell key={b} style={{ width: 90 }}>
                {b}
              </TableHeaderCell>
            ))}
            <TableHeaderCell style={{ width: 70 }}>Total</TableHeaderCell>
            <TableHeaderCell style={{ width: 70 }}>Overdue</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {groups.map((g) => (
            <TableRow key={g.name}>
              <TableCell>{g.name.replace(/_/g, " ")}</TableCell>
              {buckets.map((b) => (
                <TableCell key={b}>{Number(g[b]) || ""}</TableCell>
              ))}
              <TableCell>
                <b>{g.total}</b>
              </TableCell>
              <TableCell style={{ color: g.overdue ? "#d13438" : undefined }}>{g.overdue || ""}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default function AgeingView({ onOpen }: { onOpen: (id: string) => void }) {
  const [status, setStatus] = useState<"open" | "closed">("open");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getJson<Report>(`/api/v1/exceptions-ageing?status=${status}&days=90`)
      .then((r) => {
        setReport(r);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [status]);
  useEffect(load, [load]);

  const download = () =>
    getBlob(`/api/v1/exceptions-ageing.csv?status=${status}&days=90`)
      .then((blob) => {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `exception-ageing-${status}.csv`;
        a.click();
        URL.revokeObjectURL(a.href);
      })
      .catch((e: ApiError) => setError(e.message));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <ToggleButton size="small" checked={status === "open"} onClick={() => setStatus("open")}>
          Open now
        </ToggleButton>
        <ToggleButton size="small" checked={status === "closed"} onClick={() => setStatus("closed")}>
          Closed (last 90 days)
        </ToggleButton>
        <Button size="small" appearance="subtle" onClick={load}>
          Refresh
        </Button>
        <Button size="small" onClick={download}>
          Download CSV
        </Button>
      </div>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {report && (
        <>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "flex-start" }}>
            <GroupTable title="By team" groups={report.by_team} buckets={report.buckets} />
            <GroupTable title="By type" groups={report.by_type} buckets={report.buckets} />
            <GroupTable title="By reason" groups={report.by_reason} buckets={report.buckets} />
          </div>
          <Subtitle2>{report.status === "open" ? "Open exceptions, overdue first" : "Closed exceptions"}</Subtitle2>
          <Table size="small" aria-label="Exception ageing">
            <TableHeader>
              <TableRow>
                <TableHeaderCell style={{ width: 80 }}>Age</TableHeaderCell>
                <TableHeaderCell>Type</TableHeaderCell>
                <TableHeaderCell>Invoice</TableHeaderCell>
                <TableHeaderCell>Vendor</TableHeaderCell>
                <TableHeaderCell style={{ width: 110 }}>Total (₹)</TableHeaderCell>
                <TableHeaderCell>Team · person</TableHeaderCell>
                <TableHeaderCell>{report.status === "open" ? "Deadline" : "Reason"}</TableHeaderCell>
                <TableHeaderCell>Time per team</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {report.rows.map((r) => (
                <TableRow key={r.id} onClick={() => onOpen(r.id)} style={{ cursor: "pointer" }}>
                  <TableCell>
                    {r.age_days} d {r.overdue && <Badge color="danger">overdue</Badge>}
                  </TableCell>
                  <TableCell>{r.exception_type.replace(/_/g, " ")}</TableCell>
                  <TableCell>{r.invoice_no ?? "—"}</TableCell>
                  <TableCell>{r.vendor ?? "—"}</TableCell>
                  <TableCell style={{ textAlign: "right" }}>{formatMoney(r.grand_total)}</TableCell>
                  <TableCell>
                    {r.team ?? "—"}
                    {r.person ? ` · ${r.person}` : ""}
                  </TableCell>
                  <TableCell>{report.status === "open" ? formatDateTime(r.sla_due_at) : r.reason ?? "—"}</TableCell>
                  <TableCell>
                    <Caption1>
                      {Object.entries(r.held_hours)
                        .map(([team, hours]) => `${team} ${hours} h`)
                        .join(" · ")}
                    </Caption1>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {report.rows.length === 0 && <Caption1>Nothing here.</Caption1>}
        </>
      )}
    </div>
  );
}
