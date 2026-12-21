// Email notifications: every email the system sent (or would send), which team it was for,
// where it really went (in testing: the test address), and the email itself.
import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Dialog,
  DialogBody,
  DialogSurface,
  DialogTitle,
  Dropdown,
  MessageBar,
  MessageBarBody,
  Option,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatDateTime, getJson, hasRole, Me, postJson } from "./api";

interface Notification {
  id: string;
  event: string;
  team: string;
  team_name: string;
  intended_to: string[];
  sent_to: string[];
  subject: string;
  status: "queued" | "sent" | "failed" | "skipped";
  reason: string | null;
  attempts: number;
  created_at: string;
  sent_at: string | null;
  invoice_id: string | null;
  invoice_no: string | null;
}

interface Log {
  provider: "none" | "fake" | "graph";
  sender: string;
  test_recipient: string;
  events: string[];
  teams: { role: string; name: string }[];
  notifications: Notification[];
}

const STATUS: Record<string, "success" | "warning" | "danger" | "informative"> = {
  sent: "success",
  queued: "informative",
  skipped: "warning",
  failed: "danger",
};

const EVENTS: Record<string, string> = {
  "exception.opened": "Exception opened",
  "exception.reassigned": "Exception passed on",
  "exception.escalated": "Escalated (overdue)",
  "approval.requested": "Waiting for approval",
  "approval.decided": "Approval decided",
  "invoice.needs_review": "New invoice to review",
  test: "Test email",
};

// The same colour for a team everywhere, so the teams are easy to tell apart.
const TEAM_COLOUR: Record<string, "brand" | "danger" | "important" | "informative" | "severe" | "subtle" | "success" | "warning"> = {
  ap_clerk: "brand",
  ap_manager: "important",
  tax: "severe",
  purchase: "success",
  stores: "warning",
  vendor_master: "informative",
  approver: "danger",
  finance_head: "important",
};

export default function NotificationsPanel({ me }: { me: Me | null }) {
  const [log, setLog] = useState<Log | null>(null);
  const [team, setTeam] = useState("");
  const [status, setStatus] = useState("");
  const [testTeam, setTestTeam] = useState("tax");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null);
  const isManager = hasRole(me, "admin", "ap_manager");

  const load = useCallback(() => {
    const query = new URLSearchParams();
    if (team) query.set("team", team);
    if (status) query.set("status", status);
    getJson<Log>(`/api/v1/notifications?${query.toString()}`)
      .then((l) => {
        setLog(l);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [team, status]);

  useEffect(load, [load]);

  // While something is waiting to go out, refresh every 3 seconds.
  const waiting = log?.notifications.some((n) => n.status === "queued") ?? false;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [waiting, load]);

  const open = (n: Notification) => {
    getJson<{ html: string }>(`/api/v1/notifications/${n.id}/body`)
      .then((b) => setPreview({ subject: n.subject, html: b.html }))
      .catch((e: ApiError) => setError(e.message));
  };

  const act = (url: string, body?: unknown) => {
    postJson<{ message: string }>(url, body)
      .then((r) => {
        setMessage(r.message);
        load();
      })
      .catch((e: ApiError) => setError(e.message));
  };

  const teams = log?.teams ?? [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {log && (
        <MessageBar intent={log.provider === "none" ? "warning" : log.test_recipient ? "info" : "success"}>
          <MessageBarBody>
            {log.provider === "none" && "Emails are off (NOTIFY_PROVIDER=none): the list shows what would have been sent."}
            {log.provider !== "none" && log.test_recipient &&
              `Testing: every email goes to ${log.test_recipient}, marked with the team it is meant for. Sent from ${log.sender || "(no sender set)"}${log.provider === "fake" ? " (fake: saved as .eml files in backend\\mailbox\\Sent)" : ""}.`}
            {log.provider !== "none" && !log.test_recipient &&
              `Live: emails go to the teams, from ${log.sender || "(no sender set)"}.`}
          </MessageBarBody>
        </MessageBar>
      )}

      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <Dropdown
          placeholder="All teams"
          value={team ? teams.find((t) => t.role === team)?.name ?? team : "All teams"}
          selectedOptions={[team]}
          onOptionSelect={(_, d) => setTeam(d.optionValue ?? "")}
        >
          <Option value="">All teams</Option>
          {teams.map((t) => (
            <Option key={t.role} value={t.role}>
              {t.name}
            </Option>
          ))}
        </Dropdown>
        <Dropdown
          placeholder="Any status"
          value={status || "Any status"}
          selectedOptions={[status]}
          onOptionSelect={(_, d) => setStatus(d.optionValue ?? "")}
        >
          <Option value="">Any status</Option>
          <Option value="sent">sent</Option>
          <Option value="queued">queued</Option>
          <Option value="failed">failed</Option>
          <Option value="skipped">skipped</Option>
        </Dropdown>
        <Button onClick={load}>Refresh</Button>
        {isManager && (
          <>
            <span style={{ flex: 1 }} />
            <Dropdown
              value={teams.find((t) => t.role === testTeam)?.name ?? testTeam}
              selectedOptions={[testTeam]}
              onOptionSelect={(_, d) => setTestTeam(d.optionValue ?? "tax")}
            >
              {teams.map((t) => (
                <Option key={t.role} value={t.role}>
                  {t.name}
                </Option>
              ))}
            </Dropdown>
            <Button appearance="primary" onClick={() => act("/api/v1/notifications/test", { team: testTeam })}>
              Send a test email
            </Button>
          </>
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

      <Table size="small" aria-label="Notifications">
        <TableHeader>
          <TableRow>
            <TableHeaderCell style={{ width: 150 }}>When</TableHeaderCell>
            <TableHeaderCell style={{ width: 150 }}>For team</TableHeaderCell>
            <TableHeaderCell style={{ width: 170 }}>Event</TableHeaderCell>
            <TableHeaderCell>Subject</TableHeaderCell>
            <TableHeaderCell style={{ width: 230 }}>Meant for → sent to</TableHeaderCell>
            <TableHeaderCell style={{ width: 170 }}>Status</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {log?.notifications.length === 0 && (
            <TableRow>
              <TableCell colSpan={6}>
                <Caption1>No notifications yet.</Caption1>
              </TableCell>
            </TableRow>
          )}
          {log?.notifications.map((n) => (
            <TableRow key={n.id}>
              <TableCell>{formatDateTime(n.created_at)}</TableCell>
              <TableCell>
                <Badge appearance="tint" color={TEAM_COLOUR[n.team] ?? "subtle"}>
                  {n.team_name}
                </Badge>
              </TableCell>
              <TableCell>{EVENTS[n.event] ?? n.event}</TableCell>
              <TableCell>
                <a href="#" onClick={(e) => { e.preventDefault(); open(n); }}>
                  {n.subject}
                </a>
              </TableCell>
              <TableCell>
                <Caption1>
                  {n.intended_to.join(", ") || "(nobody)"}
                  {n.sent_to.length > 0 && n.sent_to.join(",") !== n.intended_to.join(",") && (
                    <>
                      <br />→ {n.sent_to.join(", ")}
                    </>
                  )}
                </Caption1>
              </TableCell>
              <TableCell>
                <div style={{ display: "flex", flexDirection: "column", gap: 4, alignItems: "flex-start" }}>
                  <Badge appearance="filled" color={STATUS[n.status]}>
                    {n.status}
                  </Badge>
                  {n.reason && <Caption1>{n.reason}</Caption1>}
                  {isManager && (n.status === "failed" || (n.status === "skipped" && log.provider !== "none")) && (
                    <Button size="small" onClick={() => act(`/api/v1/notifications/${n.id}/retry`)}>
                      Send again
                    </Button>
                  )}
                </div>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Dialog open={preview !== null} onOpenChange={(_, d) => !d.open && setPreview(null)}>
        <DialogSurface style={{ maxWidth: 760 }}>
          <DialogBody style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <DialogTitle>{preview?.subject}</DialogTitle>
            {/* The stored email, in a sandboxed frame: no scripts, links open in a new tab. */}
            <iframe
              title="Email"
              sandbox="allow-popups allow-popups-to-escape-sandbox"
              srcDoc={`<base target="_blank">${preview?.html ?? ""}`}
              style={{ width: "100%", height: 460, border: "1px solid #ddd", borderRadius: 4 }}
            />
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <Button onClick={() => setPreview(null)}>Close</Button>
            </div>
          </DialogBody>
        </DialogSurface>
      </Dialog>
    </div>
  );
}
