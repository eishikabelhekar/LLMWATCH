"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type Query } from "./api";

// ---------------------------------------------------------------- data fetching
export function useApi<T = any>(path: string | null, query?: Query, opts: { refreshMs?: number } = {}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState<boolean>(!!path);
  const key = path ? path + JSON.stringify(query ?? {}) : null;
  const seq = useRef(0);

  const load = useCallback(async (silent = false) => {
    if (!path) return;
    const id = ++seq.current;
    if (!silent) setLoading(true);
    try {
      const d = await api<T>(path, { query });
      if (id === seq.current) { setData(d); setError(null); }
    } catch (e) {
      if (id === seq.current) setError(e instanceof ApiError ? e : new ApiError(0, "error", String(e)));
    } finally {
      if (id === seq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!opts.refreshMs) return;
    const t = setInterval(() => load(true), opts.refreshMs);
    return () => clearInterval(t);
  }, [load, opts.refreshMs]);

  return { data, error, loading, reload: () => load(true) };
}

// ---------------------------------------------------------------- global filters (URL-synced)
export type Filters = { days: number; start?: string; end?: string; provider?: string; model?: string; project_id?: string; application?: string };

type FilterCtx = { filters: Filters; query: Query; setFilter: (patch: Partial<Filters>) => void; reset: () => void };
const FCtx = createContext<FilterCtx | null>(null);

export function FiltersProvider({ children }: { children: React.ReactNode }) {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const filters: Filters = useMemo(() => ({
    days: Number(sp.get("days") || 7),
    start: sp.get("start") || undefined,
    end: sp.get("end") || undefined,
    provider: sp.get("provider") || undefined,
    model: sp.get("model") || undefined,
    project_id: sp.get("project_id") || undefined,
    application: sp.get("application") || undefined,
  }), [sp]);

  const setFilter = useCallback((patch: Partial<Filters>) => {
    const next = new URLSearchParams(sp.toString());
    Object.entries(patch).forEach(([k, v]) => (v === undefined || v === "" || v === null ? next.delete(k) : next.set(k, String(v))));
    if ("days" in patch) { next.delete("start"); next.delete("end"); }
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  }, [sp, router, pathname]);

  const query: Query = useMemo(() => {
    const q: Query = { provider: filters.provider, model: filters.model, project_id: filters.project_id, application: filters.application };
    if (filters.start) { q.start = new Date(filters.start).toISOString(); q.end = filters.end ? new Date(filters.end).toISOString() : undefined; }
    else q.days = filters.days;
    return q;
  }, [filters]);

  return <FCtx.Provider value={{ filters, query, setFilter, reset: () => router.replace(pathname) }}>{children}</FCtx.Provider>;
}

export function useFilters() {
  const c = useContext(FCtx);
  if (!c) throw new Error("useFilters outside FiltersProvider");
  return c;
}

// ---------------------------------------------------------------- theme
export function useTheme() {
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  useEffect(() => {
    setTheme(document.documentElement.classList.contains("dark") ? "dark" : "light");
  }, []);
  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.classList.toggle("dark", next === "dark");
    localStorage.setItem("llmwatch.theme", next);
    setTheme(next);
    window.dispatchEvent(new Event("llmwatch-theme"));
  };
  return { theme, toggle };
}

/** Resolved chart colors (Recharts needs concrete values); re-read on theme change. */
export function useChartColors() {
  const read = () => {
    if (typeof window === "undefined") return null;
    const cs = getComputedStyle(document.documentElement);
    const g = (n: string) => cs.getPropertyValue(n).trim();
    return { series: [1, 2, 3, 4, 5, 6, 7, 8].map((i) => g(`--s${i}`)), grid: g("--chart-grid"), axis: g("--chart-axis"), ink: g("--chart-ink"), surface: g("--chart-surface") };
  };
  const [c, setC] = useState(read);
  useEffect(() => {
    setC(read());
    const h = () => setC(read());
    window.addEventListener("llmwatch-theme", h);
    return () => window.removeEventListener("llmwatch-theme", h);
  }, []);
  return c ?? { series: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"], grid: "#262a31", axis: "#3d424b", ink: "#9c9c9c", surface: "#15171c" };
}
