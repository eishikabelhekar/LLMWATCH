"use client";

import Link from "next/link";
import { useState } from "react";
import { BarList, TimeChart } from "@/components/charts";
import { Kpi } from "@/components/kpi";
import { DataState } from "@/components/states";
import { Badge, Card, CardBody, CardHeader, Progress, Table, Tabs, Td, Th } from "@/components/ui/primitives";
import { fmtDate, fmtNum, fmtPct, fmtUSD } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

export default function CostPage() {
  const { query } = useFilters();
  const [period, setPeriod] = useState<"daily" | "weekly" | "monthly">("daily");
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/analytics/cost", query);
  const fc = d?.forecast;
  return (
    <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && !d.daily.length && !d.budgets.length}>
      {d && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Kpi label="Total cost (range)" value={fmtUSD(d.summary.total_cost, 2)} hint="Confirmed billing where available, otherwise estimated" />
            <Kpi label="Estimated" value={fmtUSD(d.summary.estimated_cost, 2)} />
            <Kpi label="Provider-confirmed" value={d.summary.confirmed_cost == null ? "Not reported" : fmtUSD(d.summary.confirmed_cost, 2)} />
            <Kpi label="Avg cost / request" value={fmtUSD(d.summary.avg_cost_per_request)} />
            <Kpi label="Unknown-price requests" value={fmtNum(d.summary.unknown_cost_requests)} hint="Excluded from totals — add a price in Settings → Pricing registry" />
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader title="Spending" description="Estimated cost by period"
                action={<Tabs value={period} onChange={setPeriod} options={[{ value: "daily", label: "Daily" }, { value: "weekly", label: "Weekly" }, { value: "monthly", label: "Monthly" }]} />} />
              <CardBody><TimeChart kind="bar" data={d[period]} bucket="day" series={[{ key: "cost", label: "Cost" }]} height={260} yFormat={(v) => fmtUSD(v, v < 1 ? 2 : 0)} /></CardBody>
            </Card>
            <Card>
              <CardHeader title={`Forecast · ${fc?.month ?? ""}`} description={fc?.method === "insufficient_data" ? "Not enough history" : `${fc?.method.replaceAll("_", " ")} · ${fc?.confidence} confidence`} />
              <CardBody className="space-y-3">
                <div><div className="text-xs text-muted-foreground">Month to date</div><div className="num text-2xl font-semibold">{fmtUSD(fc?.month_to_date, 2)}</div></div>
                <div><div className="text-xs text-muted-foreground">Projected month total</div>
                  <div className="num text-2xl font-semibold text-accent">{fc?.projected_total == null ? "—" : fmtUSD(fc.projected_total, 2)}</div>
                  {fc?.low != null && <div className="num text-xs text-muted-foreground">95% range {fmtUSD(fc.low, 2)} – {fmtUSD(fc.high, 2)}</div>}</div>
                <p className="text-[11px] text-muted-foreground">Based on {fc?.daily_points} full days of spend; {fc?.days_remaining} days remaining. Forecasts assume current traffic patterns continue.</p>
              </CardBody>
            </Card>
          </div>
          <Card>
            <CardHeader title="Budget utilization" action={<Link href="/budgets" className="text-xs text-primary">Manage budgets</Link>} />
            <CardBody className="space-y-4">
              {!d.budgets.length && <p className="text-xs text-muted-foreground">No budgets yet.</p>}
              {d.budgets.map((b: any) => {
                const u = b.utilization ?? 0;
                return (
                  <div key={b.budget_id}>
                    <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2 text-sm">
                      <span className="font-medium">{b.name} <span className="text-xs font-normal text-muted-foreground">{b.period} · {b.period_key}</span></span>
                      <span className="num text-xs text-muted-foreground">{fmtUSD(b.spent, 2)} / {fmtUSD(b.amount, 2)} · <b className="text-foreground">{fmtPct(u, 0)}</b>
                        {b.forecast_over_budget && <Badge variant="danger" className="ml-2">Forecast {fmtUSD(b.forecast_total, 0)}</Badge>}</span>
                    </div>
                    <Progress value={u} tone={u >= 1 ? "danger" : u >= 0.8 ? "warning" : "primary"} />
                  </div>
                );
              })}
            </CardBody>
          </Card>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card><CardHeader title="Cost per project" /><CardBody><BarList items={d.by_project.map((p: any) => ({ label: p.project, value: p.cost, sub: `${fmtNum(p.requests)} req` }))} format={(v) => fmtUSD(v, 2)} /></CardBody></Card>
            <Card><CardHeader title="Cost per provider" /><CardBody><BarList items={d.by_provider.map((p: any) => ({ label: p.provider, value: p.cost, sub: p.share != null ? fmtPct(p.share, 0) : undefined }))} format={(v) => fmtUSD(v, 2)} /></CardBody></Card>
          </div>
          <Card>
            <CardHeader title="Cost per model" />
            <Table>
              <thead><tr><Th>Model</Th><Th className="text-right">Requests</Th><Th className="text-right">Total</Th><Th className="text-right">Share</Th><Th className="text-right">Avg / request</Th><Th className="text-right">Unknown price</Th></tr></thead>
              <tbody>{d.by_model.map((m: any) => (
                <tr key={m.provider + m.model} className="hover:bg-muted/40">
                  <Td><span className="font-medium">{m.model}</span> <span className="text-xs text-muted-foreground">{m.provider}</span></Td>
                  <Td className="text-right">{fmtNum(m.requests)}</Td><Td className="text-right font-medium">{m.unknown_cost_requests === m.requests ? "unknown" : fmtUSD(m.cost, 2)}</Td>
                  <Td className="text-right">{fmtPct(m.share, 1)}</Td><Td className="text-right">{fmtUSD(m.avg_cost)}</Td>
                  <Td className="text-right">{m.unknown_cost_requests ? <Badge variant="warning">{fmtNum(m.unknown_cost_requests)}</Badge> : "—"}</Td>
                </tr>))}</tbody>
            </Table>
          </Card>
          <Card>
            <CardHeader title="Most expensive requests" />
            <Table>
              <thead><tr><Th>Time</Th><Th>Model</Th><Th>Application</Th><Th className="text-right">Input</Th><Th className="text-right">Output</Th><Th className="text-right">Cost</Th></tr></thead>
              <tbody>{d.most_expensive.map((r: any) => (
                <tr key={r.id} className="hover:bg-muted/40">
                  <Td><Link className="text-primary hover:underline" href={`/requests/${r.id}`}>{fmtDate(r.timestamp, true)}</Link></Td><Td>{r.model}</Td>
                  <Td className="text-muted-foreground">{r.application ?? "—"}</Td><Td className="text-right">{fmtNum(r.input_tokens)}</Td><Td className="text-right">{fmtNum(r.output_tokens)}</Td>
                  <Td className="text-right font-medium">{fmtUSD(r.cost)}</Td>
                </tr>))}</tbody>
            </Table>
          </Card>
        </div>
      )}
    </DataState>
  );
}
