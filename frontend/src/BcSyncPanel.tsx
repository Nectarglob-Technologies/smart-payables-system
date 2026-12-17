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
  webhooks?: {
    enabled: boolean;
    listener: string | null;
    last_notification_at: string | null;
    checked_at: string | null;
    subscriptions: { entity: string; action: string; expires?: string; error?: string }[];
  } | null;
}

interface QualityCheck {
  code: string;
  severity: "error" | "warning" | "info";
  title: string;
  why: string;
  count: number;
  examples: string[];
}

interface Quality {
  totals: Record<string, number>;
  checks: QualityCheck[];
  errors: number;
  warnings: number;
}

const SEVERITY_COLOR: Record<QualityCheck["severity"], "danger" | "warning" | "informative"> = {
  error: "danger",
  warning: "warning",
  info: "informative",
};

interface PostingCheck {
  code: string;
  title: string;
  ok: boolean;
  detail: string;
  level: "ok" | "info" | "warning" | "error";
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
  const [quality, setQuality] = useState<Quality | null>(null);

  const load = useCallback(() => {
    getJson<BcStatus>("/api/v1/bc/status")
      .then((s) => {
        setStatus(s);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
    getJson<Quality>("/api/v1/bc/quality")
      .then(setQuality)
      .catch(() => setQuality(null));
  }, []);

  useEffect(load, [load]);

  // B6a: is BC ready for us to create purchase invoices?
  const [postingChecks, setPostingChecks] = useState<PostingCheck[] | null>(null);
  const checkPosting = () =>
    getJson<PostingCheck[]>("/api/v1/bc/posting-check")
      .then(setPostingChecks)
      .catch((e: ApiError) => setError(e.message));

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

      {status?.webhooks && (
        <Card style={{ maxWidth: 640 }}>
          <Body1>
            <b>Change notifications from BC</b>{" "}
            <Badge color={status.webhooks.enabled ? "success" : "informative"}>
              {status.webhooks.enabled ? "webhooks on" : "polling only"}
            </Badge>
          </Body1>
          {status.webhooks.enabled ? (
            <>
              <Caption1>
                Listener: {status.webhooks.listener} · last notification:{" "}
                {formatDateTime(status.webhooks.last_notification_at)} · subscriptions checked:{" "}
                {formatDateTime(status.webhooks.checked_at)}
              </Caption1>
              {status.webhooks.subscriptions.map((s) => (
                <Caption1 key={s.entity}>
                  {s.entity}: {s.action}
                  {s.error ? ` (${s.error})` : s.expires ? ` until ${formatDateTime(s.expires)}` : ""}
                </Caption1>
              ))}
            </>
          ) : (
            <Caption1>
              Changes in BC arrive with the regular sync. For changes within a minute, set BC_WEBHOOK_URL
              (docs\bc_realtime.md).
            </Caption1>
          )}
        </Card>
      )}

      <Card style={{ maxWidth: 900 }}>
        <Body1>
          <b>Posting into BC (B6a)</b>
        </Body1>
        <Caption1>Checks that BC is ready for Smart Payables to create purchase invoices. Read only.</Caption1>
        <div>
          <Button size="small" onClick={checkPosting}>
            Check BC setup for posting
          </Button>
        </div>
        {postingChecks?.map((c) => (
          <Caption1 key={c.code}>
            <Badge
              size="small"
              color={c.level === "ok" ? "success" : c.level === "error" ? "danger" : c.level === "warning" ? "warning" : "informative"}
            >
              {c.level === "ok" ? "OK" : c.level}
            </Badge>{" "}
            {c.title}
            {c.level !== "ok" || c.code === "post_mode" ? `: ${c.detail}` : ""}
          </Caption1>
        ))}
      </Card>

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

      {quality && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <Body1>
            <b>Data quality</b> — {quality.totals.vendors} vendors, {quality.totals.items} items,{" "}
            {quality.totals.open_orders} open orders, {quality.totals.receipts} receipts ·{" "}
            <Badge color={quality.errors ? "danger" : "success"}>{quality.errors} errors</Badge>{" "}
            <Badge color={quality.warnings ? "warning" : "success"}>{quality.warnings} warnings</Badge>
          </Body1>
          <Caption1>What in the BC data will stop invoices from matching or being checked. Fix it in BC, then sync.</Caption1>
          {quality.checks
            .filter((c) => c.count > 0)
            .map((c) => (
              <Card key={c.code} style={{ maxWidth: 820 }}>
                <Body1>
                  <Badge color={SEVERITY_COLOR[c.severity]}>{c.severity}</Badge> <b>{c.title}</b>: {c.count}
                </Body1>
                <Caption1>{c.why}</Caption1>
                <Caption1>
                  {c.examples.join(" · ")}
                  {c.count > c.examples.length ? ` … and ${c.count - c.examples.length} more` : ""}
                </Caption1>
              </Card>
            ))}
          {quality.checks.every((c) => c.count === 0) && <Caption1>No problems found.</Caption1>}
        </div>
      )}
    </div>
  );
}
