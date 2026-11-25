"use client";

import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter,
  ScatterChart, Tooltip, XAxis, YAxis, ZAxis,
} from "recharts";
import { fmtTick } from "@/lib/format";
import { useChartColors } from "@/lib/hooks";
import { cn } from "@/lib/utils";

export type Series = { key: string; label: string; color?: string };

function TooltipBox({ title, rows }: { title?: string; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <div className="pointer-events-none min-w-[150px] rounded-md border bg-card/95 px-3 py-2 text-xs shadow-lg backdrop-blur">
      {title && <div className="mb-1 font-medium text-foreground">{title}</div>}
      {rows.map((r) => (
        <div key={r.label} className="flex items-center justify-between gap-4 py-0.5">
          <span className="flex items-center gap-1.5 text-muted-foreground">
            {r.color && <span className="h-2 w-2 rounded-full" style={{ background: r.color }} />}{r.label}
          </span>
          <span className="num font-medium text-foreground">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  if (items.length < 2) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label="Legend">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5"><span className="h-2 w-3 rounded-sm" style={{ background: i.color }} />{i.label}</span>
      ))}
    </div>
  );
}

const axisProps = (ink: string, axis: string) => ({ tick: { fill: ink, fontSize: 11 }, axisLine: { stroke: axis }, tickLine: false as const });

export function TimeChart({ data, series, kind = "line", yFormat = (v: number) => String(v), bucket, height = 220, stacked, threshold }: {
  data: any[]; series: Series[]; kind?: "line" | "bar" | "area"; yFormat?: (v: number) => string; bucket?: string; height?: number;
  stacked?: boolean; threshold?: { value: number; label: string };
}) {
  const c = useChartColors();
  const colored = series.map((s, i) => ({ ...s, color: s.color ?? c.series[i] }));
  const common = { data, margin: { top: 6, right: 8, left: 0, bottom: 0 } };
  const xa = <XAxis dataKey="ts" tickFormatter={(v) => fmtTick(v, bucket)} minTickGap={28} {...axisProps(c.ink, c.axis)} />;
  const ya = <YAxis tickFormatter={yFormat} width={58} {...axisProps(c.ink, c.axis)} axisLine={false} />;
  const grid = <CartesianGrid vertical={false} stroke={c.grid} />;
  const tip = (
    <Tooltip cursor={kind === "bar" ? { fill: c.grid, opacity: 0.4 } : { stroke: c.axis, strokeDasharray: "3 3" }}
      content={({ active, payload, label }) => active && payload?.length ? (
        <TooltipBox title={new Date(label).toLocaleString("en-US", bucket === "hour" ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" } : { weekday: "short", month: "short", day: "numeric" })}
          rows={payload.map((p: any) => ({ label: colored.find((s) => s.key === p.dataKey)?.label ?? p.dataKey, value: p.value == null ? "—" : yFormat(p.value), color: p.color }))} />
      ) : null} />
  );
  const ref = threshold && <ReferenceLine y={threshold.value} stroke={c.series[7]} strokeDasharray="4 4" label={{ value: threshold.label, fill: c.ink, fontSize: 10, position: "insideTopRight" }} />;
  return (
    <div>
      <Legend items={colored.map((s) => ({ label: s.label, color: s.color! }))} />
      <div style={{ height }} role="img" aria-label={`${series.map((s) => s.label).join(", ")} over time`}>
        <ResponsiveContainer>
          {kind === "bar" ? (
            <BarChart {...common} barCategoryGap="18%">
              {grid}{xa}{ya}{tip}{ref}
              {colored.map((s, i) => <Bar key={s.key} dataKey={s.key} fill={s.color} stackId={stacked ? "a" : undefined} stroke={stacked ? c.surface : undefined} strokeWidth={stacked ? 1 : 0}
                radius={!stacked || i === colored.length - 1 ? [4, 4, 0, 0] : 0} maxBarSize={36} isAnimationActive={false} />)}
            </BarChart>
          ) : kind === "area" ? (
            <AreaChart {...common}>
              {grid}{xa}{ya}{tip}{ref}
              {colored.map((s) => <Area key={s.key} type="monotone" dataKey={s.key} stroke={s.color} fill={s.color} fillOpacity={0.12} strokeWidth={2} stackId={stacked ? "a" : undefined} dot={false} isAnimationActive={false} />)}
            </AreaChart>
          ) : (
            <LineChart {...common}>
              {grid}{xa}{ya}{tip}{ref}
              {colored.map((s) => <Line key={s.key} type="monotone" dataKey={s.key} stroke={s.color} strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: c.surface, strokeWidth: 2 }} connectNulls isAnimationActive={false} />)}
            </LineChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Histogram over pre-bucketed counts (single hue: magnitude). */
export function Histogram({ data, height = 200, color, valueLabel = "Requests" }: { data: { bucket: string; count: number }[]; height?: number; color?: string; valueLabel?: string }) {
  const c = useChartColors();
  return (
    <div style={{ height }} role="img" aria-label="Distribution histogram">
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 6, right: 8, left: 0, bottom: 0 }} barCategoryGap="8%">
          <CartesianGrid vertical={false} stroke={c.grid} />
          <XAxis dataKey="bucket" interval="preserveStartEnd" minTickGap={6} tickFormatter={(b: string) => b.split("–")[0]} {...axisProps(c.ink, c.axis)} />
          <YAxis width={44} {...axisProps(c.ink, c.axis)} axisLine={false} />
          <Tooltip cursor={{ fill: c.grid, opacity: 0.4 }} content={({ active, payload }) => active && payload?.length ? (
            <TooltipBox title={(payload[0].payload as any).bucket} rows={[{ label: valueLabel, value: Number(payload[0].value).toLocaleString() }]} />) : null} />
          <Bar dataKey="count" fill={color ?? c.series[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal magnitude bars in HTML: readable labels, direct values, single hue. */
export function BarList({ items, format, max }: { items: { label: string; value: number | null; sub?: string; href?: string }[]; format: (v: number) => string; max?: number }) {
  const top = max ?? Math.max(1e-12, ...items.map((i) => i.value ?? 0));
  return (
    <ul className="space-y-2.5">
      {items.map((i) => (
        <li key={i.label} className="group">
          <div className="mb-1 flex items-baseline justify-between gap-3 text-xs">
            <span className="truncate font-medium" title={i.label}>{i.label}{i.sub && <span className="ml-2 font-normal text-muted-foreground">{i.sub}</span>}</span>
            <span className="num shrink-0 text-muted-foreground">{i.value == null ? "unknown" : format(i.value)}</span>
          </div>
          <div className="h-2 w-full rounded-full bg-muted">
            <div className="h-2 rounded-full bg-primary transition-all group-hover:bg-accent" style={{ width: `${Math.max(1.5, ((i.value ?? 0) / top) * 100)}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Stacked horizontal bars for two-part totals (e.g. input vs output tokens). */
export function SplitBars({ items, parts, format }: { items: { label: string; values: number[] }[]; parts: string[]; format: (v: number) => string }) {
  const c = useChartColors();
  const top = Math.max(1, ...items.map((i) => i.values.reduce((a, b) => a + b, 0)));
  return (
    <div>
      <Legend items={parts.map((p, k) => ({ label: p, color: c.series[k] }))} />
      <ul className="space-y-2.5">
        {items.map((i) => {
          const total = i.values.reduce((a, b) => a + b, 0);
          return (
            <li key={i.label} title={parts.map((p, k) => `${p}: ${format(i.values[k])}`).join(" · ")}>
              <div className="mb-1 flex justify-between text-xs"><span className="truncate font-medium">{i.label}</span><span className="num text-muted-foreground">{format(total)}</span></div>
              <div className="flex h-2 w-full gap-[2px] overflow-hidden rounded-full bg-muted" style={{ width: `${Math.max(2, (total / top) * 100)}%` }}>
                {i.values.map((v, k) => <div key={k} className="h-full first:rounded-l-full last:rounded-r-full" style={{ width: `${(v / Math.max(1, total)) * 100}%`, background: c.series[k] }} />)}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Scatter of cost vs latency, colored by a stable category list (identity). */
export function CostLatencyScatter({ points, categories, catKey, height = 260, fmtCost }: {
  points: any[]; categories: string[]; catKey: string; height?: number; fmtCost: (v: number) => string;
}) {
  const c = useChartColors();
  const cats = categories.slice(0, 8);
  const colorOf = (k: string) => { const i = cats.indexOf(k); return i >= 0 ? c.series[i] : c.ink; };
  const pos = points.filter((p) => p.cost > 0);
  return (
    <div>
      <Legend items={[...new Set(pos.map((p) => p[catKey]))].sort((a, b) => cats.indexOf(a) - cats.indexOf(b)).map((k) => ({ label: k, color: colorOf(k) }))} />
      <div style={{ height }} role="img" aria-label="Cost versus latency scatter">
        <ResponsiveContainer>
          <ScatterChart margin={{ top: 6, right: 12, left: 0, bottom: 4 }}>
            <CartesianGrid stroke={c.grid} />
            <XAxis type="number" dataKey="cost" name="Cost" scale="log" domain={["auto", "auto"]} tickFormatter={(v) => fmtCost(v)} {...axisProps(c.ink, c.axis)} />
            <YAxis type="number" dataKey="latency_ms" name="Latency" width={52} tickFormatter={(v) => `${(v / 1000).toFixed(0)}s`} {...axisProps(c.ink, c.axis)} axisLine={false} />
            <ZAxis range={[36, 36]} />
            <Tooltip cursor={{ strokeDasharray: "3 3" }} content={({ active, payload }) => active && payload?.length ? (() => {
              const p = payload[0].payload as any;
              return <TooltipBox title={`${p.provider}/${p.model}`} rows={[{ label: "Cost", value: fmtCost(p.cost) }, { label: "Latency", value: `${Math.round(p.latency_ms)} ms` }, { label: "Status", value: p.status }]} />;
            })() : null} />
            <Scatter data={pos} isAnimationActive={false}>
              {pos.map((p, i) => <Cell key={i} fill={colorOf(p[catKey])} fillOpacity={0.7} stroke={c.surface} strokeWidth={1} />)}
            </Scatter>
          </ScatterChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function ParetoChart({ models, height = 300, fmtCost }: { models: any[]; height?: number; fmtCost: (v: number) => string }) {
  const c = useChartColors();
  const pts = models.filter((m) => m.avg_cost != null && m.avg_cost > 0 && m.p95_ms != null).map((m) => ({ ...m, x: m.avg_cost }));
  const zero = models.filter((m) => m.avg_cost === 0).map((m) => m.model);
  const frontier = pts.filter((p) => p.pareto_optimal).sort((a, b) => a.x - b.x);
  return (
    <div>
      <Legend items={[{ label: "Pareto-efficient", color: c.series[6] }, { label: "Dominated", color: c.ink }]} />
      <div style={{ height }} role="img" aria-label="Average cost versus P95 latency per model">
        <ResponsiveContainer>
          <ScatterChart margin={{ top: 10, right: 24, left: 0, bottom: 4 }}>
            <CartesianGrid stroke={c.grid} />
            <XAxis type="number" dataKey="x" name="Avg cost" scale="log" domain={[(d: number) => d / 2, (d: number) => d * 2]} allowDataOverflow tickFormatter={(v) => fmtCost(v)} {...axisProps(c.ink, c.axis)}
              label={{ value: "Avg cost / request (log)", fill: c.ink, fontSize: 11, position: "insideBottom", offset: -2 }} height={40} />
            <YAxis type="number" dataKey="p95_ms" name="P95" width={56} domain={[0, (d: number) => Math.ceil(d * 1.15)]} tickFormatter={(v) => `${(v / 1000).toFixed(1)}s`} {...axisProps(c.ink, c.axis)} axisLine={false} />
            <ZAxis range={[90, 90]} />
            <Tooltip content={({ active, payload }) => active && payload?.length ? (() => {
              const p = payload[0].payload as any;
              return <TooltipBox title={`${p.provider}/${p.model}`} rows={[{ label: "Avg cost", value: fmtCost(p.avg_cost) }, { label: "P95", value: `${Math.round(p.p95_ms)} ms` },
                { label: "Success", value: `${(p.success_rate * 100).toFixed(1)}%` }, { label: "Quality", value: p.quality_score == null ? "not recorded" : p.quality_score.toFixed(2) }]} />;
            })() : null} />
            <Scatter data={frontier} line={{ stroke: c.series[6], strokeWidth: 2, strokeDasharray: "5 4" }} shape={() => <g />} isAnimationActive={false} legendType="none" />
            <Scatter data={pts} isAnimationActive={false} shape={(props: any) => (
              <g>
                <circle cx={props.cx} cy={props.cy} r={6} fill={props.payload.pareto_optimal ? c.series[6] : c.ink} stroke={c.surface} strokeWidth={2} />
                <text x={props.cx} y={props.cy - 11} textAnchor="middle" fill={c.ink} fontSize={10}>{props.payload.model}</text>
              </g>
            )} />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      {zero.length > 0 && <p className="mt-1 text-[11px] text-muted-foreground">Not plotted on the log axis (zero API cost, e.g. local inference): {zero.join(", ")}. Infrastructure cost is not tracked.</p>}
    </div>
  );
}

export function Sparkline({ values, className }: { values: number[]; className?: string }) {
  if (values.length < 2) return null;
  const max = Math.max(...values), min = Math.min(...values);
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 100},${30 - ((v - min) / Math.max(1e-9, max - min)) * 28}`).join(" ");
  return <svg viewBox="0 0 100 32" preserveAspectRatio="none" className={cn("h-8 w-full text-primary", className)} aria-hidden><polyline points={pts} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" /></svg>;
}
