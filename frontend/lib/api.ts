const RAW_API = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
// Render injects a bare host name (e.g. llmwatch-api.onrender.com); default it to https.
export const API_URL = /^https?:\/\//.test(RAW_API) ? RAW_API : `https://${RAW_API}`;

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown) {
    super(message);
  }
}

let tokenGetter: () => string | null = () => null;
let onUnauthorized: () => void = () => {};
let workspaceId: string | null = null;

export function configureApi(opts: { getToken: () => string | null; onUnauthorized: () => void }) {
  tokenGetter = opts.getToken;
  onUnauthorized = opts.onUnauthorized;
}
export function setWorkspace(id: string | null) {
  workspaceId = id;
}

export type Query = Record<string, string | number | boolean | null | undefined>;

export function qs(params: Query = {}) {
  const u = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") u.set(k, String(v));
  });
  const s = u.toString();
  return s ? `?${s}` : "";
}

export async function api<T = any>(path: string, init: RequestInit & { query?: Query } = {}): Promise<T> {
  const { query, ...rest } = init;
  const headers = new Headers(rest.headers);
  const token = tokenGetter();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (workspaceId) headers.set("X-Workspace-Id", workspaceId);
  if (rest.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}${qs(query)}`, { ...rest, headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "network_error", `Cannot reach the LLMWatch API at ${API_URL}. Is the backend running?`);
  }
  if (res.status === 401) onUnauthorized();
  if (!res.ok) {
    let body: any = null;
    try { body = await res.json(); } catch { /* not json */ }
    const e = body?.error;
    throw new ApiError(res.status, e?.code || "http_error", e?.message || res.statusText, e?.details);
  }
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("json") ? res.json() : res.text()) as Promise<T>;
}

export async function downloadFile(path: string, query: Query, filename: string) {
  const headers = new Headers();
  const token = tokenGetter();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (workspaceId) headers.set("X-Workspace-Id", workspaceId);
  const res = await fetch(`${API_URL}${path}${qs(query)}`, { headers });
  if (!res.ok) throw new ApiError(res.status, "download_failed", "Export failed");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}
