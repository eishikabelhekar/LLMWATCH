"""Locust load test for LLMWatch.

Two user types:
  * SDKClient  — posts telemetry batches with a project API key (ingestion path)
  * Analyst    — browses dashboard endpoints with a user token (query path)

Run against a demo stack:
  LLMWATCH_API_KEY=lw_test_demo0000000000000000000000000000 \
  locust -f loadtest/locustfile.py --host http://localhost:8000 -u 50 -r 10 -t 2m --headless

Targets from the PRD: standard filtered dashboard queries p95 < 2 s; ingestion keeps up with load.
For load tests raise RATE_LIMIT_* on the API or the limiter will (correctly) return 429s.
"""
import os
import random
import uuid
from datetime import datetime, timezone

from locust import HttpUser, between, task

API_KEY = os.getenv("LLMWATCH_API_KEY", "lw_test_demo0000000000000000000000000000")
MODELS = [("openai", "gpt-4o-mini"), ("openai", "gpt-4o"), ("anthropic", "claude-haiku-3.5"), ("google", "gemini-2.0-flash")]


def make_event():
    prov, model = random.choice(MODELS)
    inp = int(random.lognormvariate(7, 0.5))
    stream = random.random() < 0.5
    lat = random.lognormvariate(7.2, 0.4)
    return {
        "event_id": uuid.uuid4().hex, "provider": prov, "model": model,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "input_tokens": inp, "cached_tokens": int(inp * random.random() * 0.5), "output_tokens": int(random.lognormvariate(5, 0.5)),
        "latency_ms": lat, "time_to_first_token_ms": lat * 0.3 if stream else None, "is_streaming": stream,
        "status": "error" if random.random() < 0.02 else "success", "application": "loadtest",
        "metadata": {"loadtest": True},
    }


class SDKClient(HttpUser):
    weight = 3
    wait_time = between(0.5, 2)

    @task(5)
    def batch(self):
        self.client.post("/api/v1/telemetry/batch", json={"events": [make_event() for _ in range(random.randint(10, 100))]},
                         headers={"Authorization": f"Bearer {API_KEY}"}, name="/telemetry/batch")

    @task(1)
    def single(self):
        self.client.post("/api/v1/telemetry", json=make_event(), headers={"Authorization": f"Bearer {API_KEY}"}, name="/telemetry")

    @task(1)
    def duplicate_retry(self):
        ev = make_event()
        for _ in range(2):  # SDK retry with the same event_id must be accepted idempotently
            self.client.post("/api/v1/telemetry", json=ev, headers={"Authorization": f"Bearer {API_KEY}"}, name="/telemetry (retry)")


class Analyst(HttpUser):
    weight = 1
    wait_time = between(1, 3)

    def on_start(self):
        token = os.getenv("LLMWATCH_USER_TOKEN")
        if not token:
            token = self.client.post("/api/v1/auth/demo-login").json()["access_token"]
        self.h = {"Authorization": f"Bearer {token}"}

    @task(4)
    def overview(self):
        self.client.get(f"/api/v1/analytics/overview?days={random.choice([1, 7, 30])}", headers=self.h, name="/analytics/overview")

    @task(2)
    def latency(self):
        self.client.get("/api/v1/analytics/latency?days=7", headers=self.h, name="/analytics/latency")

    @task(2)
    def cost(self):
        self.client.get("/api/v1/analytics/cost?days=30", headers=self.h, name="/analytics/cost")

    @task(2)
    def requests(self):
        self.client.get("/api/v1/requests?days=7&page_size=50&sort=latency_ms", headers=self.h, name="/requests")

    @task(1)
    def models(self):
        self.client.get(f"/api/v1/analytics/models?days=7&provider={random.choice(MODELS)[0]}", headers=self.h, name="/analytics/models")
