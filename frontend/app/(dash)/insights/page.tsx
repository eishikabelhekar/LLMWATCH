"use client";

import { Bot, ChevronDown, Lightbulb, Send, User, Wrench, X } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardBody, CardHeader, Textarea } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { canWrite, useAuth } from "@/lib/auth";
import { fmtUSD } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const SUGGESTIONS = [
  "Why did my API cost increase this week?",
  "Which model is slowing down my application?",
  "Which application consumes the most tokens?",
  "Can I reduce spending without affecting response quality?",
  "Which requests should I consider caching?",
  "What is my projected monthly spending?",
];

type Msg = { role: "user" | "assistant"; content: string; tool_calls?: any[]; engine?: string; date_range?: any };

/** Minimal, safe markdown: **bold**, `code`, and "- " bullets. No HTML injection (React escapes text). */
function Md({ text }: { text: string }) {
  const inline = (s: string) => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((p, i) =>
    p.startsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong> : p.startsWith("`") ? <code key={i} className="rounded bg-muted px-1 text-xs">{p.slice(1, -1)}</code> : <Fragment key={i}>{p}</Fragment>);
  const lines = text.split("\n").filter(Boolean);
  return (
    <div className="space-y-1.5 text-sm leading-relaxed">
      {lines.map((l, i) => l.startsWith("- ") ? <div key={i} className="flex gap-2 pl-1"><span className="text-muted-foreground">•</span><span>{inline(l.slice(2))}</span></div> : <p key={i}>{inline(l)}</p>)}
    </div>
  );
}

function Evidence({ calls }: { calls: any[] }) {
  const [open, setOpen] = useState(false);
  if (!calls?.length) return null;
  return (
    <div className="mt-2 rounded-md border bg-muted/30 text-xs">
      <button className="flex w-full items-center gap-2 px-2.5 py-1.5 text-muted-foreground" onClick={() => setOpen(!open)} aria-expanded={open}>
        <Wrench className="h-3 w-3" /> Evidence: {calls.map((c) => c.name).join(", ")}<ChevronDown className={`ml-auto h-3 w-3 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && calls.map((c, i) => (
        <div key={i} className="border-t px-2.5 py-2">
          <div className="font-mono font-medium">{c.name}({JSON.stringify(c.arguments)})</div>
          <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap text-[11px] text-muted-foreground">{JSON.stringify(c.result, null, 2)}</pre>
        </div>
      ))}
    </div>
  );
}

export default function InsightsPage() {
  const { me } = useAuth();
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const recs = useApi<any>("/api/v1/recommendations");
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  const ask = async (text: string) => {
    if (!text.trim() || busy) return;
    const history = msgs.slice(-10).map(({ role, content }) => ({ role, content }));
    setMsgs((m) => [...m, { role: "user", content: text }]);
    setInput(""); setBusy(true); setErr(null);
    try {
      const r = await api<any>("/api/v1/insights/chat", { method: "POST", body: JSON.stringify({ message: text, history, days: 7 }) });
      setMsgs((m) => [...m, { role: "assistant", content: r.answer, tool_calls: r.tool_calls, engine: r.engine, date_range: r.date_range }]);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  const dismiss = async (id: string) => { await api(`/api/v1/recommendations/${id}`, { method: "PATCH", body: JSON.stringify({ status: "dismissed" }) }); recs.reload(); };

  return (
    <div className="grid gap-4 xl:grid-cols-5">
      <Card className="flex min-h-[70vh] flex-col xl:col-span-3">
        <CardHeader title="Optimization assistant" description="Answers come only from read-only analytical tools scoped to your workspace. Expand “Evidence” to see the exact metrics used." />
        <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
          {!msgs.length && (
            <div className="grid gap-2 sm:grid-cols-2">
              {SUGGESTIONS.map((s) => <button key={s} onClick={() => ask(s)} className="rounded-md border p-3 text-left text-sm transition-colors hover:border-primary/50 hover:bg-muted/50">{s}</button>)}
            </div>
          )}
          {msgs.map((m, i) => (
            <div key={i} className="flex gap-3">
              <div className={`grid h-7 w-7 shrink-0 place-items-center rounded-full ${m.role === "user" ? "bg-muted" : "bg-gradient-to-br from-primary to-accent text-white"}`}>
                {m.role === "user" ? <User className="h-4 w-4" /> : <Bot className="h-4 w-4" />}
              </div>
              <div className="min-w-0 flex-1">
                {m.role === "user" ? <p className="text-sm font-medium">{m.content}</p> : <Md text={m.content} />}
                {m.role === "assistant" && <div className="mt-1 text-[10px] text-muted-foreground">engine: {m.engine}</div>}
                <Evidence calls={m.tool_calls ?? []} />
              </div>
            </div>
          ))}
          {busy && <div className="flex gap-3"><div className="skeleton h-7 w-7 rounded-full" /><div className="flex-1 space-y-2"><div className="skeleton h-3 w-3/4" /><div className="skeleton h-3 w-1/2" /></div></div>}
          {err && <p role="alert" className="text-sm text-danger">{err}</p>}
          <div ref={end} />
        </div>
        <form className="flex gap-2 border-t p-3" onSubmit={(e) => { e.preventDefault(); ask(input); }}>
          <Textarea rows={1} aria-label="Ask a question" placeholder="Ask about cost, latency, tokens, budgets or anomalies…" value={input} onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input); } }} className="min-h-[38px] resize-none" maxLength={4000} />
          <Button disabled={busy || !input.trim()} aria-label="Send"><Send /></Button>
        </form>
      </Card>
      <div className="space-y-3 xl:col-span-2">
        <div className="flex items-center gap-2 text-sm font-semibold"><Lightbulb className="h-4 w-4 text-warning" /> Recommendations</div>
        <DataState loading={recs.loading && !recs.data} error={recs.error} onRetry={recs.reload} empty={recs.data && !recs.data.items.length}
          emptyTitle="No recommendations right now" emptyHint="Recommendations appear when telemetry shows a measurable opportunity." skeleton={<div className="skeleton h-40 w-full" />}>
          {recs.data?.items.map((r: any) => (
            <Card key={r.id}>
              <CardBody className="space-y-2">
                <div className="flex items-start gap-2">
                  <Badge variant={r.kind === "caching" ? "success" : r.kind === "latency" || r.kind === "budget" ? "danger" : "primary"}>{r.kind.replace("_", " ")}</Badge>
                  <Badge variant="outline">{r.confidence} confidence</Badge>
                  {canWrite(me?.role) && <button className="ml-auto text-muted-foreground hover:text-foreground" onClick={() => dismiss(r.id)} aria-label="Dismiss recommendation"><X className="h-4 w-4" /></button>}
                </div>
                <h3 className="text-sm font-semibold">{r.title}</h3>
                <p className="text-xs leading-relaxed text-muted-foreground">{r.detail}</p>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <span className="font-medium">Estimated savings: </span>
                  {r.estimated_monthly_savings != null ? <span className="text-success">{fmtUSD(r.estimated_monthly_savings, 2)}/month</span> : <span className="text-muted-foreground">not estimated</span>}
                  {r.savings_basis && <div className="mt-0.5 text-muted-foreground">{r.savings_basis}</div>}
                </div>
              </CardBody>
            </Card>
          ))}
        </DataState>
      </div>
    </div>
  );
}
