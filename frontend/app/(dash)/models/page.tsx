"use client";

import { ArrowUpDown, Info } from "lucide-react";
import { useMemo, useState } from "react";
import { ParetoChart } from "@/components/charts";
import { DataState } from "@/components/states";
import { Badge, Card, CardBody, CardHeader, Select, Table, Td, Th } from "@/components/ui/primitives";
import { fmtMs, fmtNum, fmtPct, fmtUSD } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

const COLS = [
  { key: "requests", label: "Requests", fmt: (v: any) => fmtNum(v) },
  { key: "avg_cost", label: "Avg cost", fmt: (v: any) => fmtUSD(v) },
  { key: "p50_ms", label: "P50", fmt: fmtMs },
  { key: "p95_ms", label: "P95", fmt: fmtMs },
  { key: "p99_ms", label: "P99", fmt: fmtMs },
  { key: "tokens_per_second", label: "Tokens/s (median)", fmt: (v: any) => fmtNum(v) },
  { key: "success_rate", label: "Success", fmt: (v: any) => fmtPct(v, 2) },
  { key: "quality_score", label: "Quality", fmt: (v: any) => (v == null ? "—" : v.toFixed(2)) },
];

export default function ModelsPage() {
  const { query, filters, setFilter } = useFilters();
  const { data: opts } = useApi<any>("/api/v1/analytics/filters");
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/analytics/models", query);
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 }>({ key: "requests", dir: -1 });
  const rows = useMemo(() => [...(d?.models ?? [])].sort((a, b) => ((a[sort.key] ?? -Infinity) - (b[sort.key] ?? -Infinity)) * sort.dir), [d, sort]);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted-foreground">Task / application</span>
        <Select aria-label="Application" value={filters.application ?? ""} onChange={(e) => setFilter({ application: e.target.value || undefined })}>
          <option value="">All applications</option>
          {opts?.applications?.map((a: string) => <option key={a}>{a}</option>)}
        </Select>
        <span className="text-xs text-muted-foreground">Compare models on the same workload for a fairer comparison.</span>
      </div>
      <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && !d.models.length}>
        {d && (
          <>
            <Card>
              <CardHeader title="Cost vs P95 latency" description="Highlighted points are Pareto-efficient: no other model is both cheaper and faster (P95). This ignores quality." />
              <CardBody><ParetoChart models={d.models} fmtCost={(v) => fmtUSD(v, 4)} /></CardBody>
            </Card>
            <Card>
              <CardHeader title="Model comparison" />
              <Table>
                <thead><tr><Th>Model</Th>
                  {COLS.map((c) => (
                    <Th key={c.key} className="text-right" aria-sort={sort.key === c.key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
                      <button className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setSort({ key: c.key, dir: sort.key === c.key ? (-sort.dir as 1 | -1) : -1 })}>
                        {c.label}<ArrowUpDown className="h-3 w-3" /></button>
                    </Th>))}
                  <Th>Frontier</Th></tr></thead>
                <tbody>{rows.map((m: any) => (
                  <tr key={m.provider + m.model} className="hover:bg-muted/40">
                    <Td><div className="font-medium">{m.model}</div><div className="text-xs text-muted-foreground">{m.provider} · {m.applications.join(", ") || "—"}</div></Td>
                    {COLS.map((c) => <Td key={c.key} className="text-right">{c.fmt(m[c.key])}{c.key === "quality_score" && m.quality_samples > 0 && <span className="ml-1 text-[10px] text-muted-foreground">n={m.quality_samples}</span>}</Td>)}
                    <Td>{m.pareto_optimal ? <Badge variant="success">Pareto-efficient</Badge> : <span className="text-xs text-muted-foreground">dominated</span>}</Td>
                  </tr>))}</tbody>
              </Table>
            </Card>
            <Card className="p-4 text-xs text-muted-foreground"><div className="flex gap-2"><Info className="h-4 w-4 shrink-0" /><ul className="space-y-1">{d.notes.map((n: string) => <li key={n}>{n}</li>)}</ul></div></Card>
          </>
        )}
      </DataState>
    </div>
  );
}
