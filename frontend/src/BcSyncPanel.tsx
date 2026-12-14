import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Body1,
  Button,
  Caption1,
  Card,
  MessageBar,
  MessageBarBody,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatDateTime, getJson, postJson } from "./api";

interface SyncRun {
  entity: string;
  mode: string;
  status: string;
  records_read: number;
  records_written: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

interface BcStatus {
  mode: string;
  source: string;
  company: string;
  connection_status: string;
  last_success_at: string | null;
  last_error: string | null;
  recent_runs: SyncRun[];
}

interface SyncResult {
  ok: boolean;
  mode: string;
  steps: { step: string; status: string; records_read: number; records_written: number; warnings: string[]; error: string | null }[];
}

const STATUS_COLOR: Record<string, "success" | "warning" | "danger" | "informative"> = {
  succeeded: "success",
  partial: "warning",
  failed: "danger",
  running: "informative",
};

export default function BcSyncPanel() {
  const [status, setStatus] = useState<BcStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SyncResult | null>(null);

  const load = useCallback(() => {
    getJson<BcStatus>("/api/v1/bc/status")
      .then((s) => {
        setStatus(s);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, []);

  useEffect(load, [load]);

  const sync = (mode: "delta" | "full") => {
    setBusy(true);
    setResult(null);
    postJson<SyncResult>(`/api/v1/bc/sync?mode=${mode}`)
      .then(setResult)
      .catch((e: ApiError) => setError(e.message))
      .finally(() => {
        setBusy(false);
        load();
      });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}

      {status && (
        <Card style={{ maxWidth: 640 }}>
          <Body1>
            <b>{status.company}</b> ← {status.source}
          </Body1>
          <Caption1>
            Connection: {status.connection_status} · last successful sync: {formatDateTime(status.last_success_at)}
          </Caption1>
          {status.last_error && <Caption1>Last error: {status.last_error}</Caption1>}
          <div style={{ display: "flex", gap: 12, marginTop: 8 }}>
            <Button appearance="primary" disabled={busy} onClick={() => sync("delta")}>
              Sync now
            </Button>
            <Button disabled={busy} onClick={() => sync("full")}>
              Full sync
            </Button>
            {busy && <Spinner size="tiny" label="Syncing…" />}
          </div>
        </Card>
      )}

      {result && (
        <MessageBar intent={result.ok ? "success" : "error"}>
          <MessageBarBody>
            {result.ok ? "Sync finished." : "Sync failed."}{" "}
            {result.steps
              .flatMap((s) => [...s.warnings, ...(s.error ? [s.error] : [])].map((w) => `${s.step}: ${w}`))
              .join(" · ")}
          </MessageBarBody>
        </MessageBar>
      )}

      {status && (
        <Table size="small" aria-label="Recent sync runs">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>Started</TableHeaderCell>
              <TableHeaderCell>Data</TableHeaderCell>
              <TableHeaderCell>Mode</TableHeaderCell>
              <TableHeaderCell>Status</TableHeaderCell>
              <TableHeaderCell>Read</TableHeaderCell>
              <TableHeaderCell>Written</TableHeaderCell>
              <TableHeaderCell>Notes</TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {status.recent_runs.map((run, index) => (
              <TableRow key={`${run.started_at}-${run.entity}-${index}`}>
                <TableCell>{formatDateTime(run.started_at)}</TableCell>
                <TableCell>{run.entity}</TableCell>
                <TableCell>{run.mode}</TableCell>
                <TableCell>
                  <Badge color={STATUS_COLOR[run.status] ?? "informative"}>{run.status}</Badge>
                </TableCell>
                <TableCell>{run.records_read}</TableCell>
                <TableCell>{run.records_written}</TableCell>
                <TableCell>{run.error ?? ""}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
