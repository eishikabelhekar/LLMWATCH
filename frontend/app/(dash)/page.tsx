"use client";

import { BarList, CostLatencyScatter, Histogram, SplitBars, TimeChart } from "@/components/charts";
import { Kpi } from "@/components/kpi";
import { DataState } from "@/components/states";
import { Card, CardBody, CardHeader } from "@/components/ui/primitives";
import { fmtCompact, fmtMs, fmtNum, fmtPct, fmtUSD } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

export default function OverviewPage() {
  const { query } = useFilters();
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/analytics/overview", query);
  const { data: opts } = useApi<any>("/api/v1/analytics/filters");
  const k = d?.kpis, ch = d?.changes ?? {};
  return (
    <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && k.total_requests === 0}
      emptyTitle="No requests in this range" emptyHint="Send telemetry with the llmwatch SDK, widen the date range, or clear filters.">
      {d && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
            <Kpi label="Total API requests" value={fmtNum(k.total_requests)} change={ch.total_requests} goodWhen="neutral" />
            <Kpi label="Total estimated cost" value={fmtUSD(k.total_cost, 2)} change={ch.total_cost}
              hint={k.unknown_cost_requests ? `${k.unknown_cost_requests} requests have no matching price and are excluded` : undefined} />
            <Kpi label="Avg cost / request" value={fmtUSD(k.avg_cost_per_request)} change={ch.avg_cost_per_request} />
            <Kpi label="P50 latency" value={fmtMs(k.p50_latency_ms)} change={ch.p50_latency_ms} />
            <Kpi label="P95 latency" value={fmtMs(k.p95_latency_ms)} change={ch.p95_latency_ms} />
            <Kpi label="P99 latency" value={fmtMs(k.p99_latency_ms)} change={ch.p99_latency_ms} />
            <Kpi label="Input tokens" value={fmtCompact(k.input_tokens)} change={ch.input_tokens} goodWhen="neutral" />
            <Kpi label="Output tokens" value={fmtCompact(k.output_tokens)} change={ch.output_tokens} goodWhen="neutral" />
            <Kpi label="Error rate" value={fmtPct(k.error_rate, 2)} change={ch.error_rate} />
            <Kpi label="Success rate" value={fmtPct(k.success_rate, 2)} change={ch.success_rate} goodWhen="up" />
          </div>
          {k.unknown_cost_requests > 0 && (
            <p className="text-xs text-muted-foreground">{fmtNum(k.unknown_cost_requests)} requests use models without a price in the registry; their cost is shown as unknown, not $0. {k.active_models} models across {k.active_providers} providers are active.</p>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card><CardHeader title="Spending over time" description={`Estimated cost per ${d.bucket}`} />
              <CardBody><TimeChart kind="bar" data={d.timeseries} bucket={d.bucket} series={[{ key: "cost", label: "Cost" }]} yFormat={(v) => fmtUSD(v, v < 1 ? 2 : 0)} /></CardBody></Card>
            <Card><CardHeader title="Request volume" description={`Requests per ${d.bucket}`} />
              <CardBody><TimeChart kind="area" data={d.timeseries} bucket={d.bucket} series={[{ key: "requests", label: "Requests" }]} yFormat={(v) => fmtCompact(v)} /></CardBody></Card>
            <Card><CardHeader title="Latency trends" description="Percentiles computed from raw requests in each bucket" />
              <CardBody><TimeChart data={d.timeseries} bucket={d.bucket} series={[{ key: "p50", label: "P50" }, { key: "p95", label: "P95" }, { key: "p99", label: "P99" }]} yFormat={(v) => fmtMs(v)} /></CardBody></Card>
            <Card><CardHeader title="Latency distribution" description="End-to-end latency, all requests" />
              <CardBody><Histogram data={d.latency_histogram} /></CardBody></Card>
            <Card><CardHeader title="Cost by provider" />
              <CardBody><BarList items={d.cost_by_provider.map((p: any) => ({ label: p.provider, value: p.cost, sub: `${fmtNum(p.requests)} req` }))} format={(v) => fmtUSD(v, 2)} /></CardBody></Card>
            <Card><CardHeader title="Token usage by model" />
              <CardBody><SplitBars parts={["Input", "Output"]} format={fmtCompact}
                items={d.tokens_by_model.slice(0, 8).map((m: any) => ({ label: `${m.model}`, values: [m.input_tokens, m.output_tokens] }))} /></CardBody></Card>
            <Card><CardHeader title="Error rate trend" />
              <CardBody><TimeChart data={d.timeseries} bucket={d.bucket} series={[{ key: "error_rate", label: "Error rate" }]} yFormat={(v) => fmtPct(v, 1)} /></CardBody></Card>
            <Card><CardHeader title="Cost vs latency" description="Sample of up to 600 priced requests, by provider" />
              <CardBody><CostLatencyScatter points={d.cost_latency_scatter} categories={opts?.providers ?? []} catKey="provider" fmtCost={(v) => fmtUSD(v, 4)} /></CardBody></Card>
          </div>
        </div>
      )}
    </DataState>
  );
}
