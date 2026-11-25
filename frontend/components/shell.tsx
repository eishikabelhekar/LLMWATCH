"use client";

import {
  Activity, Bell, Bot, Boxes, Coins, FolderKanban, Gauge, LayoutDashboard, LogOut, Menu, Moon, Plug, Scale, ScrollText, Settings,
  Siren, Sun, Wallet, X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDate } from "@/lib/format";
import { useApi, useFilters, useTheme } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { Button } from "./ui/button";
import { Badge, Input, Select } from "./ui/primitives";

export const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/latency", label: "Latency Analytics", icon: Gauge },
  { href: "/cost", label: "Cost Analytics", icon: Coins },
  { href: "/tokens", label: "Token Usage", icon: Boxes },
  { href: "/models", label: "Model Comparison", icon: Scale },
  { href: "/requests", label: "Request Explorer", icon: ScrollText },
  { href: "/insights", label: "AI Insights", icon: Bot },
  { href: "/anomalies", label: "Anomaly Detection", icon: Siren },
  { href: "/budgets", label: "Budget and Alerts", icon: Wallet },
  { href: "/projects", label: "Projects", icon: FolderKanban },
  { href: "/integrations", label: "Integrations", icon: Plug },
  { href: "/settings", label: "Settings", icon: Settings },
];

function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const sp = useSearchParams();
  const { me, signOut, switchWorkspace } = useAuth();
  const keep = new URLSearchParams();
  ["days", "start", "end", "provider", "model", "project_id", "application"].forEach((k) => sp.get(k) && keep.set(k, sp.get(k)!));
  const suffix = keep.toString() ? `?${keep}` : "";
  return (
    <>
      <div className={cn("fixed inset-0 z-30 bg-black/50 lg:hidden", open ? "block" : "hidden")} onClick={onClose} />
      <aside className={cn("fixed inset-y-0 left-0 z-40 flex w-60 flex-col border-r bg-card transition-transform lg:translate-x-0", open ? "translate-x-0" : "-translate-x-full")}>
        <div className="flex h-14 items-center gap-2 border-b px-4">
          <div className="grid h-7 w-7 place-items-center rounded-md bg-gradient-to-br from-primary to-accent text-white"><Activity className="h-4 w-4" /></div>
          <div className="leading-tight"><div className="text-sm font-semibold">LLMWatch</div><div className="text-[10px] text-muted-foreground">Cost & Latency Intelligence</div></div>
          <button className="ml-auto lg:hidden" onClick={onClose} aria-label="Close menu"><X className="h-4 w-4" /></button>
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto p-2" aria-label="Main">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link key={href} href={href + suffix} onClick={onClose} aria-current={active ? "page" : undefined}
                className={cn("flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors", active ? "bg-primary/10 font-medium text-primary" : "text-muted-foreground hover:bg-muted hover:text-foreground")}>
                <Icon className="h-4 w-4" />{label}
              </Link>
            );
          })}
        </nav>
        <div className="space-y-2 border-t p-3">
          {me && me.workspaces.length > 1 && (
            <Select aria-label="Workspace" className="h-8 w-full text-xs" value={me.workspace.id} onChange={(e) => switchWorkspace(e.target.value)}>
              {me.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
          )}
          <div className="flex items-center gap-2">
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-medium">{me?.user.email}</div>
              <div className="truncate text-[11px] text-muted-foreground">{me?.workspace.name} · {me?.role}</div>
            </div>
            <Button size="icon" variant="ghost" onClick={signOut} aria-label="Sign out"><LogOut /></Button>
          </div>
        </div>
      </aside>
    </>
  );
}

const PRESETS = [{ v: 1, l: "24h" }, { v: 7, l: "7d" }, { v: 14, l: "14d" }, { v: 30, l: "30d" }, { v: 90, l: "90d" }];

export function FilterBar() {
  const { filters, setFilter } = useFilters();
  const { data } = useApi<any>("/api/v1/analytics/filters");
  const [custom, setCustom] = useState(!!filters.start);
  const models = (data?.model_providers ?? []).filter((m: any) => !filters.provider || m.provider === filters.provider);
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Global filters">
      <div className="inline-flex rounded-md border bg-muted/40 p-0.5">
        {PRESETS.map((p) => (
          <button key={p.v} onClick={() => { setCustom(false); setFilter({ days: p.v }); }}
            className={cn("rounded px-2 py-1 text-xs font-medium", !filters.start && filters.days === p.v ? "bg-card shadow-sm" : "text-muted-foreground hover:text-foreground")}>{p.l}</button>
        ))}
        <button onClick={() => setCustom(!custom)} className={cn("rounded px-2 py-1 text-xs font-medium", filters.start ? "bg-card shadow-sm" : "text-muted-foreground")}>Custom</button>
      </div>
      {custom && (
        <>
          <Input type="date" aria-label="Start date" className="h-8 w-36 text-xs" value={filters.start?.slice(0, 10) ?? ""} onChange={(e) => setFilter({ start: e.target.value || undefined, end: filters.end })} />
          <Input type="date" aria-label="End date" className="h-8 w-36 text-xs" value={filters.end?.slice(0, 10) ?? ""} onChange={(e) => setFilter({ start: filters.start, end: e.target.value || undefined })} />
        </>
      )}
      <Select aria-label="Provider" className="h-8 text-xs" value={filters.provider ?? ""} onChange={(e) => setFilter({ provider: e.target.value || undefined, model: undefined })}>
        <option value="">All providers</option>
        {data?.providers?.map((p: string) => <option key={p}>{p}</option>)}
      </Select>
      <Select aria-label="Model" className="h-8 max-w-[190px] text-xs" value={filters.model ?? ""} onChange={(e) => setFilter({ model: e.target.value || undefined })}>
        <option value="">All models</option>
        {models.map((m: any) => <option key={m.provider + m.model} value={m.model}>{m.model}</option>)}
      </Select>
      <Select aria-label="Project" className="h-8 text-xs" value={filters.project_id ?? ""} onChange={(e) => setFilter({ project_id: e.target.value || undefined })}>
        <option value="">All projects</option>
        {data?.projects?.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      {(filters.provider || filters.model || filters.project_id || filters.application) && (
        <Button size="sm" variant="ghost" onClick={() => setFilter({ provider: undefined, model: undefined, project_id: undefined, application: undefined })}>Clear</Button>
      )}
    </div>
  );
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const { data, reload } = useApi<any>("/api/v1/alerts", { limit: 20 }, { refreshMs: 60_000 });
  const ack = async (id: string) => { await api(`/api/v1/alerts/events/${id}/ack`, { method: "POST" }); reload(); };
  return (
    <div className="relative">
      <Button size="icon" variant="ghost" aria-label={`Notifications (${data?.unread ?? 0} unread)`} onClick={() => setOpen(!open)}>
        <Bell />
        {!!data?.unread && <span className="absolute right-1 top-1 grid h-4 min-w-4 place-items-center rounded-full bg-danger px-1 text-[10px] font-semibold text-white">{data.unread}</span>}
      </Button>
      {open && (
        <div className="absolute right-0 z-50 mt-2 w-96 animate-in rounded-lg border bg-card shadow-xl">
          <div className="flex items-center justify-between border-b px-3 py-2"><span className="text-sm font-semibold">Notifications</span>
            <Link href="/budgets" className="text-xs text-primary" onClick={() => setOpen(false)}>Manage alerts</Link></div>
          <ul className="max-h-96 overflow-y-auto">
            {!data?.events?.length && <li className="p-4 text-center text-xs text-muted-foreground">No notifications</li>}
            {data?.events?.map((e: any) => (
              <li key={e.id} className={cn("border-b px-3 py-2.5 text-xs last:border-0", e.status === "open" && "bg-primary/5")}>
                <div className="flex items-start gap-2">
                  <Badge variant={e.severity === "critical" ? "danger" : e.severity === "warning" ? "warning" : "primary"}>{e.severity}</Badge>
                  <div className="min-w-0 flex-1">
                    <div className="font-medium">{e.title}</div>
                    <div className="mt-0.5 line-clamp-2 text-muted-foreground">{e.message}</div>
                    <div className="mt-1 text-[10px] text-muted-foreground">{fmtDate(e.triggered_at, true)}</div>
                  </div>
                  {e.status === "open" && <button className="text-[11px] text-primary" onClick={() => ack(e.id)}>Mark read</button>}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [menu, setMenu] = useState(false);
  const { theme, toggle } = useTheme();
  const { me } = useAuth();
  const pathname = usePathname();
  const title = NAV.find((n) => (n.href === "/" ? pathname === "/" : pathname.startsWith(n.href)))?.label ?? "LLMWatch";
  const showFilters = ["/", "/latency", "/cost", "/tokens", "/models", "/requests"].some((p) => (p === "/" ? pathname === "/" : pathname.startsWith(p)));
  return (
    <div className="min-h-screen">
      <Sidebar open={menu} onClose={() => setMenu(false)} />
      <div className="lg:pl-60">
        <header className="sticky top-0 z-20 border-b bg-background/85 backdrop-blur">
          <div className="flex min-h-14 flex-wrap items-center gap-3 px-4 py-2 lg:px-6">
            <Button size="icon" variant="ghost" className="lg:hidden" onClick={() => setMenu(true)} aria-label="Open menu"><Menu /></Button>
            <h1 className="text-base font-semibold">{title}</h1>
            {me?.workspace.is_demo && <Badge variant="accent" title="All data in this workspace is synthetic">Demo data</Badge>}
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {showFilters && <FilterBar />}
              <Notifications />
              <Button size="icon" variant="ghost" onClick={toggle} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}>{theme === "dark" ? <Sun /> : <Moon />}</Button>
            </div>
          </div>
        </header>
        <main className="animate-in p-4 lg:p-6">{children}</main>
      </div>
    </div>
  );
}

export function AuthGate({ children }: { children: React.ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();
  useEffect(() => { if (status === "signed_out") router.replace("/login"); }, [status, router]);
  if (status !== "signed_in") {
    return <div className="grid min-h-screen place-items-center"><div className="skeleton h-8 w-40" aria-label="Loading" /></div>;
  }
  return <>{children}</>;
}
