import hashlib
import math
import time

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from .cache import cache, cache_key
from .catalog import estimate_cost, latest_pricing, seed_catalog
from .config import settings
from .db import Base, SessionLocal, engine, get_db
from .evals import create_eval_pair, execute_run, run_summary
from .models import ApiKey, EvalRun, Model, Project, Provider, RequestLog, User
from .providers import ProviderError, call_model
from .ratelimit import limiter
from .webhooks import crossed_thresholds, send_budget_alert
from .routing import classify, estimate_tokens
from .schemas import ChatRequest, ChatResponse, ProjectCreate, ProjectCreated, ProjectOut
from .security import generate_api_key, hash_api_key

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_catalog(db)
    finally:
        db.close()
    yield


app = FastAPI(title="RouteWise", version="0.3.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                   allow_methods=["*"], allow_headers=["*"])



def project_spent(db, project_id):
    return float(db.query(func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0))
                 .filter(RequestLog.project_id == project_id).scalar())


def project_out(db, project):
    spent = project_spent(db, project.id)
    return {"id": project.id, "name": project.name, "budget_usd": project.budget_usd,
            "spent_usd": round(spent, 8),
            "budget_used_pct": round(100 * spent / project.budget_usd, 2) if project.budget_usd else 0.0,
            "webhook_url": project.webhook_url}


@app.get("/health")
def health():
    return {"status": "ok", "version": "0.3.0", "mock_mode": settings.mock_mode,
            "database": "postgresql" if settings.database_url.startswith("postgres") else "sqlite"}


@app.post("/projects", response_model=ProjectCreated, status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    owner_id = None
    if payload.owner_email:
        user = db.query(User).filter_by(email=payload.owner_email).first()
        if user is None:
            user = User(email=payload.owner_email)
            db.add(user)
            db.flush()
        owner_id = user.id
    project = Project(name=payload.name, budget_usd=payload.budget_usd, owner_id=owner_id,
                      webhook_url=payload.webhook_url)
    db.add(project)
    db.flush()
    raw_key = generate_api_key()
    db.add(ApiKey(project_id=project.id, key_hash=hash_api_key(raw_key),
                  key_prefix=raw_key[:11]))
    db.commit()
    return {**project_out(db, project), "api_key": raw_key}


@app.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)):
    return [project_out(db, p) for p in db.query(Project).order_by(Project.id).all()]


def authenticate(db, authorization):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing API key. Send Authorization: Bearer <key>.")
    key = db.query(ApiKey).filter_by(key_hash=hash_api_key(authorization[7:].strip()),
                                     revoked=False).first()
    if key is None:
        raise HTTPException(401, "Invalid or revoked API key.")
    return db.query(Project).filter_by(id=key.project_id).first(), key


def models_for_tier(db, tier):
    # Cheapest estimated output price first within the tier.
    rows = (db.query(Model).join(Provider).filter(Model.tier == tier).all())
    def sort_key(model):
        pricing = latest_pricing(db, model.id)
        return pricing.output_usd_per_1m if pricing else 1e9
    return sorted(rows, key=sort_key)


def premium_model(db):
    return db.query(Model).filter_by(is_premium_baseline=True).first()


def log_request(db, **kwargs):
    row = RequestLog(**kwargs)
    db.add(row)
    db.commit()
    return row


def maybe_send_budget_alerts(db, project, spent_before, spent_after):
    """Fire 80%/100% budget webhooks once each; never raise."""
    if not project.webhook_url or not project.budget_usd:
        return
    before_pct = 100 * spent_before / project.budget_usd
    after_pct = 100 * spent_after / project.budget_usd
    for threshold in crossed_thresholds(before_pct, after_pct):
        flag = f"budget_alert_{threshold}_sent"
        if getattr(project, flag):
            continue
        payload = {
            "event": "budget_threshold_crossed",
            "project_id": project.id,
            "project_name": project.name,
            "threshold_pct": threshold,
            "budget_usd": project.budget_usd,
            "spent_usd": round(spent_after, 8),
            "budget_used_pct": round(after_pct, 2),
            "estimated": True,
        }
        try:
            delivered = send_budget_alert(project.webhook_url, payload)
        except Exception:
            delivered = False
        if delivered:
            setattr(project, flag, True)
            db.commit()


@app.post("/v1/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, authorization: str | None = Header(default=None),
         db: Session = Depends(get_db)):
    started = time.perf_counter()
    project, api_key = authenticate(db, authorization)
    allowed, retry_after = limiter.check(api_key.id, settings.rate_limit_per_minute)
    if not allowed:
        raise HTTPException(
            429,
            f"Rate limit exceeded: {settings.rate_limit_per_minute} requests "
            f"per minute for this API key. Retry in {retry_after:.0f}s.",
            headers={"Retry-After": str(max(1, round(retry_after)))})
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(422, "Prompt must not be empty.")
    if len(prompt) > settings.max_prompt_chars:
        raise HTTPException(422, f"Prompt exceeds {settings.max_prompt_chars} characters.")
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
    preview = " ".join(prompt.split())[:200]
    if payload.tier == "auto":
        tier, reason = classify(prompt)
    else:
        tier = payload.tier
        reason = f"{tier} model: tier override requested by caller"
    premium = premium_model(db)
    premium_pricing = latest_pricing(db, premium.id) if premium else None

    cached = cache.get(cache_key(project.id, prompt, payload.tier))
    if cached:
        latency = (time.perf_counter() - started) * 1000
        log_request(db, project_id=project.id, model_id=cached["model_id"],
                    prompt_hash=prompt_hash, prompt_preview=preview,
                    routing_reason=reason + "; exact-prompt cache hit",
                    status="cache_hit", cache_hit=True,
                    input_tokens=cached["input_tokens"], output_tokens=cached["output_tokens"],
                    estimated_cost_usd=0.0, premium_cost_usd=0.0, latency_ms=latency)
        return {**cached["response"], "cache_hit": True, "estimated_cost_usd": 0.0,
                "latency_ms": round(latency, 2)}

    candidates = models_for_tier(db, tier)
    if not candidates:
        raise HTTPException(503, f"No models configured for tier {tier}.")
    input_estimate = estimate_tokens(prompt)
    worst_case = max(estimate_cost(latest_pricing(db, m.id), input_estimate,
                                   payload.max_tokens) for m in candidates)
    spent = project_spent(db, project.id)
    if spent + worst_case > project.budget_usd:
        raise HTTPException(402, f"Project budget exceeded: spent ${spent:.6f} of "
                                 f"${project.budget_usd:.6f} budget; this request could "
                                 f"cost up to ${worst_case:.6f} (estimated).")

    errors = []
    for attempt, model in enumerate(candidates):
        provider = db.query(Provider).filter_by(id=model.provider_id).first()
        try:
            answer, input_tokens, output_tokens = call_model(
                provider.name, model.name, prompt, payload.max_tokens, attempt=attempt)
        except ProviderError as exc:
            errors.append(f"{model.name}: {exc}")
            continue
        latency = (time.perf_counter() - started) * 1000
        cost = estimate_cost(latest_pricing(db, model.id), input_tokens, output_tokens)
        premium_cost = estimate_cost(premium_pricing, input_tokens, output_tokens)
        final_reason = reason if attempt == 0 else (
            reason + f"; fallback after {errors[-1]}")
        response = {"answer": answer, "model": model.name, "provider": provider.name,
                    "tier": tier, "routing_reason": final_reason, "cache_hit": False,
                    "input_tokens": input_tokens, "output_tokens": output_tokens,
                    "estimated_cost_usd": round(cost, 8), "latency_ms": round(latency, 2),
                    "mock": settings.mock_mode}
        log_request(db, project_id=project.id, model_id=model.id, prompt_hash=prompt_hash,
                    prompt_preview=preview, routing_reason=final_reason, status="success",
                    cache_hit=False, input_tokens=input_tokens, output_tokens=output_tokens,
                    estimated_cost_usd=cost, premium_cost_usd=premium_cost,
                    latency_ms=latency, error="; ".join(errors) or None)
        cache.set(cache_key(project.id, prompt, payload.tier),
                  {"model_id": model.id, "input_tokens": input_tokens,
                   "output_tokens": output_tokens, "response": response})
        maybe_send_budget_alerts(db, project, spent, spent + cost)
        return response

    latency = (time.perf_counter() - started) * 1000
    log_request(db, project_id=project.id, model_id=None, prompt_hash=prompt_hash,
                prompt_preview=preview, routing_reason=reason, status="error",
                cache_hit=False, input_tokens=input_estimate, output_tokens=0,
                estimated_cost_usd=0.0, premium_cost_usd=0.0, latency_ms=latency,
                error="; ".join(errors))
    raise HTTPException(502, "All providers failed: " + "; ".join(errors))


def latency_percentile(db, pct):
    """Percentile via one indexed ORDER BY ... LIMIT 1 OFFSET n query,
    instead of loading every latency into Python."""
    count = (db.query(func.count(RequestLog.id))
             .filter(RequestLog.status != "error").scalar()) or 0
    if not count:
        return 0.0
    index = min(count - 1, max(0, math.ceil(pct / 100 * count) - 1))
    value = (db.query(RequestLog.latency_ms)
             .filter(RequestLog.status != "error")
             .order_by(RequestLog.latency_ms)
             .offset(index).limit(1).scalar())
    return round(float(value or 0.0), 2)


@app.get("/dashboard/summary")
def dashboard_summary(db: Session = Depends(get_db)):
    # All aggregates run in SQL (counts, sums, joins, group-bys) so the
    # dashboard stays fast as the request log grows; nothing loads the
    # whole table into Python. scripts/benchmark.py measures these queries.
    totals = db.query(
        func.count(RequestLog.id),
        func.coalesce(func.sum(case(
            (RequestLog.status == "success", 1), else_=0)), 0),
        func.coalesce(func.sum(case(
            (RequestLog.cache_hit.is_(True), 1), else_=0)), 0),
        func.coalesce(func.sum(case(
            (RequestLog.status == "error", 1), else_=0)), 0),
        func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0),
        func.coalesce(func.sum(RequestLog.premium_cost_usd), 0.0),
    ).one()
    total, successful, cache_hits, errors, total_cost, premium_cost = totals
    total_cost, premium_cost = float(total_cost), float(premium_cost)

    model_mix = []
    mix_rows = (db.query(Model.name, Model.tier, func.count(RequestLog.id),
                         func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0))
                .join(RequestLog, RequestLog.model_id == Model.id)
                .group_by(Model.name, Model.tier).all())
    for name, tier, count, cost in mix_rows:
        model_mix.append({"model": name, "tier": tier, "requests": count,
                          "estimated_cost_usd": round(float(cost), 8)})

    spend_rows = (db.query(Project.id, Project.name, Project.budget_usd,
                           func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0))
                  .outerjoin(RequestLog, RequestLog.project_id == Project.id)
                  .group_by(Project.id, Project.name, Project.budget_usd)
                  .order_by(Project.id).all())
    spend_by_project = [{
        "id": project_id, "name": name, "budget_usd": budget,
        "spent_usd": round(float(spent), 8),
        "budget_used_pct": round(100 * float(spent) / budget, 2) if budget else 0.0,
    } for project_id, name, budget, spent in spend_rows]

    return {
        "total_requests": int(total),
        "successful_requests": int(successful),
        "cache_hits": int(cache_hits),
        "errors": int(errors),
        "estimated_cost_usd": round(total_cost, 8),
        "premium_only_cost_usd": round(premium_cost, 8),
        "estimated_cost_saved_usd": round(premium_cost - total_cost, 8),
        "latency_p50_ms": latency_percentile(db, 50),
        "latency_p95_ms": latency_percentile(db, 95),
        "mock_mode": settings.mock_mode,
        "model_mix": model_mix,
        "spend_by_project": spend_by_project,
    }


@app.get("/requests")
def list_requests(q: str = "", status: str = "", model: str = "",
                  project_id: int | None = None,
                  page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  db: Session = Depends(get_db)):
    query = (db.query(RequestLog, Model.name, Project.name)
             .outerjoin(Model, RequestLog.model_id == Model.id)
             .join(Project, RequestLog.project_id == Project.id))
    if q:
        query = query.filter(RequestLog.prompt_preview.ilike(f"%{q}%"))
    if status:
        query = query.filter(RequestLog.status == status)
    if model:
        query = query.filter(Model.name == model)
    if project_id is not None:
        query = query.filter(RequestLog.project_id == project_id)
    total = query.count()
    rows = (query.order_by(RequestLog.created_at.desc(), RequestLog.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    items = [{
        "id": r.id, "project": project_name, "model": model_name,
        "prompt_preview": r.prompt_preview, "routing_reason": r.routing_reason,
        "status": r.status, "cache_hit": r.cache_hit,
        "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
        "estimated_cost_usd": round(r.estimated_cost_usd, 8),
        "latency_ms": round(r.latency_ms, 2),
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r, model_name, project_name in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "pages": math.ceil(total / page_size) if total else 0}


@app.post("/evals/run", status_code=202)
def start_eval(db: Session = Depends(get_db)):
    """Queue a routed + premium-only evaluation pair.

    With EVAL_INLINE=1 (default, local/mock) both runs execute immediately
    in this process so the whole flow works with no extra service. With
    EVAL_INLINE=0 they stay queued for the separate worker service, which
    polls the eval_runs table.
    """
    runs = create_eval_pair(db)
    if settings.eval_inline:
        runs = [execute_run(db, run) for run in runs]
    return {"runs": [run_summary(db, run) for run in runs],
            "mock_mode": settings.mock_mode}


@app.get("/evals")
def list_evals(limit: int = Query(10, ge=1, le=50),
               db: Session = Depends(get_db)):
    runs = (db.query(EvalRun).order_by(EvalRun.created_at.desc(), EvalRun.id.desc())
            .limit(limit).all())
    return {"runs": [run_summary(db, run) for run in runs],
            "mock_mode": settings.mock_mode}
