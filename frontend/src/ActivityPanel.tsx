import { useCallback, useEffect, useState } from "react";
import {
  Button,
  Caption1,
  Dropdown,
  Input,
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
import { ApiError, formatDateTime, getJson } from "./api";

interface Entry {
  id: number;
  occurred_at: string;
  actor_type: string;
  actor_name: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  before_data: unknown;
  after_data: unknown;
  request_id: string | null;
}

// The audit log: who did what, when. Read-only: nobody (not even admin) can change it.
export default function ActivityPanel() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [action, setAction] = useState("");
  const [actorType, setActorType] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    const params = new URLSearchParams();
    if (action) params.set("action", action);
    if (actorType) params.set("actor_type", actorType);
    getJson<Entry[]>(`/api/v1/audit?${params.toString()}`)
      .then((e) => {
        setEntries(e);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [action, actorType]);

  useEffect(load, [load]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <Input placeholder="Action starts with… e.g. bc." value={action} onChange={(_, d) => setAction(d.value)} />
        <Dropdown
          placeholder="Anyone"
          value={actorType || "Anyone"}
          selectedOptions={[actorType]}
          onOptionSelect={(_, d) => setActorType(d.optionValue ?? "")}
        >
          <Option value="">Anyone</Option>
          <Option value="user">People</Option>
          <Option value="job">Background jobs</Option>
          <Option value="system">System</Option>
        </Dropdown>
        <Button onClick={load}>Refresh</Button>
      </div>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      <Table size="small" aria-label="Activity">
        <TableHeader>
          <TableRow>
            <TableHeaderCell>When</TableHeaderCell>
            <TableHeaderCell>Who</TableHeaderCell>
            <TableHeaderCell>Action</TableHeaderCell>
            <TableHeaderCell>On</TableHeaderCell>
            <TableHeaderCell>Details</TableHeaderCell>
          </TableRow>
        </TableHeader>
        <TableBody>
          {entries.map((e) => (
            <TableRow key={e.id}>
              <TableCell>{formatDateTime(e.occurred_at)}</TableCell>
              <TableCell>{e.actor_name ?? (e.actor_type === "job" ? "Background job" : "System")}</TableCell>
              <TableCell>{e.action}</TableCell>
              <TableCell>{e.entity_type}</TableCell>
              <TableCell>
                <Caption1>
                  {e.before_data ? `before ${JSON.stringify(e.before_data)} ` : ""}
                  {e.after_data ? JSON.stringify(e.after_data) : ""}
                </Caption1>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
