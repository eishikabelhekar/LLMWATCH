"use client";

import { Bell, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardBody, CardHeader, Field, Input, Progress, Select, Switch, Table, Td, Th } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { canWrite, useAuth } from "@/lib/auth";
import { fmtDate, fmtPct, fmtUSD } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const RULE_LABEL: Record<string, string> = { budget: "Budget utilization", latency_p95: "P95 latency", error_rate: "Error rate", spend_anomaly: "Spending anomaly", token_anomaly: "Token anomaly" };

function BudgetForm({ projects, onDone }: { projects: any[]; onDone: () => void }) {
  const [f, setF] = useState({ name: "", period: "monthly", amount: "", project_id: "", thresholds: "50,80,100" });
  const [err, setErr] = useState<string | null>(null);
  return (
    <form className="grid gap-3 md:grid-cols-6" onSubmit={async (e) => {
      e.preventDefault(); setErr(null);
      try {
        await api("/api/v1/budgets", { method: "POST", body: JSON.stringify({ name: f.name, period: f.period, amount: f.amount, project_id: f.project_id || null,
          warn_thresholds: f.thresholds.split(",").map((t) => parseInt(t.trim(), 10)).filter((n) => !Number.isNaN(n)) }) });
        setF({ ...f, name: "", amount: "" }); onDone();
      } catch (e: any) { setErr(e.message); }
    }}>
      <div className="md:col-span-2"><Field label="Name"><Input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Production monthly" /></Field></div>
      <Field label="Period"><Select className="w-full" value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })}><option value="monthly">Monthly</option><option value="daily">Daily</option></Select></Field>
      <Field label="Amount (USD)"><Input required type="number" min="0.01" step="0.01" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
      <Field label="Project"><Select className="w-full" value={f.project_id} onChange={(e) => setF({ ...f, project_id: e.target.value })}><option value="">Whole workspace</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
      <Field label="Warn at % (comma-separated)"><Input value={f.thresholds} onChange={(e) => setF({ ...f, thresholds: e.target.value })} /></Field>
      <div className="flex items-center gap-3 md:col-span-6"><Button size="sm"><Plus /> Add budget</Button><span className="text-xs text-muted-foreground">An in-app alert rule is created automatically.</span>{err && <span role="alert" className="text-xs text-danger">{err}</span>}</div>
    </form>
  );
}

function RuleForm({ budgets, onDone, models }: { budgets: any[]; onDone: () => void; models: any[] }) {
  const [f, setF] = useState<any>({ name: "", rule_type: "latency_p95", threshold: "5000", window_minutes: 60, cooldown_minutes: 60, min_requests: 20, budget_id: "", model: "", webhook_url: "", email: "" });
  const [err, setErr] = useState<string | null>(null);
  const needsThreshold = f.rule_type === "latency_p95" || f.rule_type === "error_rate";
  return (
    <form className="grid gap-3 md:grid-cols-6" onSubmit={async (e) => {
      e.preventDefault(); setErr(null);
      const channels = ["in_app", ...(f.webhook_url ? ["webhook"] : []), ...(f.email ? ["email"] : [])];
      const m = models.find((x: any) => x.model === f.model);
      try {
        await api("/api/v1/alerts", { method: "POST", body: JSON.stringify({
          name: f.name || RULE_LABEL[f.rule_type], rule_type: f.rule_type, threshold: needsThreshold ? Number(f.threshold) : null,
          budget_id: f.rule_type === "budget" ? f.budget_id || null : null, window_minutes: Number(f.window_minutes), cooldown_minutes: Number(f.cooldown_minutes),
          min_requests: Number(f.min_requests), filters: m ? { provider: m.provider, model: m.model } : {}, channels,
          webhook_url: f.webhook_url || null, email: f.email || null }) });
        setF({ ...f, name: "" }); onDone();
      } catch (e: any) { setErr(e.message); }
    }}>
      <Field label="Type"><Select className="w-full" value={f.rule_type} onChange={(e) => setF({ ...f, rule_type: e.target.value, threshold: e.target.value === "error_rate" ? "0.05" : "5000" })}>
        {Object.entries(RULE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
      <Field label="Name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder={RULE_LABEL[f.rule_type]} /></Field>
      {needsThreshold && <Field label={f.rule_type === "error_rate" ? "Threshold (0–1)" : "Threshold (ms)"}><Input required type="number" step="any" min="0" value={f.threshold} onChange={(e) => setF({ ...f, threshold: e.target.value })} /></Field>}
      {f.rule_type === "budget" && <Field label="Budget"><Select required className="w-full" value={f.budget_id} onChange={(e) => setF({ ...f, budget_id: e.target.value })}><option value="">Select…</option>{budgets.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</Select></Field>}
      {needsThreshold && <Field label="Model (optional)"><Select className="w-full" value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })}><option value="">All models</option>{models.map((m: any) => <option key={m.provider + m.model} value={m.model}>{m.model}</option>)}</Select></Field>}
      <Field label="Window (min)"><Input type="number" min={5} value={f.window_minutes} onChange={(e) => setF({ ...f, window_minutes: e.target.value })} /></Field>
      <Field label="Cooldown (min)" hint="Suppresses repeats"><Input type="number" min={1} value={f.cooldown_minutes} onChange={(e) => setF({ ...f, cooldown_minutes: e.target.value })} /></Field>
      <div className="md:col-span-3"><Field label="Webhook URL (optional, https)"><Input type="url" value={f.webhook_url} onChange={(e) => setF({ ...f, webhook_url: e.target.value })} placeholder="https://hooks.example.com/…" /></Field></div>
      <div className="md:col-span-2"><Field label="Email (optional)" hint="Email delivery requires configuring a provider"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field></div>
      <div className="flex items-center gap-3 md:col-span-6"><Button size="sm"><Bell /> Create rule</Button>{err && <span role="alert" className="text-xs text-danger">{err}</span>}</div>
    </form>
  );
}

export default function BudgetsPage() {
  const { me } = useAuth();
  const w = canWrite(me?.role);
  const budgets = useApi<any>("/api/v1/budgets");
  const alerts = useApi<any>("/api/v1/alerts", { limit: 100 });
  const { data: opts } = useApi<any>("/api/v1/analytics/filters");
  const refresh = () => { budgets.reload(); alerts.reload(); };
  const [evalMsg, setEvalMsg] = useState<string | null>(null);
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Budgets" description="Warnings fire once per threshold per period" />
        <CardBody className="space-y-4">
          <DataState loading={budgets.loading && !budgets.data} error={budgets.error} onRetry={budgets.reload} empty={budgets.data && !budgets.data.items.length} emptyTitle="No budgets yet" emptyHint="Add a daily or monthly budget below." skeleton={<div className="skeleton h-20" />}>
            <div className="space-y-4">
              {budgets.data?.items.map((b: any) => {
                const u = b.status.utilization ?? 0;
                return (
                  <div key={b.id} className="flex items-center gap-4">
                    <div className="min-w-0 flex-1">
                      <div className="mb-1 flex flex-wrap justify-between gap-2 text-sm">
                        <span className="font-medium">{b.name} <span className="text-xs font-normal text-muted-foreground">{b.period} · warn at {b.warn_thresholds.join("/")}%</span></span>
                        <span className="num text-xs text-muted-foreground">{fmtUSD(b.status.spent, 2)} of {fmtUSD(Number(b.amount), 2)} · <b className="text-foreground">{fmtPct(u, 0)}</b>
                          {b.status.forecast_total != null && <> · forecast {fmtUSD(b.status.forecast_total, 0)}</>}</span>
                      </div>
                      <Progress value={u} tone={u >= 1 ? "danger" : u >= 0.8 ? "warning" : "primary"} />
                    </div>
                    {w && <Button size="icon" variant="ghost" aria-label={`Delete budget ${b.name}`} onClick={async () => { await api(`/api/v1/budgets/${b.id}`, { method: "DELETE" }); refresh(); }}><Trash2 /></Button>}
                  </div>
                );
              })}
            </div>
          </DataState>
          {w && <div className="border-t pt-4"><BudgetForm projects={opts?.projects ?? []} onDone={refresh} /></div>}
        </CardBody>
      </Card>
      <Card>
        <CardHeader title="Alert rules" description="Evaluated after ingestion (at most once a minute) and by the background worker"
          action={w && <Button size="sm" variant="outline" onClick={async () => { const r = await api<any>("/api/v1/alerts/evaluate", { method: "POST" }); setEvalMsg(`${r.triggered.length} new alert(s)`); alerts.reload(); }}>Evaluate now</Button>} />
        {evalMsg && <p className="px-4 pt-2 text-xs text-muted-foreground">{evalMsg}</p>}
        <DataState loading={alerts.loading && !alerts.data} error={alerts.error} onRetry={alerts.reload} empty={alerts.data && !alerts.data.rules.length} emptyTitle="No alert rules" skeleton={<div className="skeleton m-4 h-20" />}>
          <Table>
            <thead><tr><Th>Rule</Th><Th>Type</Th><Th>Condition</Th><Th>Cooldown</Th><Th>Channels</Th><Th>Enabled</Th><Th /></tr></thead>
            <tbody>{alerts.data?.rules.map((r: any) => (
              <tr key={r.id}>
                <Td className="font-medium">{r.name}</Td><Td>{RULE_LABEL[r.rule_type]}</Td>
                <Td className="text-xs text-muted-foreground">{r.rule_type === "latency_p95" ? `P95 > ${r.threshold} ms over ${r.window_minutes} min` : r.rule_type === "error_rate" ? `> ${fmtPct(r.threshold)} over ${r.window_minutes} min` : r.rule_type === "budget" ? "budget thresholds" : "new anomaly"}{r.filters?.model ? ` · ${r.filters.model}` : ""}</Td>
                <Td className="text-xs">{r.cooldown_minutes} min</Td><Td className="text-xs">{r.channels.join(", ")}</Td>
                <Td><Switch checked={r.enabled} disabled={!w} label={`Enable ${r.name}`} onChange={async (v) => { await api(`/api/v1/alerts/${r.id}`, { method: "PATCH", body: JSON.stringify({ enabled: v }) }); alerts.reload(); }} /></Td>
                <Td>{w && <Button size="icon" variant="ghost" aria-label={`Delete rule ${r.name}`} onClick={async () => { await api(`/api/v1/alerts/${r.id}`, { method: "DELETE" }); alerts.reload(); }}><Trash2 /></Button>}</Td>
              </tr>))}</tbody>
          </Table>
        </DataState>
        {w && <CardBody className="border-t"><RuleForm budgets={budgets.data?.items ?? []} models={opts?.model_providers ?? []} onDone={alerts.reload} /></CardBody>}
      </Card>
      <Card>
        <CardHeader title="Notifications" description="In-app notifications; webhook and email are delivered according to each rule's channels" />
        {alerts.data && !alerts.data.events.length && <p className="p-4 text-xs text-muted-foreground">No alerts have fired.</p>}
        {!!alerts.data?.events.length && (
          <Table>
            <thead><tr><Th>Triggered</Th><Th>Severity</Th><Th>Alert</Th><Th>Delivery</Th><Th>Status</Th></tr></thead>
            <tbody>{alerts.data.events.map((e: any) => (
              <tr key={e.id}>
                <Td className="text-xs">{fmtDate(e.triggered_at, true)}</Td>
                <Td><Badge variant={e.severity === "critical" ? "danger" : e.severity === "warning" ? "warning" : "primary"}>{e.severity}</Badge></Td>
                <Td className="whitespace-normal"><div className="font-medium">{e.title}</div><div className="text-xs text-muted-foreground">{e.message}</div></Td>
                <Td className="text-xs text-muted-foreground">{Object.entries(e.delivery ?? {}).map(([k, v]: any) => `${k}: ${v.status}`).join(" · ")}</Td>
                <Td>{e.status === "open" ? <Button size="sm" variant="outline" onClick={async () => { await api(`/api/v1/alerts/events/${e.id}/ack`, { method: "POST" }); alerts.reload(); }}>Acknowledge</Button> : <span className="text-xs text-muted-foreground">acknowledged</span>}</Td>
              </tr>))}</tbody>
          </Table>
        )}
      </Card>
    </div>
  );
}
