"""Statistics primitives.

Percentiles are always computed from raw observations (or by merging histograms, never by
averaging per-group percentiles). `LogHistogram` is a mergeable distribution used for rollups:
buckets grow geometrically (~2% relative error), so merged quantiles stay accurate.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np

PERCENTILES = (50, 90, 95, 99)


def percentiles(values: Sequence[float] | np.ndarray, ps: Iterable[float] = PERCENTILES) -> dict[str, float | None]:
    arr = np.asarray([v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))], dtype=float)
    if arr.size == 0:
        return {f"p{int(p)}": None for p in ps}
    # "linear" (type 7) matches PostgreSQL percentile_cont.
    return {f"p{int(p)}": float(np.percentile(arr, p, method="linear")) for p in ps}


class LogHistogram:
    GAMMA = 1.04  # bucket width ratio -> relative error <= 2%
    _LOG_GAMMA = math.log(GAMMA)

    def __init__(self, counts: dict[int, int] | None = None, zero: int = 0):
        self.counts: dict[int, int] = dict(counts or {})
        self.zero = zero

    def add(self, value: float, n: int = 1) -> None:
        if value <= 1e-9:
            self.zero += n
            return
        idx = math.ceil(math.log(value) / self._LOG_GAMMA)
        self.counts[idx] = self.counts.get(idx, 0) + n

    @property
    def total(self) -> int:
        return self.zero + sum(self.counts.values())

    def merge(self, other: LogHistogram) -> LogHistogram:
        out = LogHistogram(self.counts, self.zero + other.zero)
        for k, v in other.counts.items():
            out.counts[k] = out.counts.get(k, 0) + v
        return out

    def quantile(self, q: float) -> float | None:
        n = self.total
        if n == 0:
            return None
        rank = q * (n - 1)
        if rank < self.zero:
            return 0.0
        seen = self.zero
        for idx in sorted(self.counts):
            seen += self.counts[idx]
            if seen > rank:
                # midpoint of bucket (gamma^(i-1), gamma^i] in log space
                return 2 * self.GAMMA ** idx / (1 + self.GAMMA)
        return 2 * self.GAMMA ** max(self.counts) / (1 + self.GAMMA)

    def to_json(self) -> dict:
        return {"g": self.GAMMA, "z": self.zero, "c": {str(k): v for k, v in self.counts.items()}}

    @classmethod
    def from_json(cls, data: dict | None) -> LogHistogram:
        if not data:
            return cls()
        return cls({int(k): int(v) for k, v in data.get("c", {}).items()}, int(data.get("z", 0)))

    @classmethod
    def from_values(cls, values: Iterable[float]) -> LogHistogram:
        h = cls()
        for v in values:
            h.add(float(v))
        return h


LATENCY_BUCKETS_MS = [0, 100, 250, 500, 750, 1000, 1500, 2000, 3000, 5000, 7500, 10000, 15000, 30000, math.inf]


def histogram(values: Sequence[float], edges: Sequence[float] = LATENCY_BUCKETS_MS) -> list[dict]:
    arr = np.asarray(values, dtype=float)
    counts, _ = np.histogram(arr, bins=np.asarray(edges, dtype=float)) if arr.size else (np.zeros(len(edges) - 1, int), None)
    out = []
    for i, c in enumerate(counts):
        lo, hi = edges[i], edges[i + 1]
        label = f"{_fmt(lo)}–{_fmt(hi)}" if hi != math.inf else f"≥{_fmt(lo)}"
        out.append({"bucket": label, "min_ms": lo, "max_ms": None if hi == math.inf else hi, "count": int(c)})
    return out


def _fmt(ms: float) -> str:
    return f"{ms / 1000:g}s" if ms >= 1000 else f"{ms:g}ms"


def pareto_frontier(points: list[dict], x: str, y: str) -> set[int]:
    """Indices of points not dominated on (lower x, lower y). Points with None are excluded."""
    idx = [i for i, p in enumerate(points) if p.get(x) is not None and p.get(y) is not None]
    frontier = set()
    for i in idx:
        dominated = any(
            points[j][x] <= points[i][x] and points[j][y] <= points[i][y]
            and (points[j][x] < points[i][x] or points[j][y] < points[i][y])
            for j in idx if j != i
        )
        if not dominated:
            frontier.add(i)
    return frontier
