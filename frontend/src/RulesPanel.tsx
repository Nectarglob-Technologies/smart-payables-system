import { useEffect, useState } from "react";
import {
  Badge,
  Button,
  Caption1,
  Card,
  Field,
  Input,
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
import { ApiError, getJson, postJson } from "./api";

interface Rule {
  rule_key: string;
  version: number;
  is_default: boolean;
  engine: string;
  inputs: string[];
  outputs: string[];
  rows: Record<string, string>[];
}

// Typed text -> JSON value: numbers, true/false, otherwise text.
function parse(value: string): unknown {
  const v = value.trim();
  if (v === "true" || v === "false") return v === "true";
  if (v !== "" && !Number.isNaN(Number(v))) return Number(v);
  return v;
}

function RuleCard({ rule }: { rule: Rule }) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const tryIt = () => {
    const inputs = Object.fromEntries(rule.inputs.map((f) => [f, parse(values[f] ?? "")]));
    postJson<{ result: unknown }>(`/api/v1/rules/${rule.rule_key}/evaluate`, { inputs })
      .then((r) => {
        setResult(JSON.stringify(r.result));
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  };

  return (
    <Card>
      <Subtitle2>
        {rule.rule_key} <Badge appearance="outline">v{rule.version}</Badge>{" "}
        <Badge appearance="tint">{rule.is_default ? "system default" : "company version"}</Badge>
      </Subtitle2>
      <Caption1>Engine: {rule.engine}. First matching row wins; empty cell = any value.</Caption1>
      <Table size="small" aria-label={rule.rule_key}>
        <TableHeader>
          <TableRow>
            {rule.inputs.map((f) => (
              <TableHeaderCell key={`in-${f}`}>
                <b>{f}</b>
              </TableHeaderCell>
            ))}
            {rule.outputs.map((f) => (
              <TableHeaderCell key={`out-${f}`}>→ {f}</TableHeaderCell>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rule.rows.map((row, i) => (
            <TableRow key={i}>
              {[...rule.inputs, ...rule.outputs].map((f) => (
                <TableCell key={f}>{row[f] || "—"}</TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
        {rule.inputs.map((f) => (
          <Field key={f} label={f}>
            <Input value={values[f] ?? ""} onChange={(_, d) => setValues({ ...values, [f]: d.value })} />
          </Field>
        ))}
        <Button appearance="primary" onClick={tryIt}>
          Try it
        </Button>
      </div>
      {result && <Caption1>Result: {result}</Caption1>}
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
    </Card>
  );
}

export default function RulesPanel() {
  const [rules, setRules] = useState<Rule[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getJson<Rule[]>("/api/v1/rules")
      .then(setRules)
      .catch((e: ApiError) => setError(e.message));
  }, []);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 1000 }}>
      {error && (
        <MessageBar intent="error">
          <MessageBarBody>{error}</MessageBarBody>
        </MessageBar>
      )}
      {rules.map((r) => (
        <RuleCard key={r.rule_key} rule={r} />
      ))}
    </div>
  );
}
