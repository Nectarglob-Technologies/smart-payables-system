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
} from "@fluentui/react-components";
import { ApiError, formatDateTime, getJson, hasRole, Me, postJson } from "./api";

interface Job {
  id: string;
  job_type: string;
  status: string;
  attempts: number;
  max_attempts: number;
  run_after: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  result: unknown;
}

interface Schedule {
  name: string;
  job_type: string;
  interval_seconds: number;
  enabled: boolean;
  next_run_at: string;
  last_run_at: string | null;
}

const STATUS_COLOR: Record<string, "success" | "warning" | "danger" | "informative"> = {
  succeeded: "success",
  queued: "warning",
  failed: "danger",
  running: "informative",
};

export default function JobsPanel({ me }: { me: Me | null }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isAdmin = hasRole(me, "admin");

  const load = useCallback(() => {
    Promise.all([getJson<Job[]>("/api/v1/jobs"), getJson<Schedule[]>("/api/v1/jobs/schedules")])
      .then(([j, s]) => {
        setJobs(j);
        setSchedules(s);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000); // the worker changes jobs in the background
    return () => window.clearInterval(timer);
  }, [load]);

  const post = (url: string) => {
    postJson<{ message: string }>(url)
      .then((r) => setMessage(r.message))
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  const waiting = jobs.some((j) => j.status === "queued" && new Date(j.run_after) < new Date(Date.now() - 15000));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {message && (
        <MessageBar intent="info">
          <MessageBarBody>{message}</MessageBarBody>
        </MessageBar>
      )}
      {waiting && (
        <MessageBar intent="warning">
          <MessageBarBody>Jobs are waiting: is scripts\run_worker.ps1 running?</MessageBarBody>
        </MessageBar>
      )}

      <div style={{ display: "flex", gap: 12 }}>
        <Button onClick={() => post("/api/v1/bc/sync-job")} disabled={!hasRole(me, "ap_manager")}>
          BC sync in background
        </Button>
        {isAdmin && <Button onClick={() => post("/api/v1/jobs/test?kind=echo")}>Run test job</Button>}
        {isAdmin && <Button onClick={() => post("/api/v1/jobs/test?kind=fail")}>Run failing test job</Button>}
      </div>

      <Subtitle2>Repeating jobs</Subtitle2>
      <Table size="small" aria-label="Schedules">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Name</TableHeaderCell>
            <TableHeaderCell>Job</TableHeaderCell>
            <TableHeaderCell>Every</TableHeaderCell>
            <TableHeaderCell>Next run</TableHeaderCell>
            <TableHeaderCell>Last run</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {schedules.map((s) => (
            <TableRow key={s.name}>
              <TableCell>{s.name}</TableCell>
              <TableCell>{s.job_type}</TableCell>
              <TableCell>{s.enabled ? `${Math.round(s.interval_seconds / 60)} min` : "off"}</TableCell>
              <TableCell>{s.enabled ? formatDateTime(s.next_run_at) : "—"}</TableCell>
              <TableCell>{formatDateTime(s.last_run_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Subtitle2>Recent jobs</Subtitle2>
      <Table size="small" aria-label="Jobs">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Created</TableHeaderCell>
            <TableHeaderCell>Job</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
            <TableHeaderCell>Attempts</TableHeaderCell>
            <TableHeaderCell>Finished</TableHeaderCell>
            <TableHeaderCell>Result / error</TableHeaderCell>
            <TableHeaderCell />
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((j) => (
            <TableRow key={j.id}>
              <TableCell>{formatDateTime(j.created_at)}</TableCell>
              <TableCell>{j.job_type}</TableCell>
              <TableCell>
                <Badge color={STATUS_COLOR[j.status] ?? "informative"}>{j.status}</Badge>
              </TableCell>
              <TableCell>
                {j.attempts}/{j.max_attempts}
              </TableCell>
              <TableCell>{formatDateTime(j.finished_at)}</TableCell>
              <TableCell>
                <Caption1>{j.last_error ?? (j.result ? JSON.stringify(j.result) : "")}</Caption1>
              </TableCell>
              <TableCell>
                {isAdmin && j.status === "failed" && (
                  <Button size="small" onClick={() => post(`/api/v1/jobs/${j.id}/retry`)}>
                    Retry
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
