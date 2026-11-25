"use client";

import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardBody, CardHeader, Field, Input, Switch, Table, Td, Th } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { isAdmin, useAuth } from "@/lib/auth";
import { fmtDate, fmtUSD } from "@/lib/format";
import { useApi, useTheme } from "@/lib/hooks";

function PricingRegistry() {
  const pricing = useApi<any[]>("/api/v1/pricing");
  const blank = { provider: "", model: "", version: "", input_per_mtok: "", output_per_mtok: "", cached_input_per_mtok: "", effective_from: new Date().toISOString().slice(0, 10), source_url: "" };
  const [f, setF] = useState(blank);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  return (
    <Card>
      <CardHeader title="Pricing registry" description="Versioned prices per 1M tokens. Each request keeps the version that applied at its timestamp; editing prices never rewrites history."
        action={<Button size="sm" variant="outline" onClick={() => setOpen(!open)}><Plus /> Add price version</Button>} />
      {open && (
        <CardBody className="border-b">
          <form className="grid gap-3 md:grid-cols-4" onSubmit={async (e) => {
            e.preventDefault(); setErr(null);
            try {
              await api("/api/v1/pricing", { method: "POST", body: JSON.stringify({ ...f, cached_input_per_mtok: f.cached_input_per_mtok || null, source_url: f.source_url || null,
                effective_from: new Date(f.effective_from).toISOString() }) });
              setF(blank); setOpen(false); pricing.reload();
            } catch (e: any) { setErr(e.message); }
          }}>
            <Field label="Provider slug"><Input required pattern="[a-z0-9][a-z0-9._:/\-]*" value={f.provider} onChange={(e) => setF({ ...f, provider: e.target.value })} placeholder="openai" /></Field>
            <Field label="Model"><Input required value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })} /></Field>
            <Field label="Version label"><Input required value={f.version} onChange={(e) => setF({ ...f, version: e.target.value })} placeholder="2026-11" /></Field>
            <Field label="Effective from"><Input required type="date" value={f.effective_from} onChange={(e) => setF({ ...f, effective_from: e.target.value })} /></Field>
            <Field label="Input $/1M"><Input required type="number" step="any" min="0" value={f.input_per_mtok} onChange={(e) => setF({ ...f, input_per_mtok: e.target.value })} /></Field>
            <Field label="Cached input $/1M"><Input type="number" step="any" min="0" value={f.cached_input_per_mtok} onChange={(e) => setF({ ...f, cached_input_per_mtok: e.target.value })} placeholder="= input" /></Field>
            <Field label="Output $/1M"><Input required type="number" step="any" min="0" value={f.output_per_mtok} onChange={(e) => setF({ ...f, output_per_mtok: e.target.value })} /></Field>
            <Field label="Source URL"><Input type="url" value={f.source_url} onChange={(e) => setF({ ...f, source_url: e.target.value })} placeholder="Provider pricing page" /></Field>
            <div className="flex items-center gap-3 md:col-span-4"><Button size="sm">Save version</Button>
              <span className="text-xs text-muted-foreground">Close the previous version first (set its end date) to avoid overlaps. Requires a pricing administrator.</span>
              {err && <span role="alert" className="text-xs text-danger">{err}</span>}</div>
          </form>
        </CardBody>
      )}
      <DataState loading={pricing.loading && !pricing.data} error={pricing.error} onRetry={pricing.reload} empty={pricing.data?.length === 0} skeleton={<div className="skeleton m-4 h-32" />}>
        <Table>
          <thead><tr><Th>Model</Th><Th>Version</Th><Th className="text-right">Input</Th><Th className="text-right">Cached</Th><Th className="text-right">Output</Th><Th>Effective</Th><Th>Rules</Th><Th>Source</Th></tr></thead>
          <tbody>{pricing.data?.map((p) => (
            <tr key={p.id}>
              <Td><span className="font-medium">{p.model}</span> <span className="text-xs text-muted-foreground">{p.provider}</span></Td>
              <Td>{p.version} {p.is_example && <Badge variant="warning" title="Illustrative demo price — verify with the provider">example</Badge>}</Td>
              <Td className="text-right">{fmtUSD(Number(p.input_per_mtok), 3)}</Td><Td className="text-right">{p.cached_input_per_mtok == null ? "—" : fmtUSD(Number(p.cached_input_per_mtok), 3)}</Td>
              <Td className="text-right">{fmtUSD(Number(p.output_per_mtok), 3)}</Td>
              <Td className="text-xs">{fmtDate(p.effective_from)} → {p.effective_to ? fmtDate(p.effective_to) : "now"}</Td>
              <Td className="text-xs">{p.rules?.tiers ? `${p.rules.tiers.length} tier(s)` : "—"}</Td>
              <Td className="max-w-[180px] truncate text-xs">{p.source_url ? <a className="text-primary" href={p.source_url} target="_blank" rel="noreferrer noopener">{new URL(p.source_url).hostname}</a> : "—"}</Td>
            </tr>))}</tbody>
        </Table>
      </DataState>
    </Card>
  );
}

export default function SettingsPage() {
  const { me, refreshMe } = useAuth();
  const admin = isAdmin(me?.role);
  const { theme, toggle } = useTheme();
  const [ws, setWs] = useState({ name: "", retention_days: 90, store_prompts: false });
  const [msg, setMsg] = useState<string | null>(null);
  const members = useApi<any>("/api/v1/workspace/members");
  const audit = useApi<any>(admin ? "/api/v1/audit-logs" : null, { limit: 50 });
  useEffect(() => { if (me) setWs({ name: me.workspace.name, retention_days: me.workspace.retention_days, store_prompts: me.workspace.store_prompts }); }, [me]);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Workspace" description={admin ? "Changes are recorded in the audit log" : "Only admins can change workspace settings"} />
          <CardBody>
            <form className="space-y-4" onSubmit={async (e) => {
              e.preventDefault(); setMsg(null);
              try { await api("/api/v1/workspace", { method: "PATCH", body: JSON.stringify(ws) }); await refreshMe(); setMsg("Saved."); } catch (e: any) { setMsg(e.message); }
            }}>
              <Field label="Name"><Input disabled={!admin} value={ws.name} onChange={(e) => setWs({ ...ws, name: e.target.value })} /></Field>
              <Field label="Data retention (days)" hint="Raw request telemetry older than this is deleted by the background worker."><Input disabled={!admin} type="number" min={1} max={3650} value={ws.retention_days} onChange={(e) => setWs({ ...ws, retention_days: Number(e.target.value) })} /></Field>
              <div className="flex items-start justify-between gap-4">
                <div><div className="text-sm font-medium">Store prompt & response content</div><p className="text-xs text-muted-foreground">Off by default. When on, content sent by SDKs with capture_content=True is redacted and truncated to 4,000 characters before storage.</p></div>
                <Switch disabled={!admin} checked={ws.store_prompts} onChange={(v) => setWs({ ...ws, store_prompts: v })} label="Store prompt content" />
              </div>
              {admin && <div className="flex items-center gap-3"><Button size="sm">Save</Button>{msg && <span className="text-xs text-muted-foreground">{msg}</span>}</div>}
            </form>
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Appearance & account" />
          <CardBody className="space-y-4">
            <div className="flex items-center justify-between"><span className="text-sm">Dark mode</span><Switch checked={theme === "dark"} onChange={toggle} label="Dark mode" /></div>
            <div className="text-sm"><span className="text-muted-foreground">Signed in as</span> {me?.user.email} <Badge variant="outline">{me?.role}</Badge></div>
            <div>
              <div className="mb-2 text-sm font-medium">Members</div>
              <ul className="space-y-1 text-sm">{members.data?.items.map((m: any) => <li key={m.user_id} className="flex justify-between"><span>{m.email}</span><Badge variant="outline">{m.role}</Badge></li>)}</ul>
            </div>
          </CardBody>
        </Card>
      </div>
      <PricingRegistry />
      {admin && (
        <Card>
          <CardHeader title="Audit log" description="Security-relevant changes in this workspace" />
          <DataState loading={audit.loading && !audit.data} error={audit.error} onRetry={audit.reload} empty={audit.data?.items.length === 0} emptyTitle="No audit events yet" skeleton={<div className="skeleton m-4 h-24" />}>
            <Table>
              <thead><tr><Th>When</Th><Th>Action</Th><Th>Target</Th><Th>Details</Th></tr></thead>
              <tbody>{audit.data?.items.map((a: any) => (
                <tr key={a.id}><Td className="text-xs">{fmtDate(a.created_at, true)}</Td><Td className="font-mono text-xs">{a.action}</Td>
                  <Td className="text-xs">{a.target_type}</Td><Td className="max-w-md truncate text-xs text-muted-foreground">{JSON.stringify(a.details)}</Td></tr>))}</tbody>
            </Table>
          </DataState>
        </Card>
      )}
    </div>
  );
}
