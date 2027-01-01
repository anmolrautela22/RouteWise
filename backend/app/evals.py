"""Evaluation harness: routed versus premium-only, scored deterministically.

The fixed prompt set lives in ``app/data/eval_prompts.json`` (50 prompts:
25 simple, 25 hard). An answer passes when every expected keyword appears in
it, case-insensitive. Two runs are created per evaluation: ``routed`` sends
each prompt through the normal complexity rules, ``premium_only`` sends
every prompt to the premium baseline model. Quality (fraction passed) and
estimated cost are stored per run and per prompt, with a per-category
breakdown, so "cheaper" can never quietly mean "worse".

Honesty note: in mock mode the answers are deterministic placeholders, so
mock quality numbers prove the harness, routing, and cost accounting only.
A real quality claim needs real provider keys (ROUTEWISE_MOCK=0).
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import case, func

from .catalog import estimate_cost, latest_pricing
from .models import EvalResult, EvalRun, Model, Provider
from .providers import ProviderError, call_model
from .routing import classify, get_routing_config

PROMPTS_PATH = Path(__file__).parent / "data" / "eval_prompts.json"
EVAL_MAX_TOKENS = 256


def load_prompts(path=PROMPTS_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["prompts"]


def score_answer(answer, expected_keywords):
    """Pass when every expected keyword appears in the answer."""
    text = (answer or "").lower()
    return all(keyword.lower() in text for keyword in expected_keywords)


def models_for_tier(db, tier):
    """Models in a tier, cheapest estimated output price first."""
    rows = (db.query(Model).filter(Model.tier == tier,
                                   Model.enabled.is_(True)).all())

    def sort_key(model):
        pricing = latest_pricing(db, model.id)
        return pricing.output_usd_per_1m if pricing else 1e9

    return sorted(rows, key=sort_key)


def premium_model(db):
    return db.query(Model).filter_by(is_premium_baseline=True).first()


def _candidates(db, mode, prompt, config=None):
    if mode == "premium_only":
        premium = premium_model(db)
        return ("premium", [premium] if premium and premium.enabled else [])
    tier, _reason = classify(prompt, config)
    return tier, models_for_tier(db, tier)


def execute_run(db, run, prompts=None):
    """Run one queued EvalRun to completion and store every result."""
    prompts = prompts if prompts is not None else load_prompts()
    routing_config = get_routing_config(db)
    run.status = "running"
    run.prompt_count = len(prompts)
    db.commit()
    passed = 0
    total_cost = 0.0
    try:
        for item in prompts:
            tier, candidates = _candidates(db, run.mode, item["prompt"], routing_config)
            answer, model_used, cost, error = "", None, 0.0, None
            for attempt, model in enumerate(candidates):
                provider = db.query(Provider).filter_by(id=model.provider_id).first()
                try:
                    answer, input_tokens, output_tokens = call_model(
                        provider.name, model.name, item["prompt"],
                        EVAL_MAX_TOKENS, attempt=attempt)
                except ProviderError as exc:
                    error = f"{model.name}: {exc}"
                    continue
                model_used = model
                cost = estimate_cost(latest_pricing(db, model.id),
                                     input_tokens, output_tokens)
                error = None
                break
            ok = bool(model_used) and score_answer(answer, item["expected"])
            passed += 1 if ok else 0
            total_cost += cost
            db.add(EvalResult(
                eval_run_id=run.id,
                prompt_id=item["id"],
                category=item["category"],
                difficulty=item["difficulty"],
                prompt=item["prompt"],
                expected=", ".join(item["expected"]),
                answer=answer if model_used else f"[error] {error or 'no model available'}",
                passed=ok,
                tier=tier,
                estimated_cost_usd=cost,
                model_id=model_used.id if model_used else None,
            ))
        run.passed_count = passed
        run.quality_score = passed / len(prompts) if prompts else 0.0
        run.total_cost_usd = total_cost
        run.status = "completed"
        run.error = None
    except Exception as exc:  # keep the run record honest, never crash caller
        run.status = "failed"
        run.error = str(exc)
    run.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)
    return run


def create_eval_pair(db):
    """Queue one routed run and one premium-only run."""
    runs = [EvalRun(mode=mode, status="queued")
            for mode in ("routed", "premium_only")]
    db.add_all(runs)
    db.commit()
    for run in runs:
        db.refresh(run)
    return runs


def run_summary(db, run):
    """Serialise a run with its per-category quality/cost breakdown."""
    category_rows = (
        db.query(EvalResult.category,
                 func.count(EvalResult.id),
                 func.coalesce(func.sum(
                     case((EvalResult.passed.is_(True), 1), else_=0)), 0),
                 func.coalesce(func.sum(EvalResult.estimated_cost_usd), 0.0))
        .filter(EvalResult.eval_run_id == run.id)
        .group_by(EvalResult.category)
        .order_by(EvalResult.category)
        .all()
    ) if run.status == "completed" else []
    categories = [{
        "category": category,
        "total": int(total),
        "passed": int(passed),
        "quality_score": round(passed / total, 4) if total else 0.0,
        "estimated_cost_usd": round(float(cost), 8),
    } for category, total, passed, cost in category_rows]
    return {
        "id": run.id,
        "mode": run.mode,
        "status": run.status,
        "quality_score": (round(run.quality_score, 4)
                          if run.quality_score is not None else None),
        "prompt_count": run.prompt_count,
        "passed_count": run.passed_count,
        "estimated_cost_usd": round(run.total_cost_usd, 8),
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "completed_at": (run.completed_at.isoformat()
                         if run.completed_at else None),
        "categories": categories,
    }
