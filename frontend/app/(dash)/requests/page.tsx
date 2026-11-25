"use client";

import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Download, Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, Input, Select, Table, Td, Th } from "@/components/ui/primitives";
import { downloadFile } from "@/lib/api";
import { fmtDate, fmtMs, fmtNum, fmtUSD } from "@/lib/format";
import { useApi, useFilters } from "@/lib/hooks";

const SORTABLE: Record<string, string> = { timestamp: "Time", latency_ms: "Latency", estimated_cost: "Cost", input_tokens: "Input", output_tokens: "Output" };

export default function RequestsPage() {
  const { query } = useFilters();
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState("timestamp");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [exporting, setExporting] = useState(false);
  useEffect(() => { const t = setTimeout(() => setDebounced(search), 300); return () => clearTimeout(t); }, [search]);
  useEffect(() => { setPage(1); }, [debounced, status, query, sort, order]);
  const q = { ...query, search: debounced || undefined, status: status || undefined, page, page_size: 50, sort, order };
  const { data: d, loading, error, reload } = useApi<any>("/api/v1/requests", q);

  const head = (key: string) => (
    <button className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => { if (sort === key) setOrder(order === "desc" ? "asc" : "desc"); else { setSort(key); setOrder("desc"); } }}>
      {SORTABLE[key]}{sort === key && (order === "desc" ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
    </button>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-sm">
          <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input aria-label="Search requests" placeholder="Request ID, trace ID, model or application" className="pl-8" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option><option value="success">Success</option><option value="error">Error</option>
        </Select>
        <Button variant="outline" size="sm" className="ml-auto" disabled={exporting} onClick={async () => {
          setExporting(true);
          try { await downloadFile("/api/v1/requests/export.csv", { ...query, search: debounced || undefined, status: status || undefined }, "llmwatch-requests.csv"); }
          finally { setExporting(false); }
        }}><Download /> {exporting ? "Exporting…" : "Export CSV"}</Button>
      </div>
      <p className="text-xs text-muted-foreground">Prompt and response content is not stored by default; rows show metadata only.</p>
      <DataState loading={loading && !d} error={error} onRetry={reload} empty={d && d.total === 0}>
        {d && (
          <Card>
            <Table>
              <thead><tr>
                <Th aria-sort={sort === "timestamp" ? (order === "asc" ? "ascending" : "descending") : "none"}>{head("timestamp")}</Th>
                <Th>Request ID</Th><Th>Provider / model</Th><Th>Application</Th>
                <Th className="text-right">{head("input_tokens")}</Th><Th className="text-right">{head("output_tokens")}</Th>
                <Th className="text-right">{head("latency_ms")}</Th><Th className="text-right">{head("estimated_cost")}</Th>
                <Th>HTTP</Th><Th>Status</Th><Th>Trace</Th>
              </tr></thead>
              <tbody className={loading ? "opacity-60" : ""}>{d.items.map((r: any) => (
                <tr key={r.id} className="hover:bg-muted/40">
                  <Td><Link className="text-primary hover:underline" href={`/requests/${r.id}`}>{fmtDate(r.timestamp, true)}</Link></Td>
                  <Td className="max-w-[160px] truncate font-mono text-xs" title={r.request_id}>{r.request_id ?? "—"}</Td>
                  <Td><span className="font-medium">{r.model}</span> <span className="text-xs text-muted-foreground">{r.provider}</span></Td>
                  <Td className="text-muted-foreground">{r.application ?? "—"}</Td>
                  <Td className="text-right">{fmtNum(r.input_tokens)}</Td><Td className="text-right">{fmtNum(r.output_tokens)}</Td>
                  <Td className="text-right">{fmtMs(r.latency_ms)}</Td>
                  <Td className="text-right">{r.confirmed_cost != null ? fmtUSD(r.confirmed_cost) : r.estimated_cost != null ? fmtUSD(r.estimated_cost) : <Badge variant="warning">unknown</Badge>}</Td>
                  <Td className="text-xs">{r.http_status ?? "—"}</Td>
                  <Td>{r.status === "success" ? <Badge variant="success">success</Badge> : <Badge variant="danger">{r.error_type ?? "error"}</Badge>}</Td>
                  <Td className="max-w-[120px] truncate font-mono text-xs text-muted-foreground" title={r.trace_id ?? ""}>{r.trace_id ?? "—"}</Td>
                </tr>))}</tbody>
            </Table>
            <div className="flex items-center justify-between border-t px-3 py-2 text-xs text-muted-foreground">
              <span>{fmtNum(d.total)} requests · page {d.page} of {Math.max(1, d.pages)}</span>
              <div className="flex gap-1">
                <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"><ChevronLeft /></Button>
                <Button size="sm" variant="outline" disabled={page >= d.pages} onClick={() => setPage(page + 1)} aria-label="Next page"><ChevronRight /></Button>
              </div>
            </div>
          </Card>
        )}
      </DataState>
    </div>
  );
}
