from datetime import datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pytest

from app.services.pricing import PriceSpec, PricingRegistry, compute_cost
from app.services.stats import LogHistogram, pareto_frontier, percentiles
from tests.conftest import add_price

SPEC = PriceSpec(None, Decimal("2.50"), Decimal("10.00"), Decimal("1.25"), {})


def test_cost_formula_matches_definition():
    # C = (T_in * P_in + T_out * P_out) / 1e6
    assert compute_cost(SPEC, 1_000_000, 0) == Decimal("2.5")
    assert compute_cost(SPEC, 1200, 350) == Decimal("0.0065")  # (1200*2.5 + 350*10)/1e6


def test_cached_tokens_use_cached_rate_and_are_capped():
    # 1000 input of which 400 cached: 600*2.5 + 400*1.25 + 100*10 = 3000 -> 0.003
    assert compute_cost(SPEC, 1000, 100, 400) == Decimal("0.003")
    # cached can never exceed input
    assert compute_cost(SPEC, 100, 0, 500) == compute_cost(SPEC, 100, 0, 100)
    no_cache_rate = PriceSpec(None, Decimal("2.50"), Decimal("10"), None, {})
    assert compute_cost(no_cache_rate, 1000, 0, 400) == compute_cost(no_cache_rate, 1000, 0, 0)


def test_decimal_precision_for_tiny_requests():
    tiny = PriceSpec(None, Decimal("0.075"), Decimal("0.30"), None, {})
    c = compute_cost(tiny, 7, 3)
    assert isinstance(c, Decimal) and c == Decimal("0.0000014250")


def test_tiered_rules():
    spec = PriceSpec(None, Decimal("3"), Decimal("15"), None, {"tiers": [{"min_input_tokens": 200000, "input_per_mtok": "6", "output_per_mtok": "22.5"}]})
    assert compute_cost(spec, 100_000, 1000) == Decimal("0.315")
    assert compute_cost(spec, 250_000, 1000) == Decimal("1.5225")


def test_negative_tokens_rejected():
    with pytest.raises(ValueError):
        compute_cost(SPEC, -1, 0)


def test_pricing_version_selected_by_request_timestamp(db):
    change = datetime(2026, 6, 1, tzinfo=timezone.utc)
    add_price(db, pin="1.00", pout="2.00", end=change, version="old")
    add_price(db, pin="0.50", pout="1.00", start=change, version="new")
    reg = PricingRegistry(db)
    old, oid = reg.estimate("openai", "gpt-4o-mini", change - timedelta(seconds=1), 1_000_000, 0, 0)
    new, nid = reg.estimate("openai", "gpt-4o-mini", change, 1_000_000, 0, 0)
    assert (old, new) == (Decimal("1"), Decimal("0.5")) and oid != nid


def test_unknown_price_is_none_not_zero(db):
    est, pid = PricingRegistry(db).estimate("mystery", "model-x", datetime.now(timezone.utc), 1000, 1000, 0)
    assert est is None and pid is None


def test_dated_snapshot_resolves_to_base_model(db):
    add_price(db)
    est, _ = PricingRegistry(db).estimate("openai", "gpt-4o-mini-2024-07-18", datetime.now(timezone.utc), 1_000_000, 0, 0)
    assert est == Decimal("0.15")


def test_percentiles_on_raw_observations():
    vals = list(range(1, 101))
    p = percentiles(vals)
    assert p["p50"] == pytest.approx(50.5) and p["p95"] == pytest.approx(95.05) and p["p99"] == pytest.approx(99.01)
    assert percentiles([])["p95"] is None


def test_overall_p95_is_not_average_of_group_p95s():
    rng = np.random.default_rng(1)
    fast = rng.normal(200, 20, 9000)
    slow = rng.normal(3000, 300, 1000)
    avg_of_p95 = (percentiles(fast)["p95"] + percentiles(slow)["p95"]) / 2
    true = percentiles(np.concatenate([fast, slow]))["p95"]
    assert abs(true - avg_of_p95) > 500  # averaging would be badly wrong


def test_mergeable_histogram_quantiles_are_accurate():
    rng = np.random.default_rng(7)
    a, b = rng.lognormal(6, 0.5, 5000), rng.lognormal(7.5, 0.4, 3000)
    merged = LogHistogram.from_values(a).merge(LogHistogram.from_values(b))
    exact = np.percentile(np.concatenate([a, b]), [50, 95, 99])
    approx = [merged.quantile(q) for q in (0.5, 0.95, 0.99)]
    for e, x in zip(exact, approx):
        assert abs(x - e) / e < 0.03
    rt = LogHistogram.from_json(merged.to_json())
    assert rt.quantile(0.95) == merged.quantile(0.95)


def test_pareto_frontier():
    pts = [{"c": 1, "l": 5}, {"c": 2, "l": 2}, {"c": 3, "l": 3}, {"c": 0.5, "l": 9}, {"c": None, "l": 1}]
    assert pareto_frontier(pts, "c", "l") == {0, 1, 3}
