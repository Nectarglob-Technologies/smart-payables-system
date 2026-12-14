import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Popover,
  PopoverSurface,
  PopoverTrigger,
  Text,
} from "@fluentui/react-components";
import { getJson } from "./api";

// In-app notifications (A8): what needs the current user. Refreshes every minute.

interface Item {
  kind: "exception" | "approval";
  id: string;
  title: string;
  detail: string;
  due_at: string | null;
  overdue: boolean;
  escalated: boolean;
  severity: string;
}
interface Attention {
  total: number;
  exceptions: number;
  approvals: number;
  overdue: number;
  escalated: number;
  items: Item[];
}

export default function AttentionBadge({ onOpen }: { onOpen: (tab: "exceptions" | "approvals") => void }) {
  const [data, setData] = useState<Attention | null>(null);

  const load = useCallback(() => {
    getJson<Attention>("/api/v1/attention")
      .then(setData)
      .catch(() => setData(null));
  }, []);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (!data) return null;
  return (
    <Popover positioning="below-end" onOpenChange={(_, d) => d.open && load()}>
      <PopoverTrigger disableButtonEnhancement>
        <Button appearance="subtle">
          Needs me&nbsp;
          <Badge color={data.overdue ? "danger" : data.total ? "important" : "informative"}>{data.total}</Badge>
        </Button>
      </PopoverTrigger>
      <PopoverSurface style={{ maxWidth: 460, display: "flex", flexDirection: "column", gap: 8 }}>
        <Text weight="semibold">
          {data.exceptions} exception{data.exceptions === 1 ? "" : "s"}, {data.approvals} approval
          {data.approvals === 1 ? "" : "s"}
          {data.overdue > 0 && ` · ${data.overdue} overdue`}
          {data.escalated > 0 && ` · ${data.escalated} escalated`}
        </Text>
        {data.items.length === 0 && <Caption1>Nothing waiting for you.</Caption1>}
        {data.items.map((i) => (
          <div
            key={i.kind + i.id}
            style={{ cursor: "pointer", borderTop: "1px solid #eee", paddingTop: 6 }}
            onClick={() => onOpen(i.kind === "exception" ? "exceptions" : "approvals")}
          >
            <Text size={200} weight="semibold">
              {i.title}
            </Text>{" "}
            {i.overdue && <Badge color="danger">overdue</Badge>} {i.escalated && <Badge color="warning">escalated</Badge>}
            <br />
            <Caption1>
              {i.detail.length > 120 ? i.detail.slice(0, 120) + "…" : i.detail}
              {i.due_at && ` · due ${new Date(i.due_at).toLocaleString("en-IN")}`}
            </Caption1>
          </div>
        ))}
      </PopoverSurface>
    </Popover>
  );
}
