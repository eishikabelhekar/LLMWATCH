"""Versioned pricing engine.

Normalized token semantics (the SDK and ingestion API use these everywhere):
  * input_tokens  = all prompt tokens, INCLUDING tokens served from cache
  * cached_tokens = the subset of input_tokens billed at the cached-input rate
  * output_tokens = completion tokens (including reasoning tokens where providers bill them as output)

Cost (prices per 1M tokens):
  C = ((T_in - T_cached) * P_in + T_cached * P_cached + T_out * P_out) / 1_000_000

If no cached rate is configured, cached tokens are billed at the input rate.
If no price applies at the request timestamp, cost is UNKNOWN (NULL), never zero.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import as_utc
from ..models import LLMModel, ModelPricing, Provider

MTOK = Decimal(1_000_000)
QUANT = Decimal("0.0000000001")  # 10 decimal places, matches the Money column


@dataclass(frozen=True)
class PriceSpec:
    pricing_id: uuid.UUID | None
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cached_input_per_mtok: Decimal | None
    rules: dict


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


def apply_tier(spec: PriceSpec, input_tokens: int) -> tuple[Decimal, Decimal, Decimal | None]:
    """Provider-specific tiering, e.g. long-context surcharges: rules.tiers sorted by min_input_tokens."""
    pin, pout, pcache = spec.input_per_mtok, spec.output_per_mtok, spec.cached_input_per_mtok
    tiers = sorted((spec.rules or {}).get("tiers", []), key=lambda t: t.get("min_input_tokens", 0))
    for tier in tiers:
        if input_tokens >= int(tier.get("min_input_tokens", 0)):
            pin = _d(tier.get("input_per_mtok", pin))
            pout = _d(tier.get("output_per_mtok", pout))
            if tier.get("cached_input_per_mtok") is not None:
                pcache = _d(tier["cached_input_per_mtok"])
    return pin, pout, pcache


def compute_cost(spec: PriceSpec, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> Decimal:
    if min(input_tokens, output_tokens, cached_tokens) < 0:
        raise ValueError("token counts must be non-negative")
    cached = min(cached_tokens, input_tokens)
    pin, pout, pcache = apply_tier(spec, input_tokens)
    pcache = pin if pcache is None else pcache
    total = (Decimal(input_tokens - cached) * pin + Decimal(cached) * pcache + Decimal(output_tokens) * pout) / MTOK
    return total.quantize(QUANT, rounding=ROUND_HALF_EVEN)


class PricingRegistry:
    """Resolves the applicable price version for (provider, model, timestamp). Caches per instance."""

    def __init__(self, db: Session):
        self.db = db
        self._model_cache: dict[tuple[str, str], LLMModel | None] = {}
        self._price_cache: dict[uuid.UUID, list[ModelPricing]] = {}

    def resolve_model(self, provider: str, model: str, create: bool = True) -> LLMModel | None:
        key = (provider, model)
        if key in self._model_cache:
            return self._model_cache[key]
        prov = self.db.scalar(select(Provider).where(Provider.slug == provider))
        if prov is None and create:
            prov = Provider(slug=provider, name=provider.title())
            self.db.add(prov)
            self.db.flush()
        found: LLMModel | None = None
        if prov is not None:
            found = self.db.scalar(select(LLMModel).where(LLMModel.provider_id == prov.id, LLMModel.slug == model))
            if found is None:
                # Dated snapshots, e.g. "gpt-4o-mini-2024-07-18" -> longest registered prefix "gpt-4o-mini"
                candidates = self.db.scalars(select(LLMModel).where(LLMModel.provider_id == prov.id)).all()
                prefixed = [m for m in candidates if model.startswith(m.slug + "-") or model.startswith(m.slug + "@")]
                if prefixed:
                    found = max(prefixed, key=lambda m: len(m.slug))
            if found is None and create:
                found = LLMModel(provider_id=prov.id, slug=model, display_name=model)
                self.db.add(found)
                self.db.flush()
        self._model_cache[key] = found
        return found

    def _versions(self, model_id: uuid.UUID) -> list[ModelPricing]:
        if model_id not in self._price_cache:
            self._price_cache[model_id] = list(
                self.db.scalars(
                    select(ModelPricing).where(ModelPricing.model_id == model_id).order_by(ModelPricing.effective_from.desc())
                )
            )
        return self._price_cache[model_id]

    def price_at(self, provider: str, model: str, ts: datetime) -> PriceSpec | None:
        m = self.resolve_model(provider, model)
        if m is None:
            return None
        ts = as_utc(ts)
        for p in self._versions(m.id):  # newest first
            start, end = as_utc(p.effective_from), as_utc(p.effective_to)
            if start <= ts and (end is None or ts < end):
                return PriceSpec(p.id, _d(p.input_per_mtok), _d(p.output_per_mtok),
                                 None if p.cached_input_per_mtok is None else _d(p.cached_input_per_mtok), p.rules or {})
        return None

    def estimate(self, provider: str, model: str, ts: datetime, input_tokens: int, output_tokens: int, cached_tokens: int):
        spec = self.price_at(provider, model, ts)
        if spec is None:
            return None, None
        return compute_cost(spec, input_tokens, output_tokens, cached_tokens), spec.pricing_id


def pricing_overlaps(db: Session, model_id: uuid.UUID, start: datetime, end: datetime | None, exclude: uuid.UUID | None = None) -> bool:
    q = select(ModelPricing.id).where(ModelPricing.model_id == model_id)
    if exclude:
        q = q.where(ModelPricing.id != exclude)
    q = q.where(or_(ModelPricing.effective_to.is_(None), ModelPricing.effective_to > start))
    if end is not None:
        q = q.where(ModelPricing.effective_from < end)
    return db.scalar(q.limit(1)) is not None
