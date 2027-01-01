"""Seed catalogue of providers, models, and estimated pricing.

Prices are estimated list prices (USD per 1M tokens) for cost comparison
only. They are not billing data and must be reviewed against current
provider pricing before any real deployment.
"""
from .models import Model, ModelPricing, Provider

CATALOG = [
    # provider, model, tier, premium_baseline, input $/1M, output $/1M
    ("groq", "llama-3.1-8b-instant", "cheap", False, 0.05, 0.08),
    ("gemini", "gemini-2.0-flash-lite", "cheap", False, 0.075, 0.30),
    ("groq", "llama-3.3-70b-versatile", "strong", False, 0.59, 0.79),
    ("gemini", "gemini-2.5-flash", "strong", True, 0.30, 2.50),
]


def seed_catalog(db):
    for provider_name, model_name, tier, premium, price_in, price_out in CATALOG:
        provider = db.query(Provider).filter_by(name=provider_name).first()
        if provider is None:
            provider = Provider(name=provider_name)
            db.add(provider)
            db.flush()
        model = db.query(Model).filter_by(name=model_name).first()
        if model is None:
            model = Model(provider_id=provider.id, name=model_name, tier=tier,
                          is_premium_baseline=premium)
            db.add(model)
            db.flush()
            db.add(ModelPricing(model_id=model.id, input_usd_per_1m=price_in,
                                output_usd_per_1m=price_out))
    db.commit()


def latest_pricing(db, model_id):
    return (db.query(ModelPricing).filter_by(model_id=model_id)
            .order_by(ModelPricing.effective_at.desc(), ModelPricing.id.desc()).first())


def estimate_cost(pricing, input_tokens, output_tokens):
    if pricing is None:
        return 0.0
    return (input_tokens * pricing.input_usd_per_1m
            + output_tokens * pricing.output_usd_per_1m) / 1_000_000
