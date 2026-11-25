"use client";

import { KeyRound, Plus } from "lucide-react";
import { CopyButton } from "@/components/copy-button";
import { useState } from "react";
import { DataState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardBody, CardHeader, Field, Input, Select, Table, Td, Th } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { canWrite, isAdmin, useAuth } from "@/lib/auth";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Keys({ project, admin }: { project: any; admin: boolean }) {
  const keys = useApi<any[]>(`/api/v1/projects/${project.id}/keys`);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="space-y-3">
      {created && (
        <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-xs">
          <div className="mb-1 font-medium">Copy this key now — it will not be shown again.</div>
          <div className="flex items-center gap-2"><code className="flex-1 break-all rounded bg-muted px-2 py-1">{created}</code><CopyButton text={created} /></div>
        </div>
      )}
      <DataState loading={keys.loading && !keys.data} error={keys.error} onRetry={keys.reload} empty={keys.data?.length === 0} emptyTitle="No API keys" emptyHint="Create a key to send telemetry from the SDK." skeleton={<div className="skeleton h-12" />}>
        <Table>
          <thead><tr><Th>Name</Th><Th>Prefix</Th><Th>Created</Th><Th>Last used</Th><Th>Status</Th><Th /></tr></thead>
          <tbody>{keys.data?.map((k) => (
            <tr key={k.id}>
              <Td className="font-medium">{k.name}</Td><Td className="font-mono text-xs">{k.key_prefix}…</Td>
              <Td className="text-xs">{fmtDate(k.created_at)}</Td><Td className="text-xs">{k.last_used_at ? fmtDate(k.last_used_at, true) : "never"}</Td>
              <Td>{k.revoked_at ? <Badge variant="danger">revoked</Badge> : <Badge variant="success">active</Badge>}</Td>
              <Td>{admin && !k.revoked_at && <Button size="sm" variant="ghost" onClick={async () => { await api(`/api/v1/projects/${project.id}/keys/${k.id}`, { method: "DELETE" }); keys.reload(); }}>Revoke</Button>}</Td>
            </tr>))}</tbody>
        </Table>
      </DataState>
      {admin ? (
        <form className="flex gap-2" onSubmit={async (e) => {
          e.preventDefault(); setErr(null);
          try { const r = await api<any>(`/api/v1/projects/${project.id}/keys`, { method: "POST", body: JSON.stringify({ name: name || "SDK key" }) }); setCreated(r.key); setName(""); keys.reload(); }
          catch (e: any) { setErr(e.message); }
        }}>
          <Input className="max-w-xs" placeholder="Key name, e.g. production-api" value={name} onChange={(e) => setName(e.target.value)} aria-label="New key name" />
          <Button size="sm"><KeyRound /> Create key</Button>{err && <span role="alert" className="text-xs text-danger">{err}</span>}
        </form>
      ) : <p className="text-xs text-muted-foreground">Admins can create and revoke ingestion keys.</p>}
    </div>
  );
}

export default function ProjectsPage() {
  const { me } = useAuth();
  const projects = useApi<any[]>("/api/v1/projects");
  const [selected, setSelected] = useState<string | null>(null);
  const [f, setF] = useState({ name: "", description: "", environment: "production" });
  const [err, setErr] = useState<string | null>(null);
  const current = projects.data?.find((p) => p.id === selected) ?? projects.data?.[0];
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <div className="space-y-4">
        <Card>
          <CardHeader title="Projects" description="Each project has its own ingestion keys and can have its own budget" />
          <DataState loading={projects.loading && !projects.data} error={projects.error} onRetry={projects.reload} empty={projects.data?.length === 0} skeleton={<div className="skeleton m-4 h-24" />}>
            <ul className="p-2">
              {projects.data?.map((p) => (
                <li key={p.id}><button onClick={() => setSelected(p.id)} className={`w-full rounded-md px-3 py-2 text-left transition-colors ${current?.id === p.id ? "bg-primary/10" : "hover:bg-muted"}`}>
                  <div className="text-sm font-medium">{p.name}</div><div className="text-xs text-muted-foreground">{p.slug} · {p.environment}</div></button></li>
              ))}
            </ul>
          </DataState>
        </Card>
        {canWrite(me?.role) && (
          <Card><CardHeader title="New project" />
            <CardBody>
              <form className="space-y-3" onSubmit={async (e) => {
                e.preventDefault(); setErr(null);
                try { const p = await api<any>("/api/v1/projects", { method: "POST", body: JSON.stringify({ ...f, description: f.description || null }) }); setF({ name: "", description: "", environment: "production" }); await projects.reload(); setSelected(p.id); }
                catch (e: any) { setErr(e.message); }
              }}>
                <Field label="Name"><Input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
                <Field label="Description"><Input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
                <Field label="Environment"><Select className="w-full" value={f.environment} onChange={(e) => setF({ ...f, environment: e.target.value })}><option>production</option><option>staging</option><option>development</option></Select></Field>
                <Button size="sm"><Plus /> Create project</Button>{err && <p role="alert" className="text-xs text-danger">{err}</p>}
              </form>
            </CardBody></Card>
        )}
      </div>
      <Card className="lg:col-span-2">
        {current ? (<>
          <CardHeader title={current.name} description={current.description || `Created ${fmtDate(current.created_at)}`} />
          <CardBody><Keys key={current.id} project={current} admin={isAdmin(me?.role)} /></CardBody>
        </>) : <CardBody className="text-sm text-muted-foreground">Create a project to get started.</CardBody>}
      </Card>
    </div>
  );
}
