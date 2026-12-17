// B4: the Bill of Entry of an import. The IGST paid at customs on it is the GST credit; the
// customs duty adds to the cost of the goods.
import { useCallback, useEffect, useState } from "react";
import { Button, Caption1, Field, Input, MessageBar, MessageBarBody, Subtitle2 } from "@fluentui/react-components";
import { ApiError, formatMoney, getJson, hasRole, Me, putJson } from "./api";

interface Boe {
  boe_no: string;
  boe_date: string;
  port_code: string | null;
  assessable_value: string;
  basic_customs_duty: string;
  social_welfare_surcharge: string;
  igst_paid: string;
  created_by_name: string | null;
}

const FIELDS: [keyof Boe, string][] = [
  ["boe_no", "Bill of Entry no."],
  ["boe_date", "Date (YYYY-MM-DD)"],
  ["port_code", "Port code (e.g. INNSA1)"],
  ["assessable_value", "Assessable value (₹)"],
  ["basic_customs_duty", "Basic customs duty (₹)"],
  ["social_welfare_surcharge", "Social welfare surcharge (₹)"],
  ["igst_paid", "IGST paid (₹): the GST credit"],
];

export default function BillOfEntry({ invoiceId, me }: { invoiceId: string; me: Me | null }) {
  const [saved, setSaved] = useState<Boe | null>(null);
  const [form, setForm] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canEdit = hasRole(me, "ap_clerk", "ap_manager", "tax");

  const load = useCallback(() => {
    getJson<Boe | null>(`/api/v1/invoices/${invoiceId}/bill-of-entry`)
      .then((b) => {
        setSaved(b);
        setForm(b ? Object.fromEntries(FIELDS.map(([k]) => [k, String(b[k] ?? "")])) : {});
        setEditing(!b);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [invoiceId]);
  useEffect(load, [load]);

  const save = () =>
    putJson(`/api/v1/invoices/${invoiceId}/bill-of-entry`, {
      ...form,
      port_code: form.port_code || null,
    })
      .then(() => {
        setError(null);
        load();
      })
      .catch((e: ApiError) => setError(e.message));

  return (
    <div style={{ border: "1px solid #c7e0f4", borderRadius: 6, padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
      <Subtitle2>Bill of Entry (customs)</Subtitle2>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {saved && !editing && (
        <>
          <Caption1>
            {saved.boe_no} of {saved.boe_date}
            {saved.port_code ? ` · ${saved.port_code}` : ""} · assessable ₹{formatMoney(saved.assessable_value)} · duty ₹
            {formatMoney(String(Number(saved.basic_customs_duty) + Number(saved.social_welfare_surcharge)))} · IGST paid ₹
            {formatMoney(saved.igst_paid)}
            {saved.created_by_name ? ` · by ${saved.created_by_name}` : ""}
          </Caption1>
          {canEdit && (
            <div>
              <Button size="small" onClick={() => setEditing(true)}>
                Change
              </Button>
            </div>
          )}
        </>
      )}
      {editing && canEdit && (
        <>
          <Caption1>For imported goods the GST is paid at customs: enter it from the Bill of Entry so the credit can be claimed.</Caption1>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            {FIELDS.map(([k, label]) => (
              <Field key={k} size="small" label={label}>
                <Input size="small" value={form[k] ?? ""} onChange={(_, d) => setForm({ ...form, [k]: d.value })} />
              </Field>
            ))}
          </div>
          <div>
            <Button size="small" appearance="primary" onClick={save}>
              Save Bill of Entry
            </Button>
          </div>
        </>
      )}
      {!saved && !canEdit && <Caption1>No Bill of Entry yet (AP or Tax enters it).</Caption1>}
    </div>
  );
}
