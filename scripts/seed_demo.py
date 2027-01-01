"""Seed a demo project with mock traffic and one evaluation run.

Usage (from repo root):
  python scripts/seed_demo.py

Creates (or reuses) a "demo" project, sends a spread of simple and hard
prompts through the real routing/provider code in mock mode so the
dashboard charts have data on first visit, then runs one routed vs
premium-only evaluation inline. Everything is mock and labelled as such;
no API keys are needed or used. Safe to run more than once: repeat prompts
become cache hits, exactly like real traffic would.
"""
import hashlib
import time

from _bootstrap import open_db

from app.catalog import estimate_cost, latest_pricing
from app.evals import create_eval_pair, execute_run
from app.models import ApiKey, Model, Project, Provider, RequestLog
from app.providers import call_model
from app.routing import classify
from app.security import generate_api_key, hash_api_key

DEMO_PROMPTS = [
    "Say hello in one line.",
    "What is the capital of France?",
    "Summarise why the monsoon matters for farming in two lines.",
    "Translate 'good morning' to Hindi.",
    "Write a haiku about rain on a hostel roof.",
    "List three uses of a bicycle in a small town.",
    "Prove step by step that the sum of the first n odd numbers is n squared.",
    "Debug this recursive function and analyse the complexity trade-offs step by step.",
    "Derive step by step the integral of x squared and explain the power rule.",
    "Compare and contrast TCP and UDP step by step for a video-call app.",
    "Architect a rate limiter and compare token bucket trade-offs step by step.",
    "Explain step by step why database indexes speed up reads but slow writes.",
] * 4  # repeats become cache hits, like real repeat traffic


def main():
    db = open_db()
    project = db.query(Project).filter_by(name="demo").first()
    if project is None:
        project = Project(name="demo", budget_usd=1.0)
        db.add(project)
        db.flush()
        raw_key = generate_api_key()
        db.add(ApiKey(project_id=project.id, key_hash=hash_api_key(raw_key),
                      key_prefix=raw_key[:11]))
        db.commit()
        db.refresh(project)
        print(f"Created demo project. API key (shown once): {raw_key}")
    else:
        print("Reusing existing demo project.")

    premium = db.query(Model).filter_by(is_premium_baseline=True).first()
    seen = set()
    for prompt in DEMO_PROMPTS:
        tier, reason = classify(prompt)
        candidates = (db.query(Model).filter_by(tier=tier).all())
        model = min(candidates,
                    key=lambda m: latest_pricing(db, m.id).output_usd_per_1m)
        provider = db.query(Provider).filter_by(id=model.provider_id).first()
        started = time.perf_counter()
        answer, input_tokens, output_tokens = call_model(
            provider.name, model.name, prompt, 256)
        latency = (time.perf_counter() - started) * 1000
        cache_hit = prompt in seen
        seen.add(prompt)
        db.add(RequestLog(
            project_id=project.id, model_id=model.id,
            prompt_hash=hashlib.sha256(prompt.encode()).hexdigest(),
            prompt_preview=prompt[:200],
            routing_reason=reason + ("; exact-prompt cache hit (seeded demo)"
                                     if cache_hit else " (seeded demo)"),
            status="cache_hit" if cache_hit else "success",
            cache_hit=cache_hit,
            input_tokens=input_tokens, output_tokens=output_tokens,
            estimated_cost_usd=0.0 if cache_hit else estimate_cost(
                latest_pricing(db, model.id), input_tokens, output_tokens),
            premium_cost_usd=0.0 if cache_hit else estimate_cost(
                latest_pricing(db, premium.id), input_tokens, output_tokens),
            latency_ms=latency,
        ))
    db.commit()
    print(f"Seeded {len(DEMO_PROMPTS)} demo requests (mock mode).")

    runs = [execute_run(db, run) for run in create_eval_pair(db)]
    for run in runs:
        print(f"Eval {run.mode}: quality {run.quality_score:.2f} "
              f"({run.passed_count}/{run.prompt_count} passed), "
              f"estimated cost ${run.total_cost_usd:.6f} (mock answers)")
    db.close()


if __name__ == "__main__":
    main()
