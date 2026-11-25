"use client";

import { Activity, FlaskConical, LogIn } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, Field, Input } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function LoginPage() {
  const { status, supabaseEnabled, signInDemo, signInEmail, signUpEmail } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"in" | "up">("in");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState<boolean | null>(null);

  useEffect(() => { if (status === "signed_in") router.replace("/"); }, [status, router]);
  useEffect(() => { api("/api/v1/auth/config").then((c: any) => setDemo(c.demo_mode)).catch(() => setDemo(false)); }, []);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr(null); setMsg(null);
    try { await fn(); } catch (e: any) { setErr(e.message || "Sign-in failed"); } finally { setBusy(false); }
  };

  return (
    <div className="grid min-h-screen place-items-center bg-[radial-gradient(ellipse_at_top,hsl(var(--primary)/0.15),transparent_60%)] p-4">
      <Card className="w-full max-w-sm p-6">
        <div className="mb-6 flex items-center gap-2">
          <div className="grid h-9 w-9 place-items-center rounded-lg bg-gradient-to-br from-primary to-accent text-white"><Activity className="h-5 w-5" /></div>
          <div><h1 className="text-lg font-semibold">LLMWatch</h1><p className="text-xs text-muted-foreground">Cost & latency intelligence for LLM apps</p></div>
        </div>
        {supabaseEnabled && (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); run(async () => {
            if (mode === "in") await signInEmail(email, password);
            else { await signUpEmail(email, password); setMsg("Check your inbox to confirm your email, then sign in."); }
          }); }}>
            <Field label="Email"><Input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
            <Field label="Password"><Input type="password" required minLength={8} autoComplete={mode === "in" ? "current-password" : "new-password"} value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
            <Button className="w-full" disabled={busy}><LogIn /> {mode === "in" ? "Sign in" : "Create account"}</Button>
            <button type="button" className="w-full text-center text-xs text-muted-foreground hover:text-foreground" onClick={() => setMode(mode === "in" ? "up" : "in")}>
              {mode === "in" ? "No account? Sign up" : "Have an account? Sign in"}
            </button>
          </form>
        )}
        {demo && (
          <div className={supabaseEnabled ? "mt-5 border-t pt-5" : ""}>
            <Button variant={supabaseEnabled ? "outline" : "default"} className="w-full" disabled={busy} onClick={() => run(signInDemo)}>
              <FlaskConical /> Explore the demo workspace
            </Button>
            <p className="mt-2 text-center text-[11px] text-muted-foreground">30 days of clearly labelled synthetic telemetry. No API credits needed.</p>
          </div>
        )}
        {demo === false && !supabaseEnabled && (
          <p className="text-sm text-muted-foreground">No sign-in method is configured. Set <code>NEXT_PUBLIC_SUPABASE_URL</code> and <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code>, or run the API with <code>DEMO_MODE=true</code>.</p>
        )}
        {err && <p role="alert" className="mt-3 text-xs text-danger">{err}</p>}
        {msg && <p className="mt-3 text-xs text-success">{msg}</p>}
      </Card>
    </div>
  );
}
