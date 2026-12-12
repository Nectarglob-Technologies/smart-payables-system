import { useCallback, useEffect, useState } from "react";
import {
  Badge,
  Body1,
  Button,
  Caption1,
  Card,
  CardHeader,
  Spinner,
  Title1,
} from "@fluentui/react-components";

type CheckState =
  | { kind: "loading" }
  | { kind: "ok"; detail: string }
  | { kind: "error"; detail: string };

async function check(url: string, describe: (body: Record<string, unknown>) => string): Promise<CheckState> {
  try {
    const response = await fetch(url);
    const body = (await response.json()) as Record<string, unknown>;
    if (!response.ok) {
      return { kind: "error", detail: String(body.detail ?? `HTTP ${response.status}`) };
    }
    return { kind: "ok", detail: describe(body) };
  } catch {
    return { kind: "error", detail: "API not reachable: is scripts\\run_api.ps1 running?" };
  }
}

function StatusCard({ title, state }: { title: string; state: CheckState }) {
  return (
    <Card style={{ width: 420 }}>
      <CardHeader
        header={<Body1><b>{title}</b></Body1>}
        action={
          state.kind === "loading" ? (
            <Spinner size="tiny" />
          ) : (
            <Badge color={state.kind === "ok" ? "success" : "danger"}>
              {state.kind === "ok" ? "OK" : "Problem"}
            </Badge>
          )
        }
      />
      <Caption1>{state.kind === "loading" ? "Checking…" : state.detail}</Caption1>
    </Card>
  );
}

export default function App() {
  const [api, setApi] = useState<CheckState>({ kind: "loading" });
  const [db, setDb] = useState<CheckState>({ kind: "loading" });

  const refresh = useCallback(() => {
    setApi({ kind: "loading" });
    setDb({ kind: "loading" });
    void check("/health", (b) => `Connected to API, version ${String(b.version)} (${String(b.environment)})`).then(setApi);
    void check("/health/ready", (b) => `Database connected as ${String(b.connected_as)}`).then(setDb);
  }, []);

  useEffect(refresh, [refresh]);

  return (
    <main style={{ padding: 48, display: "flex", flexDirection: "column", gap: 24 }}>
      <Title1>Smart Payables</Title1>
      <StatusCard title="Backend API" state={api} />
      <StatusCard title="Database" state={db} />
      <div>
        <Button appearance="primary" onClick={refresh}>Check again</Button>
      </div>
    </main>
  );
}
