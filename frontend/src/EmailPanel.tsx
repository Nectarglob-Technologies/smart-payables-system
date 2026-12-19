// Invoices by email: what arrived in the invoice mailbox, and what became of each attachment.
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

interface Attachment {
  file_name: string;
  content_type: string | null;
  size_bytes: number | null;
  outcome: "accepted" | "duplicate" | "ignored" | "refused" | "failed";
  reason: string | null;
  invoice_id: string | null;
  invoice_no: string | null;
  invoice_status: string | null;
}

interface Email {
  id: string;
  sender_email: string | null;
  sender_name: string | null;
  subject: string | null;
  received_at: string | null;
  status: "processing" | "processed" | "rejected" | "failed";
  reason: string | null;
  sender_known: boolean;
  sender_vendor: string | null;
  moved_to: string | null;
  attachments: Attachment[];
}

interface Inbox {
  provider: "none" | "fake" | "graph";
  mailbox: string;
  allowed_types: string[];
  messages: Email[];
}

const STATUS: Record<string, "success" | "warning" | "danger" | "informative"> = {
  processed: "success",
  rejected: "warning",
  failed: "danger",
  processing: "informative",
};
const OUTCOME: Record<string, "success" | "warning" | "danger" | "informative" | "subtle"> = {
  accepted: "success",
  duplicate: "informative",
  ignored: "subtle",
  refused: "warning",
  failed: "danger",
};

function size(bytes: number | null): string {
  if (!bytes) return "";
  return bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
}

export default function EmailPanel({ me }: { me: Me | null }) {
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canPoll = hasRole(me, "ap_manager", "ap_clerk", "admin");

  const load = useCallback(() => {
    getJson<Inbox>("/api/v1/email/messages")
      .then((i) => {
        setInbox(i);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const pollNow = () =>
    postJson<{ queued: boolean; message: string }>("/api/v1/email/poll")
      .then((r) => {
        setMessage(r.message);
        setTimeout(load, 4000);
      })
      .catch((e: ApiError) => setError(e.message));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Subtitle2>Invoices by email</Subtitle2>
        {inbox && (
          <Caption1>
            {inbox.provider === "none"
              ? "Off (MAIL_PROVIDER=none in backend\\.env)"
              : `${inbox.mailbox} · checked every 5 minutes · accepted: ${inbox.allowed_types.map((t) => t.toUpperCase()).join(", ")}`}
          </Caption1>
        )}
        <div style={{ flex: 1 }} />
        {canPoll && inbox?.provider !== "none" && (
          <Button appearance="primary" onClick={pollNow}>
            Check mailbox now
          </Button>
        )}
        <Button onClick={load}>Refresh</Button>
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
      <Table size="small" aria-label="Emails">
        <TableHeader>
          <TableRow>
            <TableHeaderCell style={{ width: 150 }}>Received</TableHeaderCell>
            <TableHeaderCell style={{ width: 260 }}>From</TableHeaderCell>
            <TableHeaderCell>Subject and files</TableHeaderCell>
            <TableHeaderCell style={{ width: 130 }}>Result</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {inbox?.messages.length === 0 && (
            <TableRow>
              <TableCell colSpan={4}>No emails yet.</TableCell>
            </TableRow>
          )}
          {inbox?.messages.map((m) => (
            <TableRow key={m.id} style={{ verticalAlign: "top" }}>
              <TableCell>{formatDateTime(m.received_at)}</TableCell>
              <TableCell>
                <div>{m.sender_name ? `${m.sender_name} <${m.sender_email}>` : m.sender_email}</div>
                {m.sender_known ? (
                  <Caption1>{m.sender_vendor ? `Vendor: ${m.sender_vendor}` : "A vendor's email domain"}</Caption1>
                ) : (
                  <Badge color="warning" appearance="tint" size="small">
                    unknown sender
                  </Badge>
                )}
              </TableCell>
              <TableCell>
                <div style={{ fontWeight: 600 }}>{m.subject || "(no subject)"}</div>
                {m.attachments.map((a, i) => (
                  <div key={i} style={{ display: "flex", gap: 6, alignItems: "baseline", flexWrap: "wrap" }}>
                    <Badge color={OUTCOME[a.outcome] === "subtle" ? "informative" : OUTCOME[a.outcome]} appearance={a.outcome === "ignored" ? "outline" : "tint"} size="small">
                      {a.outcome}
                    </Badge>
                    <span>{a.file_name}</span>
                    <Caption1>{size(a.size_bytes)}</Caption1>
                    {a.invoice_no && (
                      <Caption1>
                        → invoice {a.invoice_no} ({a.invoice_status?.replace(/_/g, " ")})
                      </Caption1>
                    )}
                    {!a.invoice_no && a.outcome === "accepted" && <Caption1>→ being read</Caption1>}
                    {a.reason && <Caption1>{a.reason}</Caption1>}
                  </div>
                ))}
              </TableCell>
              <TableCell>
                <Badge color={STATUS[m.status]}>{m.status}</Badge>
                {m.moved_to ? <Caption1> → folder {m.moved_to}</Caption1> : <Caption1> (still in the inbox)</Caption1>}
                {m.status !== "processed" && m.reason && <div><Caption1>{m.reason}</Caption1></div>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Caption1>
        Accepted files become invoices on the Invoices tab, reviewed as usual. Emails are moved out of the inbox into
        Processed, Rejected or Failed, and are never read twice.
      </Caption1>
    </div>
  );
}
