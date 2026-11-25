"use client";

import Link from "next/link";
import { useState } from "react";
import { Histogram, TimeChart } from "@/components/charts";
import { Kpi } from "@/components/kpi";
import { DataState } from "@/components/states";
import { Badge, Card, CardBody, CardHeader, Input, Table, Td, Th } from "@/components/ui/primitives";
import { fmtDate, fmtMs, fmtNum, fmtPct, fmtUSD } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

export default function LatencyPage() {
  const { query } = useFilters();
  const [threshold, setThreshold] = useState<number>(5000);
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/analytics/latency", { ...query, threshold_ms: threshold || undefined });
  const s = d?.summary;
  return (
    <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && !s?.count}>
      {d && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
            <Kpi label="Average" value={fmtMs(s.avg_ms)} />
            <Kpi label="P50" value={fmtMs(s.p50_ms)} />
            <Kpi label="P90" value={fmtMs(s.p90_ms)} />
            <Kpi label="P95" value={fmtMs(s.p95_ms)} />
            <Kpi label="P99" value={fmtMs(s.p99_ms)} />
            <Kpi label="TTFT P50" value={fmtMs(d.ttft.p50_ms)} hint={`${fmtNum(d.ttft.count)} streaming requests`} />
            <Kpi label="TTFT P95" value={fmtMs(d.ttft.p95_ms)} />
            <Kpi label="Output tokens/s (median)" value={d.tps.avg == null ? "—" : fmtNum(d.tps.avg, 0)} hint="Generation throughput (excludes TTFT for streaming)" />
          </div>
          <Card>
            <CardHeader title="Latency percentiles over time" description="P50 / P90 / P95 / P99 per bucket, end-to-end"
              action={<label className="flex items-center gap-2 text-xs text-muted-foreground">Threshold
                <Input type="number" min={0} step={500} className="h-8 w-24" value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} aria-label="Latency threshold in ms" /> ms</label>} />
            <CardBody>
              <TimeChart data={d.timeseries} bucket={d.bucket} height={260} yFormat={(v) => fmtMs(v)}
                series={[{ key: "p50", label: "P50" }, { key: "p90", label: "P90" }, { key: "p95", label: "P95" }, { key: "p99", label: "P99" }]}
                threshold={threshold ? { value: threshold, label: `${fmtMs(threshold)} threshold` } : undefined} />
              {d.threshold && (
                <p className="mt-2 text-xs text-muted-foreground">
                  <Badge variant={d.threshold.breach_rate > 0.05 ? "danger" : "success"}>{fmtPct(d.threshold.breach_rate, 2)}</Badge>{" "}
                  of requests ({fmtNum(d.threshold.breaches)}) exceeded {fmtMs(d.threshold.threshold_ms)}. Create a P95 alert under Budget and Alerts to be notified.
                </p>
              )}
            </CardBody>
          </Card>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card><CardHeader title="End-to-end latency histogram" /><CardBody><Histogram data={d.histogram} /></CardBody></Card>
            <Card><CardHeader title="Time to first token" description="Streaming requests only" />
              <CardBody>{d.ttft_histogram.length ? <Histogram data={d.ttft_histogram} /> : <p className="py-16 text-center text-xs text-muted-foreground">No streaming requests in range.</p>}</CardBody></Card>
          </div>
          <Card>
            <CardHeader title="Model latency comparison" description="Sorted by P95" />
            <Table>
              <thead><tr><Th>Model</Th><Th className="text-right">Requests</Th><Th className="text-right">Avg</Th><Th className="text-right">P50</Th><Th className="text-right">P90</Th><Th className="text-right">P95</Th><Th className="text-right">P99</Th><Th className="text-right">TTFT P50</Th><Th className="text-right">Tokens/s (p50)</Th></tr></thead>
              <tbody>{d.by_model.map((m: any) => (
                <tr key={m.provider + m.model} className="hover:bg-muted/40">
                  <Td><span className="font-medium">{m.model}</span> <span className="text-xs text-muted-foreground">{m.provider}</span></Td>
                  <Td className="text-right">{fmtNum(m.count)}</Td><Td className="text-right">{fmtMs(m.avg_ms)}</Td><Td className="text-right">{fmtMs(m.p50_ms)}</Td>
                  <Td className="text-right">{fmtMs(m.p90_ms)}</Td><Td className="text-right font-medium">{fmtMs(m.p95_ms)}</Td><Td className="text-right">{fmtMs(m.p99_ms)}</Td>
                  <Td className="text-right">{fmtMs(m.ttft_p50_ms)}</Td><Td className="text-right">{m.tps_avg == null ? "—" : fmtNum(m.tps_avg)}</Td>
                </tr>))}</tbody>
            </Table>
          </Card>
          <Card>
            <CardHeader title="Slowest requests" />
            <Table>
              <thead><tr><Th>Time</Th><Th>Model</Th><Th>Application</Th><Th className="text-right">Latency</Th><Th className="text-right">TTFT</Th><Th className="text-right">Tokens in/out</Th><Th className="text-right">Cost</Th><Th>Status</Th></tr></thead>
              <tbody>{d.slowest.map((r: any) => (
                <tr key={r.id} className="hover:bg-muted/40">
                  <Td><Link className="text-primary hover:underline" href={`/requests/${r.id}`}>{fmtDate(r.timestamp, true)}</Link></Td>
                  <Td>{r.model}</Td><Td className="text-muted-foreground">{r.application ?? "—"}</Td>
                  <Td className="text-right font-medium">{fmtMs(r.latency_ms)}</Td><Td className="text-right">{fmtMs(r.ttft_ms)}</Td>
                  <Td className="text-right">{fmtNum(r.input_tokens)} / {fmtNum(r.output_tokens)}</Td><Td className="text-right">{fmtUSD(r.cost)}</Td>
                  <Td><Badge variant={r.status === "success" ? "success" : "danger"}>{r.status}</Badge></Td>
                </tr>))}</tbody>
            </Table>
          </Card>
        </div>
      )}
    </DataState>
  );
}
