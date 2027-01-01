"""Seed N synthetic request-log rows for performance testing.

Usage (from repo root):
  python scripts/seed_requests.py                 # 100,000 rows
  python scripts/seed_requests.py --count 20000   # smaller local run
  DATABASE_URL=postgresql+psycopg://... python scripts/seed_requests.py

Rows go to a dedicated "perf-seed" project so they never mix with real
demo traffic, and are clearly synthetic: deterministic RNG, model mix and
costs derived from the stored estimated pricing table.
"""
import argparse
import hashlib
import random
import time
from datetime import datetime, timedelta, timezone

from _bootstrap import database_kind, open_db

from app.catalog import estimate_cost, latest_pricing
from app.models import Model, Project, RequestLog

PROMPTS = [
    "Say hello in one line.", "Summarise this paragraph.",
    "What is the capital of France?", "Translate good morning to Hindi.",
    "Prove step by step that sorting networks work.",
    "Debug this function and analyse the complexity trade-offs.",
    "Write a haiku about rain.", "List three uses of a bicycle.",
    "Derive the integral of x squared step by step.",
    "Explain photosynthesis in two lines.",
]
REASONS = {
    "cheap": "cheap model: short, single-step request",
    "strong": "strong model: reasoning keyword, multi-step request",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100000)
    parser.add_argument("--project", default="perf-seed")
    args = parser.parse_args()

    db = open_db()
    project = db.query(Project).filter_by(name=args.project).first()
    if project is None:
        project = Project(name=args.project, budget_usd=100000.0)
        db.add(project)
        db.commit()
        db.refresh(project)
    models = db.query(Model).all()
    pricing = {m.id: latest_pricing(db, m.id) for m in models}
    premium = next(m for m in models if m.is_premium_baseline)
    cheap = [m for m in models if m.tier == "cheap"]
    strong = [m for m in models if m.tier == "strong"]

    rng = random.Random(42)
    now = datetime.now(timezone.utc)
    started = time.perf_counter()
    batch = []
    for i in range(args.count):
        hard = rng.random() < 0.35
        model = rng.choice(strong if hard else cheap)
        prompt = PROMPTS[i % len(PROMPTS)]
        input_tokens = rng.randint(8, 220)
        output_tokens = rng.randint(10, 260)
        roll = rng.random()
        status = "cache_hit" if roll < 0.12 else ("error" if roll < 0.14 else "success")
        cost = 0.0 if status != "success" else estimate_cost(
            pricing[model.id], input_tokens, output_tokens)
        premium_cost = 0.0 if status != "success" else estimate_cost(
            pricing[premium.id], input_tokens, output_tokens)
        batch.append({
            "project_id": project.id,
            "model_id": model.id if status != "error" else None,
            "prompt_hash": hashlib.sha256(f"{prompt}-{i}".encode()).hexdigest(),
            "prompt_preview": prompt[:200],
            "routing_reason": REASONS[model.tier],
            "status": status,
            "cache_hit": status == "cache_hit",
            "input_tokens": input_tokens,
            "output_tokens": output_tokens if status == "success" else 0,
            "estimated_cost_usd": cost,
            "premium_cost_usd": premium_cost,
            "latency_ms": round(rng.uniform(2, 900), 2),
            "error": "seeded error row" if status == "error" else None,
            "created_at": now - timedelta(seconds=rng.randint(0, 30 * 24 * 3600)),
        })
        if len(batch) >= 5000:
            db.bulk_insert_mappings(RequestLog, batch)
            db.commit()
            batch = []
    if batch:
        db.bulk_insert_mappings(RequestLog, batch)
        db.commit()
    total = db.query(RequestLog).count()
    print(f"Seeded {args.count} synthetic request rows into project "
          f"'{args.project}' on {database_kind()} in "
          f"{time.perf_counter() - started:.1f}s. Table now holds {total} rows.")
    db.close()


if __name__ == "__main__":
    main()
