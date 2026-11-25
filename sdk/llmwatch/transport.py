"""Buffered, non-blocking telemetry transport.

Events are put on a bounded in-memory queue (never blocks the caller) and shipped in batches by a
daemon thread. Failed submissions are retried with exponential backoff + jitter; the event_id on each
event makes retries idempotent on the server. Nothing here ever raises into application code.
"""
from __future__ import annotations

import atexit
import logging
import os
import queue
import random
import threading
import time
from typing import Any

import httpx

log = logging.getLogger("llmwatch")

_FLUSH = object()
_STOP = object()


class Transport:
    def __init__(self, endpoint: str, api_key: str, *, max_batch: int = 100, flush_interval: float = 2.0,
                 max_queue: int = 10_000, timeout: float = 5.0, max_retries: int = 5, backoff_base: float = 0.5,
                 backoff_max: float = 30.0, http_client: httpx.Client | None = None, sleep=time.sleep):
        self.url = endpoint.rstrip("/") + "/api/v1/telemetry/batch"
        self.api_key = api_key
        self.max_batch = max(1, min(500, max_batch))
        self.flush_interval = flush_interval
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._client = http_client
        self._sleep = sleep
        self._q: queue.Queue = queue.Queue(maxsize=max_queue)
        self._thread: threading.Thread | None = None
        self._pid: int | None = None
        self._lock = threading.Lock()
        self._flushed = threading.Condition()
        self._flush_gen = 0
        self.stats = {"enqueued": 0, "sent": 0, "dropped_queue_full": 0, "dropped_after_retries": 0,
                      "rejected": 0, "duplicates": 0, "batches": 0, "retries": 0}
        atexit.register(self.close)

    # ------------------------------------------------------------------ public
    def enqueue(self, event: dict[str, Any]) -> None:
        try:
            self._ensure_thread()
            self._q.put_nowait(event)
            self.stats["enqueued"] += 1
        except queue.Full:
            self.stats["dropped_queue_full"] += 1
        except Exception:  # pragma: no cover
            log.debug("llmwatch enqueue failed", exc_info=True)

    def flush(self, timeout: float = 10.0) -> bool:
        """Block until everything enqueued so far has been attempted."""
        try:
            if self._thread is None or not self._thread.is_alive():
                return self._q.empty()
            with self._flushed:
                target = self._flush_gen + 1
                self._q.put(_FLUSH, timeout=timeout)
                return self._flushed.wait_for(lambda: self._flush_gen >= target, timeout=timeout)
        except Exception:
            return False

    def close(self, timeout: float = 5.0) -> None:
        try:
            if self._thread is not None and self._thread.is_alive():
                self.flush(timeout)
                self._q.put(_STOP, timeout=1)
                self._thread.join(timeout)
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------ internals
    def _ensure_thread(self) -> None:
        pid = os.getpid()
        if self._thread is not None and self._thread.is_alive() and self._pid == pid:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and self._pid == pid:
                return
            if self._pid not in (None, pid):  # forked child: fresh queue, parent's buffer stays with parent
                self._q = queue.Queue(maxsize=self._q.maxsize)
                self._client = None
            self._pid = pid
            self._thread = threading.Thread(target=self._run, name="llmwatch-transport", daemon=True)
            self._thread.start()

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout)
        return self._client

    def _run(self) -> None:
        batch: list[dict] = []
        deadline = time.monotonic() + self.flush_interval
        while True:
            try:
                item = self._q.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                item = None
            if item is _STOP:
                self._send(batch)
                return
            if item is _FLUSH:
                # drain anything queued before the flush marker
                self._send(batch)
                batch = []
                with self._flushed:
                    self._flush_gen += 1
                    self._flushed.notify_all()
                deadline = time.monotonic() + self.flush_interval
                continue
            if item is not None:
                batch.append(item)
            if len(batch) >= self.max_batch or (batch and time.monotonic() >= deadline):
                self._send(batch)
                batch = []
            if time.monotonic() >= deadline:
                deadline = time.monotonic() + self.flush_interval

    def _send(self, batch: list[dict]) -> None:
        if not batch:
            return
        for i in range(0, len(batch), self.max_batch):
            self._send_chunk(batch[i:i + self.max_batch])

    def _send_chunk(self, chunk: list[dict]) -> None:
        headers = {"Authorization": f"Bearer {self.api_key}", "User-Agent": "llmwatch-python/0.1"}
        for attempt in range(self.max_retries + 1):
            retry_after = None
            try:
                r = self._http().post(self.url, json={"events": chunk}, headers=headers)
                if r.status_code < 300:
                    body = r.json() if r.content else {}
                    self.stats["sent"] += int(body.get("accepted", len(chunk)))
                    self.stats["duplicates"] += int(body.get("duplicates", 0))
                    self.stats["rejected"] += int(body.get("rejected", 0))
                    self.stats["batches"] += 1
                    return
                if r.status_code != 429 and r.status_code < 500:
                    # Permanent client error (bad key, validation): retrying will not help.
                    self.stats["rejected"] += len(chunk)
                    log.warning("llmwatch telemetry rejected (%s): %s", r.status_code, r.text[:200])
                    return
                ra = r.headers.get("Retry-After")
                retry_after = float(ra) if ra and ra.replace(".", "", 1).isdigit() else None
            except Exception as exc:  # network errors, timeouts
                log.debug("llmwatch send failed: %s", type(exc).__name__)
            if attempt == self.max_retries:
                break
            self.stats["retries"] += 1
            delay = retry_after if retry_after is not None else min(self.backoff_max, self.backoff_base * (2 ** attempt))
            self._sleep(delay * (0.5 + random.random() / 2) if retry_after is None else delay)
        self.stats["dropped_after_retries"] += len(chunk)


class NullTransport:
    """Used when monitoring is disabled or misconfigured: accepts and discards events."""

    def __init__(self) -> None:
        self.stats = {"enqueued": 0, "discarded": 0}

    def enqueue(self, event):
        self.stats["discarded"] += 1

    def flush(self, timeout: float = 0) -> bool:
        return True

    def close(self, timeout: float = 0) -> None:
        pass
