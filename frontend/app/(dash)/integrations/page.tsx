"use client";

import { useState } from "react";
import { CopyButton } from "@/components/copy-button";
import { Badge, Card, CardBody, CardHeader, Table, Tabs, Td, Th } from "@/components/ui/primitives";
import { API_URL } from "@/lib/api";

const snippets = (endpoint: string): Record<string, string> => ({
  openai: `pip install llmwatch openai

from openai import OpenAI
from llmwatch import LLMWatch

monitor = LLMWatch(
    api_key="YOUR_PROJECT_API_KEY",      # Projects → Create key
    endpoint="${endpoint}",
    application="support-bot",           # optional: enables per-application analytics
)
client = monitor.wrap_openai(OpenAI())

# Use the client exactly as before — sync, async (AsyncOpenAI) and stream=True are captured.
resp = client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "Hi"}])`,
  anthropic: `from anthropic import Anthropic
from llmwatch import LLMWatch

monitor = LLMWatch(api_key="YOUR_PROJECT_API_KEY", endpoint="${endpoint}")
client = monitor.wrap_anthropic(Anthropic())

msg = client.messages.create(model="claude-sonnet-4", max_tokens=512,
                             messages=[{"role": "user", "content": "Hi"}])
# Cache reads/writes are normalized: input_tokens includes cached tokens.`,
  compatible: `# Groq, OpenRouter, Ollama (/v1) and other OpenAI-compatible APIs
from openai import OpenAI
client = monitor.wrap_openai(
    OpenAI(base_url="http://localhost:11434/v1", api_key="ollama"),
    provider="ollama",
)`,
  custom: `# Any provider: context manager, decorator or manual record
with monitor.trace("agent-run-42"):              # groups calls under one trace_id
    with monitor.track("custom", "my-model", application="agent") as span:
        out = my_llm(prompt)
        span.set_usage(input_tokens=out.prompt_tokens, output_tokens=out.completion_tokens)

@monitor.observe("vertex", "gemini-2.0-flash", usage=lambda r: {"input_tokens": r.in_tok, "output_tokens": r.out_tok})
async def call(prompt): ...

monitor.flush()   # e.g. before a serverless function returns`,
  rest: `curl -X POST ${endpoint}/api/v1/telemetry \\
  -H "Authorization: Bearer YOUR_PROJECT_API_KEY" -H "Content-Type: application/json" \\
  -d '{"event_id":"8b0c2f6e-retry-safe-id","provider":"openai","model":"gpt-4o-mini",
       "timestamp":"2026-01-01T12:00:00Z","input_tokens":1200,"cached_tokens":800,
       "output_tokens":150,"latency_ms":930,"status":"success","application":"support-bot"}'`,
});

const PROVIDERS = [
  ["OpenAI", "Native adapter", "chat.completions, responses · sync/async · streaming TTFT"],
  ["Anthropic", "Native adapter", "messages.create · sync/async · stream=True · cache tokens"],
  ["Groq", "OpenAI-compatible", "wrap_openai(..., provider='groq')"],
  ["OpenRouter", "OpenAI-compatible", "wrap_openai(..., provider='openrouter')"],
  ["Ollama (local)", "OpenAI-compatible", "wrap_openai(..., provider='ollama')"],
  ["Google Gemini", "Generic", "monitor.track / @monitor.observe"],
  ["Anything else", "Generic / REST", "track, observe, record or POST /api/v1/telemetry"],
];

export default function IntegrationsPage() {
  const [tab, setTab] = useState<"openai" | "anthropic" | "compatible" | "custom" | "rest">("openai");
  const code = snippets(API_URL)[tab];
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Python SDK" description="Telemetry is buffered and sent from a background thread with retries; a monitoring failure never interrupts your LLM call."
          action={<CopyButton text={code} />} />
        <CardBody className="space-y-3">
          <Tabs value={tab} onChange={setTab} options={[{ value: "openai", label: "OpenAI" }, { value: "anthropic", label: "Anthropic" }, { value: "compatible", label: "OpenAI-compatible" }, { value: "custom", label: "Custom provider" }, { value: "rest", label: "REST API" }]} />
          <pre className="overflow-x-auto rounded-md bg-muted p-4 text-xs leading-relaxed"><code>{code}</code></pre>
        </CardBody>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Provider support" />
          <Table><thead><tr><Th>Provider</Th><Th>Integration</Th><Th>Notes</Th></tr></thead>
            <tbody>{PROVIDERS.map(([p, t, n]) => <tr key={p}><Td className="font-medium">{p}</Td><Td><Badge variant={t === "Native adapter" ? "success" : "outline"}>{t}</Badge></Td><Td className="whitespace-normal text-xs text-muted-foreground">{n}</Td></tr>)}</tbody></Table>
        </Card>
        <Card>
          <CardHeader title="What gets sent" />
          <CardBody className="space-y-2 text-sm text-muted-foreground">
            <p><b className="text-foreground">Sent:</b> provider, model, timestamps, token counts (input incl. cached, cached, output), latency, time to first token, status, error category, request & trace IDs, sanitized metadata, and a SHA-256 prompt fingerprint for duplicate detection.</p>
            <p><b className="text-foreground">Not sent by default:</b> prompts and responses. Opt in with <code>LLMWatch(capture_content=True)</code> <i>and</i> enable prompt storage in Settings; content is redacted and truncated server-side.</p>
            <p><b className="text-foreground">Idempotency:</b> each event carries an <code>event_id</code>; retries reuse it, so duplicates never double-count cost.</p>
            <p><b className="text-foreground">Alerting webhooks</b> are configured per rule under Budget and Alerts (https, public hosts only).</p>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
