"use client";

import { Histogram, TimeChart } from "@/components/charts";
import { Kpi } from "@/components/kpi";
import { DataState } from "@/components/states";
import { Card, CardBody, CardHeader, Table, Td, Th } from "@/components/ui/primitives";
import { fmtCompact, fmtNum, fmtPct } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

function UsageTable({ rows, labelKey }: { rows: any[]; labelKey: "model" | "application" }) {
  return (
    <Table>
      <thead><tr><Th>{labelKey === "model" ? "Model" : "Application"}</Th><Th className="text-right">Requests</Th><Th className="text-right">Input</Th><Th className="text-right">Output</Th><Th className="text-right">Cached</Th><Th className="text-right">Avg in / out</Th><Th className="text-right">Cache hit</Th></tr></thead>
      <tbody>{rows.map((r, i) => (
        <tr key={i} className="hover:bg-muted/40">
          <Td className="font-medium">{r[labelKey] ?? "unlabelled"}{labelKey === "model" && <span className="ml-1 text-xs font-normal text-muted-foreground">{r.provider}</span>}</Td>
          <Td className="text-right">{fmtNum(r.requests)}</Td><Td className="text-right">{fmtCompact(r.input_tokens)}</Td><Td className="text-right">{fmtCompact(r.output_tokens)}</Td>
          <Td className="text-right">{fmtCompact(r.cached_tokens)}</Td><Td className="text-right">{fmtNum(r.avg_input)} / {fmtNum(r.avg_output)}</Td><Td className="text-right">{fmtPct(r.cache_hit_ratio, 0)}</Td>
        </tr>))}</tbody>
    </Table>
  );
}

export default function TokensPage() {
  const { query } = useFilters();
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/analytics/tokens", query);
  const s = d?.summary;
  return (
    <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && !d.timeseries.length}>
      {d && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Kpi label="Input tokens" value={fmtCompact(s.input_tokens)} />
            <Kpi label="Output tokens" value={fmtCompact(s.output_tokens)} />
            <Kpi label="Cached input tokens" value={fmtCompact(s.cached_tokens)} hint="Subset of input tokens billed at cached rates" />
            <Kpi label="Avg input / request" value={fmtNum(s.avg_input)} />
            <Kpi label="Avg output / request" value={fmtNum(s.avg_output)} />
            <Kpi label="P95 tokens / request" value={fmtNum(s.p95_total)} />
          </div>
          <Card>
            <CardHeader title="Tokens over time" description="Cached tokens are part of input and shown separately in the tables below" />
            <CardBody><TimeChart kind="bar" stacked data={d.timeseries} bucket={d.bucket} height={260} yFormat={fmtCompact}
              series={[{ key: "input_tokens", label: "Input" }, { key: "output_tokens", label: "Output" }]} /></CardBody>
          </Card>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2"><CardHeader title="By application" /><UsageTable rows={d.by_application} labelKey="application" /></Card>
            <Card><CardHeader title="Tokens per request" description="Input + output" /><CardBody><Histogram data={d.distribution} /></CardBody></Card>
          </div>
          <Card><CardHeader title="By model" /><UsageTable rows={d.by_model} labelKey="model" /></Card>
        </div>
      )}
    </DataState>
  );
}
