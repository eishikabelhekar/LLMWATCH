"""EXAMPLE pricing for demo mode only.

These figures are illustrative placeholders, labelled is_example=True, and are NOT a statement of any
provider's current prices. Before relying on cost numbers, add price versions from each provider's
official pricing page (source_url) via Settings -> Pricing registry or POST /api/v1/pricing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import LLMModel, ModelPricing, Provider

PROVIDERS = {
    "openai": ("OpenAI", "https://openai.com/api/pricing/"),
    "anthropic": ("Anthropic", "https://www.anthropic.com/pricing#api"),
    "google": ("Google Gemini", "https://ai.google.dev/gemini-api/docs/pricing"),
    "groq": ("Groq", "https://groq.com/pricing/"),
    "openrouter": ("OpenRouter", "https://openrouter.ai/models"),
    "ollama": ("Ollama (local)", None),
}

EPOCH = datetime(2024, 1, 1, tzinfo=timezone.utc)

# (provider, model, version, input, output, cached_input, effective_from, effective_to, rules)
EXAMPLE_PRICES = [
    ("openai", "gpt-4o", "example-v1", "2.50", "10.00", "1.25", EPOCH, None, {}),
    ("openai", "gpt-4o-mini", "example-v1", "0.20", "0.80", "0.10", EPOCH, "PRICE_CHANGE", {}),
    ("openai", "gpt-4o-mini", "example-v2", "0.15", "0.60", "0.075", "PRICE_CHANGE", None, {}),
    ("anthropic", "claude-sonnet-4", "example-v1", "3.00", "15.00", "0.30", EPOCH, None,
     {"tiers": [{"min_input_tokens": 200000, "input_per_mtok": "6.00", "output_per_mtok": "22.50", "cached_input_per_mtok": "0.60"}]}),
    ("anthropic", "claude-haiku-3.5", "example-v1", "0.80", "4.00", "0.08", EPOCH, None, {}),
    ("google", "gemini-2.0-flash", "example-v1", "0.10", "0.40", "0.025", EPOCH, None, {}),
    ("groq", "llama-3.3-70b-versatile", "example-v1", "0.59", "0.79", None, EPOCH, None, {}),
    ("ollama", "llama3.1:8b", "local-zero", "0", "0", None, EPOCH, None, {"note": "local inference, no API charge"}),
    # openrouter/deepseek-chat intentionally has NO price -> demonstrates "unknown" cost handling.
]


def seed_example_pricing(db: Session, price_change_at: datetime) -> None:
    provs = {}
    for slug, (name, url) in PROVIDERS.items():
        p = db.scalar(select(Provider).where(Provider.slug == slug))
        if p is None:
            p = Provider(slug=slug, name=name, pricing_url=url)
            db.add(p)
            db.flush()
        provs[slug] = p
    models = {}
    for prov, model, *_ in EXAMPLE_PRICES + [("openrouter", "deepseek-chat")]:
        key = (prov, model)
        if key in models:
            continue
        m = db.scalar(select(LLMModel).where(LLMModel.provider_id == provs[prov].id, LLMModel.slug == model))
        if m is None:
            m = LLMModel(provider_id=provs[prov].id, slug=model, display_name=model)
            db.add(m)
            db.flush()
        models[key] = m
    for prov, model, version, pin, pout, pc, start, end, rules in EXAMPLE_PRICES:
        m = models[(prov, model)]
        start = price_change_at if start == "PRICE_CHANGE" else start
        end = price_change_at if end == "PRICE_CHANGE" else end
        exists = db.scalar(select(ModelPricing).where(ModelPricing.model_id == m.id, ModelPricing.version == version))
        if exists:
            exists.effective_from, exists.effective_to = start, end
            continue
        db.add(ModelPricing(model_id=m.id, version=version, input_per_mtok=Decimal(pin), output_per_mtok=Decimal(pout),
                            cached_input_per_mtok=Decimal(pc) if pc is not None else None, effective_from=start, effective_to=end,
                            source_url=PROVIDERS[prov][1], is_example=True, rules=rules,
                            notes="EXAMPLE price for demo mode. Verify against the provider's official pricing page before use."))
    db.commit()
