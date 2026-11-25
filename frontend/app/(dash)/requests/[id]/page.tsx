"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { DataState } from "@/components/states";
import { Badge, Card, CardBody, CardHeader, Table, Td, Th } from "@/components/ui/primitives";
import { fmtDate, fmtMs, fmtNum, fmtUSD } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex justify-between gap-4 border-b border-border/60 py-2 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="num text-right font-medium">{v}</span></div>;
}

export default function RequestDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: r, loading, error, reload } = useApi<any>(`/api/v1/requests/${id}`);
  return (
    <div className="space-y-4">
      <Link href="/requests" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" /> Request Explorer</Link>
      <DataState loading={loading} error={error} onRetry={reload}>
        {r && (
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader title={<span className="font-mono">{r.request_id ?? r.id}</span>} description={fmtDate(r.timestamp, true)}
                action={r.status === "success" ? <Badge variant="success">success</Badge> : <Badge variant="danger">{r.error_type}</Badge>} />
              <CardBody className="grid gap-x-8 md:grid-cols-2">
                <div>
                  <Row k="Provider" v={r.provider} /><Row k="Model" v={r.model} /><Row k="Project" v={r.project} />
                  <Row k="Application" v={r.application ?? "—"} /><Row k="Endpoint" v={r.endpoint ?? "—"} /><Row k="HTTP status" v={r.http_status ?? "—"} />
                  <Row k="Trace ID" v={<span className="font-mono text-xs">{r.trace_id ?? "—"}</span>} /><Row k="Event ID" v={<span className="font-mono text-xs">{r.event_id}</span>} />
                </div>
                <div>
                  <Row k="Latency (end-to-end)" v={fmtMs(r.latency_ms)} /><Row k="Time to first token" v={r.is_streaming ? fmtMs(r.time_to_first_token_ms) : "not streaming"} />
                  <Row k="Input tokens" v={fmtNum(r.input_tokens)} /><Row k="Cached input tokens" v={fmtNum(r.cached_tokens)} /><Row k="Output tokens" v={fmtNum(r.output_tokens)} />
                  <Row k="Estimated cost" v={r.estimated_cost == null ? <Badge variant="warning">unknown price</Badge> : fmtUSD(r.estimated_cost, 8)} />
                  <Row k="Confirmed cost" v={r.confirmed_cost == null ? "not reported" : fmtUSD(r.confirmed_cost, 8)} />
                </div>
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Pricing version applied" />
              <CardBody>
                {r.pricing ? (<>
                  <Row k="Version" v={<>{r.pricing.version} {r.pricing.is_example && <Badge variant="warning">example</Badge>}</>} />
                  <Row k="Input / 1M" v={fmtUSD(r.pricing.input_per_mtok, 4)} /><Row k="Cached input / 1M" v={r.pricing.cached_input_per_mtok == null ? "= input" : fmtUSD(r.pricing.cached_input_per_mtok, 4)} />
                  <Row k="Output / 1M" v={fmtUSD(r.pricing.output_per_mtok, 4)} />
                  {r.pricing.source_url && <a className="mt-2 block truncate text-xs text-primary" href={r.pricing.source_url} target="_blank" rel="noreferrer noopener">{r.pricing.source_url}</a>}
                </>) : <p className="text-sm text-muted-foreground">No price applied at this timestamp. Add a version in Settings → Pricing registry.</p>}
              </CardBody>
            </Card>
            <Card className="lg:col-span-2">
              <CardHeader title="Metadata" description="Redacted before storage. Treat as untrusted data." />
              <CardBody><pre className="max-h-80 overflow-auto rounded-md bg-muted p-3 text-xs">{JSON.stringify(r.metadata, null, 2)}</pre></CardBody>
            </Card>
            <Card>
              <CardHeader title="Trace" description={r.trace_id ? "Other calls with the same trace ID" : "No trace ID"} />
              {r.trace.length > 0 && (
                <Table><thead><tr><Th>Time</Th><Th>Model</Th><Th className="text-right">Latency</Th></tr></thead>
                  <tbody>{r.trace.map((t: any) => (
                    <tr key={t.id} className={t.id === r.id ? "bg-primary/5" : ""}>
                      <Td><Link href={`/requests/${t.id}`} className="text-primary hover:underline">{new Date(t.timestamp).toLocaleTimeString()}</Link></Td>
                      <Td>{t.model}</Td><Td className="text-right">{fmtMs(t.latency_ms)}</Td>
                    </tr>))}</tbody></Table>
              )}
            </Card>
          </div>
        )}
      </DataState>
    </div>
  );
}
