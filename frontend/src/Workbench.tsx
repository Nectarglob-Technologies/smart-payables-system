// B2: the resolution workbench. Per invoice line: what it's matched to, the receipts still
// open, each difference with its choices, and charges spread over receipts of any vendor.
import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Checkbox,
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
} from "@fluentui/react-components";
import { ApiError, formatMoney, getJson, hasRole, Me, postJson, putJson } from "./api";

interface Matched {
  receipt_no: string | null;
  po_no: string;
  po_line_no: number;
  qty_allocated: string;
  unit_cost: string;
  method: string;
}
interface Difference {
  id: string;
  variance_type: string;
  expected_value: string | null;
  actual_value: string | null;
  variance_amount: string;
  within_tolerance: boolean;
  resolution: string;
  resolved_by_name: string | null;
  actions: { action: string; label: string }[];
}
interface ReceiptRow {
  id: string;
  receipt_no: string;
  receipt_date: string;
  vendor_shipment_no: string | null;
  po_no: string;
  description: string;
  uom: string | null;
  qty_received: string;
  qty_invoiced_in_bc: string;
  claimed_elsewhere: string;
  available: string;
  picked: string | null;
}
interface ChargeShare {
  goods_receipt_line_id: string;
  amount: string;
  basis: string;
  treatment: string;
  receipt_no: string;
  vendor_no: string;
  description: string;
}
interface WbLine {
  line_no: number;
  description: string;
  item_id: string | null;
  qty: string | null;
  uom: string | null;
  unit_price: string | null;
  taxable: string;
  charge_type: string | null;
  matched: Matched[];
  differences: Difference[];
  receipts: ReceiptRow[];
  charge_assignments: ChargeShare[];
  dimensions?: { location_code: string | null; dimension_1_code: string | null; dimension_2_code: string | null; amount: string; source: string }[];
}
interface Wb {
  status: string;
  editable: boolean;
  rematchable: boolean;
  match: string | null;
  notes: string[];
  lines: WbLine[];
  dimension_warnings?: string[];
  totals: Record<"billed" | "debit_note" | "waiting" | "undecided" | "to_pay", string>;
}
interface SearchRow {
  id: string;
  receipt_no: string;
  receipt_date: string;
  vendor_shipment_no: string | null;
  vendor_no: string;
  vendor_name: string;
  po_no: string | null;
  description: string;
  qty_received: string;
  value: string;
}

const LABEL: Record<string, string> = {
  price: "Price",
  quantity: "Quantity",
  missing_receipt: "Not received",
  missing_po_line: "Not on PO",
  extra_charge: "Extra charge",
};
const n = (v: string | null) => (v === null ? "—" : String(Number(v)));

const DIM_SOURCE: Record<string, string> = {
  receipt: "from the receipt",
  po: "from the PO line",
  charge: "from the receipts the charge is spread over",
  vendor: "vendor default",
  manual: "set by a person",
};

function DimensionEditor(props: { line: WbLine; onSave: (v: Record<string, string> | null) => void }) {
  const first = props.line.dimensions?.[0];
  const [v, setV] = useState<Record<string, string>>({
    location_code: first?.location_code ?? "",
    dimension_1_code: first?.dimension_1_code ?? "",
    dimension_2_code: first?.dimension_2_code ?? "",
  });
  return (
    <div style={{ display: "flex", gap: 6, alignItems: "center", paddingLeft: 12, flexWrap: "wrap" }}>
      {(
        [
          ["location_code", "Location"],
          ["dimension_1_code", "Division (dim. 1)"],
          ["dimension_2_code", "Dimension 2"],
        ] as [string, string][]
      ).map(([k, label]) => (
        <Input key={k} size="small" placeholder={label} value={v[k]} onChange={(_, d) => setV({ ...v, [k]: d.value })} style={{ width: 130 }} />
      ))}
      <Button size="small" appearance="primary" onClick={() => props.onSave(v)}>
        Set for the whole line
      </Button>
      <Button size="small" onClick={() => props.onSave(null)}>
        Back to automatic
      </Button>
    </div>
  );
}

function ReceiptPicker(props: { line: WbLine; onSave: (picks: { receipt_line_id: string; qty: string }[]) => void }) {
  const [qty, setQty] = useState<Record<string, string>>(() =>
    Object.fromEntries(props.line.receipts.filter((r) => r.picked).map((r) => [r.id, String(Number(r.picked))])),
  );
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, paddingLeft: 12 }}>
      <Table size="extra-small" aria-label="Receipts">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>Receipt</TableHeaderCell>
            <TableHeaderCell style={{ width: 70 }}>Received</TableHeaderCell>
            <TableHeaderCell style={{ width: 80 }}>Invoiced in BC</TableHeaderCell>
            <TableHeaderCell style={{ width: 90 }}>Other invoices</TableHeaderCell>
            <TableHeaderCell style={{ width: 70 }}>Open</TableHeaderCell>
            <TableHeaderCell style={{ width: 100 }}>Take</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {props.line.receipts.map((r) => (
            <TableRow key={r.id}>
              <TableCell>
                {r.receipt_no} · {r.receipt_date} · {r.po_no}
                {r.vendor_shipment_no ? ` · DC ${r.vendor_shipment_no}` : ""} <Caption1>({r.description})</Caption1>
              </TableCell>
              <TableCell>{n(r.qty_received)}</TableCell>
              <TableCell>{n(r.qty_invoiced_in_bc)}</TableCell>
              <TableCell>{n(r.claimed_elsewhere)}</TableCell>
              <TableCell>{n(r.available)}</TableCell>
              <TableCell>
                <Input
                  size="small"
                  type="number"
                  value={qty[r.id] ?? ""}
                  onChange={(_, d) => setQty({ ...qty, [r.id]: d.value })}
                  style={{ width: 90 }}
                />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div style={{ display: "flex", gap: 8 }}>
        <Button
          size="small"
          appearance="primary"
          onClick={() =>
            props.onSave(
              Object.entries(qty)
                .filter(([, v]) => Number(v) > 0)
                .map(([id, v]) => ({ receipt_line_id: id, qty: v })),
            )
          }
        >
          Match to these receipts
        </Button>
        <Button size="small" onClick={() => props.onSave([])}>
          Back to automatic
        </Button>
      </div>
    </div>
  );
}

function ChargeAssigner(props: {
  line: WbLine;
  onSave: (ids: string[], basis: string, treatment: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [rows, setRows] = useState<SearchRow[]>([]);
  const [chosen, setChosen] = useState<string[]>(props.line.charge_assignments.map((c) => c.goods_receipt_line_id));
  const [basis, setBasis] = useState(props.line.charge_assignments[0]?.basis ?? "value");
  const [treatment, setTreatment] = useState(props.line.charge_assignments[0]?.treatment ?? "item_charge");
  const [error, setError] = useState<string | null>(null);
  const find = () =>
    getJson<SearchRow[]>(`/api/v1/receipts/search?q=${encodeURIComponent(search)}`)
      .then((r) => {
        setRows(r);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, paddingLeft: 12 }}>
      <Caption1>Spread this charge over receipt lines (any vendor, e.g. the goods this transporter brought):</Caption1>
      <div style={{ display: "flex", gap: 8 }}>
        <Input
          size="small"
          placeholder="Receipt no., delivery challan, PO, vendor or item"
          value={search}
          onChange={(_, d) => setSearch(d.value)}
          style={{ minWidth: 320 }}
        />
        <Button size="small" onClick={find}>
          Find
        </Button>
      </div>
      {error && <Caption1 style={{ color: "#d13438" }}>{error}</Caption1>}
      {rows.map((r) => (
        <Checkbox
          key={r.id}
          checked={chosen.includes(r.id)}
          onChange={(_, d) => setChosen(d.checked ? [...chosen, r.id] : chosen.filter((x) => x !== r.id))}
          label={`${r.receipt_no} · ${r.receipt_date} · ${r.vendor_no} ${r.vendor_name} · ${r.po_no ?? ""} · ${r.description} · qty ${n(r.qty_received)} · ₹${formatMoney(r.value)}`}
        />
      ))}
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Dropdown size="small" value={basis === "value" ? "By value" : "By quantity"} selectedOptions={[basis]} onOptionSelect={(_, d) => setBasis(d.optionValue ?? "value")}>
          <Option value="value">By value</Option>
          <Option value="quantity">By quantity</Option>
        </Dropdown>
        <Dropdown
          size="small"
          value={treatment === "item_charge" ? "Item charge (adds to stock cost)" : "G/L account (expense)"}
          selectedOptions={[treatment]}
          onOptionSelect={(_, d) => setTreatment(d.optionValue ?? "item_charge")}
        >
          <Option value="item_charge">Item charge (adds to stock cost)</Option>
          <Option value="gl_account">G/L account (expense)</Option>
        </Dropdown>
        <Button size="small" appearance="primary" disabled={chosen.length === 0} onClick={() => props.onSave(chosen, basis, treatment)}>
          Spread over {chosen.length} receipt line(s)
        </Button>
        {props.line.charge_assignments.length > 0 && (
          <Button size="small" onClick={() => props.onSave([], basis, treatment)}>
            Remove
          </Button>
        )}
      </div>
    </div>
  );
}

export default function Workbench({ invoiceId, me, onChanged }: { invoiceId: string; me: Me | null; onChanged: () => void }) {
  const [wb, setWb] = useState<Wb | null>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<Record<string, "receipts" | "charge" | "dims" | null>>({});
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const canChange = hasRole(me, "ap_clerk", "ap_manager", "purchase", "stores");

  const load = useCallback(() => {
    getJson<Wb>(`/api/v1/invoices/${invoiceId}/workbench`)
      .then((w) => {
        setWb(w);
        setChoice({});
      })
      .catch((e: ApiError) => setError(e.message));
  }, [invoiceId]);
  useEffect(load, [load]);

  const run = (promise: Promise<unknown>, done: string) =>
    promise
      .then(() => {
        setMessage(done);
        setError(null);
        setOpen({});
        onChanged();
      })
      .catch((e: ApiError) => setError(e.message))
      .finally(load);

  if (!wb || !wb.match) return null;
  const pending = Object.entries(choice).filter(([, a]) => a);
  const anyOpen = wb.lines.some((l) => l.differences.some((d) => !d.within_tolerance && d.resolution === "pending"));
  if (!anyOpen && !wb.rematchable) return null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8, border: "1px solid #c7e0f4", borderRadius: 6, padding: 12 }}>
      <Subtitle2>Resolve the differences</Subtitle2>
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
      {(wb.dimension_warnings ?? []).map((w, i) => (
        <Caption1 key={`w${i}`} style={{ color: "#bc4b09" }}>
          ⚠ {w}
        </Caption1>
      ))}
      {wb.notes.map((note, i) => (
        <Caption1 key={i}>ℹ {note}</Caption1>
      ))}
      {wb.lines.map((line) => (
        <div key={line.line_no} style={{ borderTop: "1px solid #eee", paddingTop: 6, display: "flex", flexDirection: "column", gap: 4 }}>
          <div>
            <b>Line {line.line_no}</b>: {line.description} · {n(line.qty)} {line.uom ?? ""} × ₹{formatMoney(line.unit_price)} = ₹
            {formatMoney(line.taxable)} {line.charge_type && <Badge appearance="outline">{line.charge_type}</Badge>}
          </div>
          {line.matched.map((m, i) => (
            <Caption1 key={i}>
              ↳ {m.po_no} line {m.po_line_no} · {m.receipt_no ?? "no receipt"} · {n(m.qty_allocated)} at ₹{formatMoney(m.unit_cost)} ({m.method})
            </Caption1>
          ))}
          {line.charge_assignments.map((c, i) => (
            <Caption1 key={`c${i}`}>
              ↳ ₹{formatMoney(c.amount)} on {c.receipt_no} ({c.vendor_no}, {c.description}) · {c.basis} ·{" "}
              {c.treatment === "item_charge" ? "item charge" : "G/L"}
            </Caption1>
          ))}
          {(line.dimensions ?? []).length > 0 && (
            <Caption1>
              ↳ Location · Division:{" "}
              {(line.dimensions ?? [])
                .map((d) => `${d.location_code ?? "—"} · ${d.dimension_1_code ?? "—"}${d.dimension_2_code ? ` · ${d.dimension_2_code}` : ""} ₹${formatMoney(d.amount)} (${DIM_SOURCE[d.source] ?? d.source})`)
                .join(" / ")}
            </Caption1>
          )}
          {line.differences.map((d) => (
            <div key={d.id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <Badge appearance="outline" color={d.within_tolerance ? "warning" : "danger"}>
                {LABEL[d.variance_type] ?? d.variance_type}
              </Badge>
              <Caption1>
                expected {n(d.expected_value)}, billed {n(d.actual_value)} · ₹{formatMoney(d.variance_amount)}
                {d.within_tolerance ? " · within tolerance" : ""}
                {d.resolution !== "pending" ? ` · ${d.resolution.replace("_", " ")}${d.resolved_by_name ? ` by ${d.resolved_by_name}` : ""}` : ""}
              </Caption1>
              {wb.editable && !d.within_tolerance && d.actions.length > 0 && (
                <Dropdown
                  size="small"
                  placeholder={d.resolution === "pending" ? "Decide…" : "Change…"}
                  style={{ minWidth: 300 }}
                  selectedOptions={choice[d.id] ? [choice[d.id]] : []}
                  value={d.actions.find((a) => a.action === choice[d.id])?.label ?? ""}
                  onOptionSelect={(_, o) => setChoice({ ...choice, [d.id]: o.optionValue ?? "" })}
                >
                  {d.actions.map((a) => (
                    <Option key={a.action} value={a.action}>
                      {a.label}
                    </Option>
                  ))}
                </Dropdown>
              )}
            </div>
          ))}
          {canChange && wb.rematchable && (
            <div style={{ display: "flex", gap: 8 }}>
              {line.item_id && line.receipts.length > 0 && (
                <Button size="small" appearance="subtle" onClick={() => setOpen({ [line.line_no]: open[line.line_no] === "receipts" ? null : "receipts" })}>
                  Choose receipts…
                </Button>
              )}
              {!line.item_id && (
                <Button size="small" appearance="subtle" onClick={() => setOpen({ [line.line_no]: open[line.line_no] === "charge" ? null : "charge" })}>
                  Spread as a charge…
                </Button>
              )}
              <Button size="small" appearance="subtle" onClick={() => setOpen({ [line.line_no]: open[line.line_no] === "dims" ? null : "dims" })}>
                Location / Division…
              </Button>
            </div>
          )}
          {open[line.line_no] === "receipts" && (
            <ReceiptPicker
              line={line}
              onSave={(picks) => run(putJson(`/api/v1/invoices/${invoiceId}/lines/${line.line_no}/receipts`, { picks }), "Matching again with your receipts")}
            />
          )}
          {open[line.line_no] === "dims" && (
            <DimensionEditor
              line={line}
              onSave={(v) =>
                run(
                  putJson(`/api/v1/invoices/${invoiceId}/lines/${line.line_no}/dimensions`, v ?? {}),
                  v ? "Location / Division set" : "Worked out again",
                )
              }
            />
          )}
          {open[line.line_no] === "charge" && (
            <ChargeAssigner
              line={line}
              onSave={(ids, basis, treatment) =>
                run(
                  putJson(`/api/v1/invoices/${invoiceId}/lines/${line.line_no}/charge`, { receipt_line_ids: ids, basis, treatment }),
                  ids.length ? "Charge spread: matching again" : "Charge removed: matching again",
                )
              }
            />
          )}
        </div>
      ))}
      <Caption1>
        Billed ₹{formatMoney(wb.totals.billed)} · debit note ₹{formatMoney(wb.totals.debit_note)} · on hold ₹{formatMoney(wb.totals.waiting)} ·
        undecided ₹{formatMoney(wb.totals.undecided)} · <b>to pay ₹{formatMoney(wb.totals.to_pay)}</b> (before GST)
      </Caption1>
      {wb.editable && (
        <div>
          <Button
            appearance="primary"
            disabled={pending.length === 0}
            onClick={() =>
              run(
                postJson(`/api/v1/invoices/${invoiceId}/workbench/decisions`, {
                  decisions: pending.map(([variance_id, action]) => ({ variance_id, action })),
                }),
                "Decisions saved: the invoice is checked again",
              )
            }
          >
            Save {pending.length || ""} decision(s)
          </Button>
        </div>
      )}
    </div>
  );
}
