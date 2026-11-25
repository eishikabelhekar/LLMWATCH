"use client";

import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, configureApi, setWorkspace } from "./api";

const SUPABASE_URL = process.env.NEXT_PUBLIC_SUPABASE_URL;
const SUPABASE_ANON = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
const DEMO_KEY = "llmwatch.demo_token";
const WS_KEY = "llmwatch.workspace";

export const supabase: SupabaseClient | null = SUPABASE_URL && SUPABASE_ANON ? createClient(SUPABASE_URL, SUPABASE_ANON) : null;

type Me = {
  user: { id: string; email: string | null; display_name: string | null };
  workspace: { id: string; name: string; is_demo: boolean; retention_days: number; store_prompts: boolean };
  role: "owner" | "admin" | "member" | "viewer";
  workspaces: { id: string; name: string; role: string; is_demo: boolean }[];
};

type AuthState = {
  status: "loading" | "signed_out" | "signed_in";
  me: Me | null;
  supabaseEnabled: boolean;
  signInDemo: () => Promise<void>;
  signInEmail: (email: string, password: string) => Promise<void>;
  signUpEmail: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  switchWorkspace: (id: string) => void;
  refreshMe: () => Promise<void>;
};

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const token = useRef<string | null>(null);
  const [status, setStatus] = useState<AuthState["status"]>("loading");
  const [me, setMe] = useState<Me | null>(null);

  const loadMe = useCallback(async () => {
    try {
      const m = await api<Me>("/api/v1/me");
      setMe(m);
      setStatus("signed_in");
    } catch {
      token.current = null;
      setStatus("signed_out");
    }
  }, []);

  useEffect(() => {
    configureApi({
      getToken: () => token.current,
      onUnauthorized: () => {
        token.current = null;
        localStorage.removeItem(DEMO_KEY);
        setStatus("signed_out");
      },
    });
    const ws = localStorage.getItem(WS_KEY);
    if (ws) setWorkspace(ws);
    (async () => {
      if (supabase) {
        const { data } = await supabase.auth.getSession();
        token.current = data.session?.access_token ?? null;
        supabase.auth.onAuthStateChange((_e, session) => { token.current = session?.access_token ?? null; });
      }
      if (!token.current) token.current = localStorage.getItem(DEMO_KEY);
      if (token.current) await loadMe();
      else setStatus("signed_out");
    })();
  }, [loadMe]);

  const value = useMemo<AuthState>(() => ({
    status, me, supabaseEnabled: !!supabase,
    signInDemo: async () => {
      const r = await api<{ access_token: string }>("/api/v1/auth/demo-login", { method: "POST" });
      token.current = r.access_token;
      localStorage.setItem(DEMO_KEY, r.access_token);
      await loadMe();
    },
    signInEmail: async (email, password) => {
      if (!supabase) throw new Error("Supabase is not configured");
      const { data, error } = await supabase.auth.signInWithPassword({ email, password });
      if (error) throw error;
      token.current = data.session?.access_token ?? null;
      await loadMe();
    },
    signUpEmail: async (email, password) => {
      if (!supabase) throw new Error("Supabase is not configured");
      const { data, error } = await supabase.auth.signUp({ email, password });
      if (error) throw error;
      token.current = data.session?.access_token ?? null;
      if (token.current) await loadMe();
    },
    signOut: async () => {
      if (supabase) await supabase.auth.signOut();
      token.current = null;
      localStorage.removeItem(DEMO_KEY);
      setMe(null);
      setStatus("signed_out");
    },
    switchWorkspace: (id) => {
      localStorage.setItem(WS_KEY, id);
      setWorkspace(id);
      loadMe();
    },
    refreshMe: loadMe,
  }), [status, me, loadMe]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}

export const canWrite = (role?: string) => role === "owner" || role === "admin" || role === "member";
export const isAdmin = (role?: string) => role === "owner" || role === "admin";
