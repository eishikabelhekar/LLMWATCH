"use client";

import { AlertOctagon, AlertTriangle, ChevronDown, Info, Play } from "lucide-react";
import { useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { canWrite, useAuth } from "@/lib/auth";
import { fmtMs, fmtPct, fmtUSD, fmtNum } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const METRIC: Record<string, string> = { cost: "Spend", requests: "Request volume", tokens: "Tokens", latency_p95: "P95 latency", error_rate: "Error rate" };
const SEV: Record<string, { v: any; icon: any }> = {
  critical: { v: "danger", icon: AlertOctagon }, high: { v: "danger", icon: AlertTriangle }, medium: { v: "warning", icon: AlertTriangle }, low: { v: "primary", icon: Info },
};
const ICON_TONE: Record<string, string> = { danger: "text-danger", warning: "text-warning", primary: "text-primary" };
const fmtVal = (m: string, v: number | null) => v == null ? "—" : m === "cost" ? fmtUSD(v) : m === "latency_p95" ? fmtMs(v) : m === "error_rate" ? fmtPct(v) : fmtNum(v);

function AnomalyItem({ a, onUpdate, writable }: { a: any; onUpdate: (s: string) => void; writable: boolean }) {
  const [open, setOpen] = useState(false);
  const s = SEV[a.severity] ?? SEV.low;
  const Icon = s.icon;
  const dim = Object.values(a.dimension ?? {}).join(" / ");
  return (
    <li className="relative pl-8">
      <span className="absolute left-0 top-1 grid h-6 w-6 place-items-center rounded-full border bg-card"><Icon className={`h-3.5 w-3.5 ${ICON_TONE[s.v]}`} /></span>
      <Card className="p-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge variant={s.v}>{a.severity}</Badge>
          <span className="font-semibold">{METRIC[a.metric] ?? a.metric}{dim && <span className="font-normal text-muted-foreground"> · {dim}</span>}</span>
          <span className="text-muted-foreground">{new Date(a.window_start).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} – {new Date(a.window_end).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}</span>
          <Badge variant={a.status === "open" ? "warning" : "outline"} className="ml-auto">{a.status}</Badge>
        </div>
        <p className="mt-2 text-sm">{a.explanation}</p>
        <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <span>Observed <b className="text-foreground">{fmtVal(a.metric, a.observed)}</b></span>
          <span>Expected <b className="text-foreground">{fmtVal(a.metric, a.expected)}</b></span>
          <span>Score {a.score?.toFixed(1)}</span>
          <span>{a.methods.join(" · ")}</span>
          <button className="inline-flex items-center gap-1 text-primary" onClick={() => setOpen(!open)} aria-expanded={open}>Evidence <ChevronDown className={`h-3 w-3 ${open ? "rotate-180" : ""}`} /></button>
          {writable && a.status === "open" && <>
            <Button size="sm" variant="outline" onClick={() => onUpdate("resolved")}>Resolve</Button>
            <Button size="sm" variant="ghost" onClick={() => onUpdate("ignored")}>Ignore</Button></>}
          {writable && a.status !== "open" && <Button size="sm" variant="ghost" onClick={() => onUpdate("open")}>Reopen</Button>}
        </div>
        {open && <pre className="mt-2 max-h-64 overflow-auto rounded bg-muted p-2 text-[11px]">{JSON.stringify(a.evidence, null, 2)}</pre>}
      </Card>
    </li>
  );
}

export default function AnomaliesPage() {
  const { me } = useAuth();
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [metric, setMetric] = useState("");
  const [running, setRunning] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const { data, loading, error, reload } = useApi<any>("/api/v1/anomalies", { days: 30, status: status || undefined, severity: severity || undefined, metric: metric || undefined });
  const groups: Record<string, any[]> = {};
  (data?.items ?? []).forEach((a: any) => { const k = new Date(a.window_start).toDateString(); (groups[k] ||= []).push(a); });
  const update = async (id: string, s: string) => { await api(`/api/v1/anomalies/${id}`, { method: "PATCH", body: JSON.stringify({ status: s }) }); reload(); };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All statuses</option><option value="open">Open</option><option value="resolved">Resolved</option><option value="ignored">Ignored</option></Select>
        <Select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">All severities</option>{["critical", "high", "medium", "low"].map((s) => <option key={s}>{s}</option>)}</Select>
        <Select aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value)}><option value="">All metrics</option>{Object.entries(METRIC).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
        {canWrite(me?.role) && <Button size="sm" className="ml-auto" disabled={running} onClick={async () => {
          setRunning(true);
          try { const r = await api<any>("/api/v1/anomalies/detect", { method: "POST", query: { eval_days: 7 } }); setNote(`Detection finished: ${r.detected} anomalies in the last 7 days (existing ones are not duplicated).`); reload(); }
          finally { setRunning(false); }
        }}><Play /> {running ? "Running…" : "Run detection"}</Button>}
      </div>
      <Card className="p-3 text-xs text-muted-foreground">
        Hybrid engine: hour-of-day seasonal baseline → median absolute deviation (robust z ≥ 4.5), corroborated by rolling mean/σ, trailing P99 thresholds, and Isolation Forest once ≥10 days of history exist. Runs automatically in the background worker.
        {note && <div className="mt-1 text-foreground">{note}</div>}
      </Card>
      <DataState loading={loading && !data} error={error} onRetry={reload} empty={data && !data.items.length} emptyTitle="No anomalies" emptyHint="Nothing unusual was detected for these filters in the last 30 days.">
        <div className="space-y-6">
          {Object.entries(groups).map(([day, items]) => (
            <section key={day}>
              <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{day}</h2>
              <ol className="relative space-y-3 before:absolute before:bottom-0 before:left-3 before:top-0 before:w-px before:bg-border">
                {items.map((a) => <AnomalyItem key={a.id} a={a} writable={canWrite(me?.role)} onUpdate={(s) => update(a.id, s)} />)}
              </ol>
            </section>
          ))}
        </div>
      </DataState>
    </div>
  );
}
