import { useCallback, useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";
import {
  Badge,
  Body1,
  Button,
  Caption1,
  Card,
  MessageBar,
  MessageBarBody,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  ToggleButton,
} from "@fluentui/react-components";
import { ApiError, formatDate, formatDateTime, formatMoney, getJson, hasRole, Me, postForm, postJson } from "./api";
import InvoiceReview from "./InvoiceReview";
import { forgetDeepLink, takeDeepLink } from "./deepLink";

interface Row {
  document_id: string;
  original_filename: string;
  received_at: string;
  document_status: string;
  document_type: string;
  invoice_id: string | null;
  invoice_status: string | null;
  invoice_no: string | null;
  invoice_date: string | null;
  grand_total: string | null;
  extraction_confidence: string | null;
  vendor_name: string | null;
  vendor_no: string | null;
  last_error: string | null;
  payment_hold: boolean | null;
  validation_outcome: string | null;
  open_exceptions: number | null;
}

interface UploadResult {
  filename: string;
  outcome: "uploaded" | "duplicate" | "rejected";
  message: string;
}

type Filter = "all" | "review" | "submitted" | "posted" | "problems";
type Color = "success" | "warning" | "danger" | "informative" | "subtle";

// One status for the list, from the document and its invoice.
function statusOf(r: Row): { label: string; color: Color } {
  if (r.document_status === "received" || r.document_status === "extracting") return { label: "Reading…", color: "informative" };
  if (r.document_status === "failed") return { label: "Failed", color: "danger" };
  if (r.document_status === "ignored") return { label: "Not an invoice", color: "subtle" };
  if (!r.invoice_id && r.document_type === "not_an_invoice") return { label: "Not an invoice?", color: "warning" };
  switch (r.invoice_status) {
    case "needs_review":
      return { label: "Needs review", color: "warning" };
    case "duplicate":
      return { label: "Duplicate", color: "danger" };
    case "validating":
      return r.validation_outcome ? { label: "Matching…", color: "informative" } : { label: "Validating…", color: "informative" };
    case "pending_approval":
      return { label: "Waiting for approval", color: "warning" };
    case "approved":
      return { label: "Approved", color: "success" };
    case "posting":
      return (r.open_exceptions ?? 0) > 0 ? { label: "Posting failed", color: "danger" } : { label: "Posting to BC…", color: "informative" };
    case "in_erp": // B6a: created in BC, an accountant posts it there
      return { label: "Created in BC", color: "informative" };
    case "posted":
      return { label: "Posted in BC", color: "success" };
    case "exception":
      return { label: `Exception (${r.open_exceptions ?? 0})`, color: "danger" };
    case "rejected":
      return { label: "Rejected", color: "subtle" };
    case "cancelled":
      return { label: "Cancelled", color: "subtle" };
    default:
      return { label: r.invoice_status ?? r.document_status, color: "informative" };
  }
}

function matches(r: Row, filter: Filter): boolean {
  const label = statusOf(r).label;
  if (filter === "review") return label === "Needs review";
  if (filter === "submitted") return ["Matching…", "Validating…", "Waiting for approval", "Approved", "Posting to BC…", "Created in BC"].includes(label);
  if (filter === "posted") return label === "Posted in BC";
  if (filter === "problems") return ["Failed", "Duplicate", "Not an invoice?", "Posting failed"].includes(label) || label.startsWith("Exception");
  return true;
}

export default function InvoicesPanel({ me }: { me: Me | null }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [results, setResults] = useState<UploadResult[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [openId, setOpenId] = useState<string | null>(() => takeDeepLink("invoice")); // email link
  const fileInput = useRef<HTMLInputElement>(null);
  const canUpload = hasRole(me, "ap_clerk", "ap_manager");
  const isManager = hasRole(me, "ap_manager");

  const load = useCallback(() => {
    getJson<Row[]>("/api/v1/invoices")
      .then((r) => {
        setRows(r);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, []);

  useEffect(load, [load]);

  // While something is being read, refresh every 2 seconds.
  const reading = rows.some(
    (r) =>
      r.document_status === "received" ||
      r.document_status === "extracting" ||
      r.invoice_status === "validating" ||
      r.invoice_status === "approved" ||
      (r.invoice_status === "posting" && !r.open_exceptions),
  );
  useEffect(() => {
    if (!reading) return;
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, [reading, load]);

  const upload = (files: FileList | File[]) => {
    const list = Array.from(files);
    if (list.length === 0) return;
    const form = new FormData();
    list.forEach((f) => form.append("files", f));
    setBusy(true);
    postForm<UploadResult[]>("/api/v1/invoices/upload", form)
      .then(setResults)
      .catch((e: ApiError) => setError(e.message))
      .finally(() => {
        setBusy(false);
        load();
      });
  };

  const act = (url: string, then?: (r: { invoice_id?: string }) => void) => {
    postJson<{ message: string; invoice_id?: string }>(url)
      .then((r) => then?.(r))
      .catch((e: ApiError) => setError(e.message))
      .finally(load);
  };

  if (openId) {
    return (
      <InvoiceReview
        invoiceId={openId}
        me={me}
        onClose={() => {
          forgetDeepLink("invoice");
          setOpenId(null);
          load();
        }}
      />
    );
  }

  const shown = rows.filter((r) => matches(r, filter));
  const count = (f: Filter) => rows.filter((r) => matches(r, f)).length;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {canUpload && (
        <Card
          onDragOver={(e: DragEvent) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e: DragEvent) => {
            e.preventDefault();
            setDragging(false);
            upload(e.dataTransfer.files);
          }}
          style={{ borderStyle: "dashed", borderWidth: 2, borderColor: dragging ? "#0f6cbd" : "#c7c7c7", padding: 24 }}
        >
          <Body1>
            <b>Drop invoice files here</b> (PDF, PNG, JPG, TIFF; up to 20 files of 20 MB each)
          </Body1>
          <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
            <Button appearance="primary" disabled={busy} onClick={() => fileInput.current?.click()}>
              {busy ? "Uploading…" : "Choose files"}
            </Button>
            <Caption1>Sample invoices to try: run scripts\make_samples.ps1, then upload samples\invoices\*.pdf</Caption1>
          </div>
          <input
            ref={fileInput}
            type="file"
            multiple
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff"
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files) upload(e.target.files);
              e.target.value = "";
            }}
          />
        </Card>
      )}

      {results.length > 0 && (
        <MessageBar intent={results.every((r) => r.outcome === "uploaded") ? "success" : "warning"}>
          <MessageBarBody>
            {results.map((r) => (
              <div key={r.filename + r.message}>
                <b>{r.filename}</b>: {r.message}
              </div>
            ))}
          </MessageBarBody>
        </MessageBar>
      )}
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}

      <div style={{ display: "flex", gap: 8 }}>
        {(
          [
            ["all", "All"],
            ["review", "Needs review"],
            ["submitted", "In progress"],
            ["posted", "Posted"],
            ["problems", "Problems"],
          ] as [Filter, string][]
        ).map(([f, label]) => (
          <ToggleButton key={f} checked={filter === f} onClick={() => setFilter(f)}>
            {label} ({count(f)})
          </ToggleButton>
        ))}
        <Button appearance="subtle" onClick={load}>
          Refresh
        </Button>
      </div>

      <Table size="small" aria-label="Invoices">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Received</TableHeaderCell>
            <TableHeaderCell>File</TableHeaderCell>
            <TableHeaderCell>Vendor</TableHeaderCell>
            <TableHeaderCell>Invoice no.</TableHeaderCell>
            <TableHeaderCell>Date</TableHeaderCell>
            <TableHeaderCell>Total (₹)</TableHeaderCell>
            <TableHeaderCell>Status</TableHeaderCell>
            <TableHeaderCell />
          </TableRow>
        </TableHeader>
        <TableBody>
          {shown.map((r) => {
            const status = statusOf(r);
            return (
              <TableRow key={r.document_id}>
                <TableCell>{formatDateTime(r.received_at)}</TableCell>
                <TableCell>
                  <Caption1>{r.original_filename}</Caption1>
                </TableCell>
                <TableCell>
                  {r.vendor_name ?? "—"} {r.vendor_no ? "" : r.vendor_name ? <Caption1>(not matched)</Caption1> : null}
                </TableCell>
                <TableCell>{r.invoice_no ?? "—"}</TableCell>
                <TableCell>{formatDate(r.invoice_date)}</TableCell>
                <TableCell style={{ textAlign: "right" }}>{r.invoice_id ? formatMoney(r.grand_total) : "—"}</TableCell>
                <TableCell>
                  <Badge color={status.color}>{status.label}</Badge>
                  {r.payment_hold && (
                    <Badge color="danger" appearance="outline" style={{ marginLeft: 4 }}>
                      Payment hold
                    </Badge>
                  )}
                  {r.document_status === "failed" && r.last_error && (
                    <div>
                      <Caption1>{r.last_error.slice(0, 80)}</Caption1>
                    </div>
                  )}
                </TableCell>
                <TableCell>
                  <div style={{ display: "flex", gap: 4 }}>
                    {r.invoice_id && (
                      <Button size="small" appearance={status.label === "Needs review" ? "primary" : "secondary"} onClick={() => setOpenId(r.invoice_id)}>
                        {status.label === "Needs review" ? "Review" : "Open"}
                      </Button>
                    )}
                    {!r.invoice_id && isManager && r.document_status === "failed" && (
                      <Button size="small" onClick={() => act(`/api/v1/documents/${r.document_id}/retry`)}>
                        Read again
                      </Button>
                    )}
                    {!r.invoice_id && canUpload && ["failed", "extracted", "ignored"].includes(r.document_status) && (
                      <Button size="small" onClick={() => act(`/api/v1/documents/${r.document_id}/manual`, (x) => x.invoice_id && setOpenId(x.invoice_id))}>
                        Enter manually
                      </Button>
                    )}
                    {!r.invoice_id && isManager && r.document_status === "extracted" && (
                      <Button size="small" onClick={() => act(`/api/v1/documents/${r.document_id}/not-invoice`)}>
                        Confirm not an invoice
                      </Button>
                    )}
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {shown.length === 0 && <Caption1>Nothing here yet.</Caption1>}
    </div>
  );
}
