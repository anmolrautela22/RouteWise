import csv
import hashlib
import hmac
import json
import io
import math
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import case, func, or_, text
from sqlalchemy.orm import Session

from .budgets import ensure_alert_period, is_monthly, period_key, period_start
from .cache import cache, cache_key
from .circuit import breaker
from .catalog import estimate_cost, latest_pricing, seed_catalog
from .config import settings
from .db import Base, SessionLocal, engine, get_db
from .evals import create_eval_pair, execute_run, run_summary
from .models import (ApiKey, EvalRun, Model, ModelPricing, Project, Provider,
                     RequestLog, User, WebhookDelivery)
from .providers import ProviderError, call_model
from .ratelimit import limiter
from .webhooks import crossed_thresholds, send_budget_alert
from .routing import (classify, estimate_tokens, get_routing_config,
                      save_routing_config)
from .schemas import (ApiKeyOut, ApiKeyRotated, ChatRequest, ChatResponse,
                      ConfigImport,
                      ModelPatch, OpenAIChatRequest, ProjectCreate,
                      ProjectCreated, ProjectOut, PurgeRequests,
                      RoutingSettingsPatch)
from .similarity import similarity_cache
from .security import generate_api_key, hash_api_key

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_catalog(db)
        get_routing_config(db)
    finally:
        db.close()
    yield


OPENAPI_TAGS = [
    {"name": "Chat",
     "description": "Send prompts through the router. Per-project API "
                    "key in the Authorization header."},
    {"name": "Projects",
     "description": "Projects, budgets, and their API keys."},
    {"name": "Models",
     "description": "The model catalogue: tiers, estimated prices, "
                    "enabled state."},
    {"name": "Dashboard",
     "description": "Aggregates for the dashboard: spend, savings, "
                    "latency, daily usage."},
    {"name": "Requests",
     "description": "The request log: search, detail, CSV export."},
    {"name": "Evaluations",
     "description": "Routed versus premium-only quality checks."},
    {"name": "Webhooks",
     "description": "Budget-alert delivery log: every attempt, "
                    "delivered or not."},
    {"name": "Settings",
     "description": "Editable routing rules."},
    {"name": "Admin",
     "description": "Retention and other operator controls."},
    {"name": "Health",
     "description": "Liveness and readiness checks."},
]

app = FastAPI(
    title="RouteWise",
    version="0.9.0",
    lifespan=lifespan,
    description=(
        "A cost-aware model router. Simple requests go to cheap models, "
        "hard requests to strong models, and every decision is logged, "
        "priced (estimated), and visible. Mock providers run by default, "
        "so the whole API works with no provider keys."),
    openapi_tags=OPENAPI_TAGS,
)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                   allow_methods=["*"], allow_headers=["*"])



def project_spent(db, project, now=None):
    """Estimated spend counting against the budget right now.

    Monthly projects count only the current UTC calendar month;
    lifetime projects count everything in the log.
    """
    query = (db.query(func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0))
             .filter(RequestLog.project_id == project.id))
    if is_monthly(project):
        query = query.filter(RequestLog.created_at >= period_start(now))
    return float(query.scalar())


def project_lifetime_spent(db, project):
    return float(db.query(func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0))
                 .filter(RequestLog.project_id == project.id).scalar())


def project_out(db, project):
    spent = project_spent(db, project)
    monthly = is_monthly(project)
    return {"id": project.id, "name": project.name,
            "budget_usd": project.budget_usd,
            "budget_period": project.budget_period or "none",
            "spent_usd": round(spent, 8),
            "lifetime_spent_usd": round(
                project_lifetime_spent(db, project) if monthly else spent, 8),
            "budget_period_start": (period_start().date().isoformat()
                                    if monthly else None),
            "budget_used_pct": round(100 * spent / project.budget_usd, 2) if project.budget_usd else 0.0,
            "webhook_url": project.webhook_url,
            "rate_limit_per_minute": project.rate_limit_per_minute}


def require_admin(x_admin_token: str | None = Header(default=None,
                                                      alias="X-Admin-Token"),
                  authorization: str | None = Header(default=None)):
    """Guard dashboard/project/key/eval endpoints when ADMIN_TOKEN is set.

    Unset keeps the open local behaviour. Chat endpoints never use this;
    they keep per-project API-key auth.
    """
    if not settings.admin_token:
        return
    supplied = x_admin_token
    if not supplied and authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not hmac.compare_digest(supplied, settings.admin_token):
        raise HTTPException(
            401, "Admin token required. Send it in the X-Admin-Token header.",
            headers={"WWW-Authenticate": "Bearer"})


ADMIN = [Depends(require_admin)]


@app.get("/health", tags=["Health"], summary="Liveness check")
def health():
    """Lightweight liveness probe for uptime checks."""
    return {"status": "ok", "version": "0.9.0", "mock_mode": settings.mock_mode,
            "log_prompts": settings.log_prompts,
            "database": "postgresql" if settings.database_url.startswith("postgres") else "sqlite"}


@app.get("/health/ready", tags=["Health"],
         summary="Readiness: database, cache mode, provider circuits")
def health_ready(db: Session = Depends(get_db)):
    """Readiness: database reachable, cache mode, provider circuits.

    Reports state only, never keys or connection strings.
    """
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        database_ok = False
    providers = [row.name for row in db.query(Provider).order_by(Provider.name).all()] \
        if database_ok else []
    circuits = breaker.snapshot(settings.circuit_failure_threshold,
                                settings.circuit_cooldown_seconds)
    for name in providers:
        circuits.setdefault(name, {"state": "closed",
                                   "consecutive_failures": 0,
                                   "cooldown_remaining_seconds": 0.0})
    return {
        "status": "ready" if database_ok else "not_ready",
        "version": "0.9.0",
        "mock_mode": settings.mock_mode,
        "database": {
            "kind": "postgresql" if settings.database_url.startswith("postgres") else "sqlite",
            "reachable": database_ok,
        },
        "cache": {
            "mode": getattr(cache, "mode", "memory"),
            "similarity_enabled": settings.similarity_cache_enabled,
            "similarity_threshold": settings.similarity_cache_threshold,
            "similarity_entries": len(similarity_cache),
        },
        "provider_circuits": circuits,
    }


@app.post("/projects", response_model=ProjectCreated, status_code=201,
          dependencies=ADMIN, tags=["Projects"],
          summary="Create a project and its first API key")
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    """Create a project with a budget and its first API key.

    The key is shown once in this reply; only its hash is stored.
    budget_period "monthly" makes the budget reset each UTC month.
    """
    owner_id = None
    if payload.owner_email:
        user = db.query(User).filter_by(email=payload.owner_email).first()
        if user is None:
            user = User(email=payload.owner_email)
            db.add(user)
            db.flush()
        owner_id = user.id
    project = Project(
        name=payload.name, budget_usd=payload.budget_usd, owner_id=owner_id,
        budget_period=payload.budget_period,
        budget_alert_period=(period_key()
                             if payload.budget_period == "monthly" else None),
        webhook_url=payload.webhook_url,
        rate_limit_per_minute=payload.rate_limit_per_minute)
    db.add(project)
    db.flush()
    raw_key = generate_api_key()
    db.add(ApiKey(project_id=project.id, key_hash=hash_api_key(raw_key),
                  key_prefix=raw_key[:11]))
    db.commit()
    return {**project_out(db, project), "api_key": raw_key}


@app.get("/projects", response_model=list[ProjectOut], dependencies=ADMIN,
         tags=["Projects"], summary="List projects with budget usage")
def list_projects(db: Session = Depends(get_db)):
    """Every project with estimated spend against its budget.

    Monthly projects report this month's spend, plus lifetime spend.
    """
    return [project_out(db, p) for p in db.query(Project).order_by(Project.id).all()]


def model_out(db, model):
    provider = db.query(Provider).filter_by(id=model.provider_id).first()
    pricing = latest_pricing(db, model.id)
    return {
        "id": model.id,
        "name": model.name,
        "provider": provider.name if provider else None,
        "tier": model.tier,
        "is_premium_baseline": model.is_premium_baseline,
        "enabled": model.enabled,
        "input_usd_per_1m": pricing.input_usd_per_1m if pricing else None,
        "output_usd_per_1m": pricing.output_usd_per_1m if pricing else None,
        "pricing_updated_at": (pricing.effective_at.isoformat()
                               if pricing and pricing.effective_at else None),
        "prices_are_estimates": True,
    }


@app.get("/models", dependencies=ADMIN, tags=["Models"],
         summary="List the model catalogue")
def list_models(db: Session = Depends(get_db)):
    """The model catalogue: providers, tiers, estimated prices, state."""
    models = (db.query(Model).join(Provider)
              .order_by(Model.tier, Provider.name, Model.name).all())
    return {"models": [model_out(db, model) for model in models]}


@app.patch("/models/{model_id}", dependencies=ADMIN, tags=["Models"],
           summary="Update a model's estimated prices or enabled state")
def update_model(model_id: int, payload: ModelPatch,
                 db: Session = Depends(get_db)):
    """Update estimated pricing and/or enable or disable a model.

    A price change adds a new pricing row instead of rewriting the old
    one, so past cost estimates keep the prices they were made with.
    Disabled models are skipped by routing, with the skip logged.
    """
    if (payload.input_usd_per_1m is None
            and payload.output_usd_per_1m is None
            and payload.enabled is None):
        raise HTTPException(
            422, "Nothing to update: send input_usd_per_1m, "
                 "output_usd_per_1m, and/or enabled.")
    model = db.query(Model).filter_by(id=model_id).first()
    if model is None:
        raise HTTPException(404, f"No model with id {model_id}.")
    if (payload.input_usd_per_1m is not None
            or payload.output_usd_per_1m is not None):
        current = latest_pricing(db, model.id)
        db.add(ModelPricing(
            model_id=model.id,
            input_usd_per_1m=(payload.input_usd_per_1m
                              if payload.input_usd_per_1m is not None
                              else (current.input_usd_per_1m if current else 0.0)),
            output_usd_per_1m=(payload.output_usd_per_1m
                               if payload.output_usd_per_1m is not None
                               else (current.output_usd_per_1m if current else 0.0))))
    if payload.enabled is not None:
        model.enabled = payload.enabled
    db.commit()
    db.refresh(model)
    return model_out(db, model)


def api_key_out(key):
    return {"id": key.id, "project_id": key.project_id,
            "masked_key": f"{key.key_prefix}…",
            "revoked": key.revoked,
            "created_at": key.created_at.isoformat() if key.created_at else None}


def _project_or_404(db, project_id):
    project = db.query(Project).filter_by(id=project_id).first()
    if project is None:
        raise HTTPException(404, f"No project with id {project_id}.")
    return project


def _key_or_404(db, project_id, key_id):
    key = (db.query(ApiKey)
           .filter_by(id=key_id, project_id=project_id).first())
    if key is None:
        raise HTTPException(404, f"No API key {key_id} on project {project_id}.")
    return key


@app.get("/projects/{project_id}/keys", response_model=list[ApiKeyOut],
         dependencies=ADMIN, tags=["Projects"],
         summary="List a project's API keys, masked")
def list_project_keys(project_id: int, db: Session = Depends(get_db)):
    _project_or_404(db, project_id)
    keys = (db.query(ApiKey).filter_by(project_id=project_id)
            .order_by(ApiKey.id).all())
    return [api_key_out(key) for key in keys]


@app.post("/projects/{project_id}/keys/{key_id}/revoke",
          response_model=ApiKeyOut, dependencies=ADMIN, tags=["Projects"],
          summary="Revoke an API key")
def revoke_project_key(project_id: int, key_id: int,
                       db: Session = Depends(get_db)):
    _project_or_404(db, project_id)
    key = _key_or_404(db, project_id, key_id)
    key.revoked = True
    db.commit()
    return api_key_out(key)


@app.post("/projects/{project_id}/keys/{key_id}/rotate",
          response_model=ApiKeyRotated, dependencies=ADMIN, tags=["Projects"],
          summary="Rotate an API key")
def rotate_project_key(project_id: int, key_id: int,
                       db: Session = Depends(get_db)):
    """Revoke the old key and issue a replacement, shown once."""
    _project_or_404(db, project_id)
    old_key = _key_or_404(db, project_id, key_id)
    old_key.revoked = True
    raw_key = generate_api_key()
    new_key = ApiKey(project_id=project_id, key_hash=hash_api_key(raw_key),
                     key_prefix=raw_key[:11])
    db.add(new_key)
    db.commit()
    db.refresh(new_key)
    return {"api_key": raw_key, "key": api_key_out(new_key),
            "revoked_key_id": old_key.id}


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
    # Disabled models are skipped by routing.
    rows = (db.query(Model).join(Provider)
            .filter(Model.tier == tier, Model.enabled.is_(True)).all())
    def sort_key(model):
        pricing = latest_pricing(db, model.id)
        return pricing.output_usd_per_1m if pricing else 1e9
    return sorted(rows, key=sort_key)


def disabled_models_for_tier(db, tier):
    return (db.query(Model).filter(Model.tier == tier,
                                   Model.enabled.is_(False))
            .order_by(Model.name).all())


def premium_model(db):
    return db.query(Model).filter_by(is_premium_baseline=True).first()


def log_request(db, **kwargs):
    if not settings.log_prompts:
        # Privacy mode: keep the hash, drop the text. The preview is a
        # short hash marker so lists and detail views show the request
        # was redacted rather than pretending it was empty.
        prompt_hash = kwargs.get("prompt_hash") or ""
        kwargs["prompt_preview"] = (
            f"[redacted sha256:{prompt_hash[:12]}]" if prompt_hash
            else "[redacted]")
        kwargs["prompt_text"] = None
        kwargs["answer_text"] = None
    row = RequestLog(**kwargs)
    db.add(row)
    db.commit()
    return row


def maybe_send_budget_alerts(db, project, spent_before, spent_after):
    """Fire 80%/100% budget webhooks once each per period; never raise."""
    ensure_alert_period(db, project)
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
            "budget_period": project.budget_period or "none",
            "budget_period_start": (period_start().date().isoformat()
                                    if is_monthly(project) else None),
            "estimated": True,
        }
        try:
            result = send_budget_alert(project.webhook_url, payload)
        except Exception as exc:
            result = (False, None, f"{type(exc).__name__}: {exc}")
        if isinstance(result, tuple):
            delivered, status_code, error = result
        else:
            # Plain True/False senders (tests, simple stubs) still work.
            delivered = bool(result)
            status_code = None
            error = None if delivered else "delivery failed"
        # Every attempt lands in the delivery log, success or failure,
        # so a silent webhook is visible instead of a mystery. The log
        # write itself is best-effort too: it must never break chat.
        try:
            db.add(WebhookDelivery(
                project_id=project.id, threshold_pct=threshold,
                budget_period=project.budget_period or "none",
                period=(period_key() if is_monthly(project) else None),
                success=bool(delivered), status_code=status_code,
                error=error))
            if delivered:
                setattr(project, flag, True)
            db.commit()
        except Exception:
            db.rollback()


def execute_chat(db, project, api_key, prompt, tier_request, max_tokens,
                 forced_model=None):
    """Shared routing core for /v1/chat and /v1/chat/completions."""
    started = time.perf_counter()
    # A project's own limit wins over the global default; 0 on the
    # project means unlimited even when a global limit is set. The
    # window is still counted per API key.
    rate_limit = (project.rate_limit_per_minute
                  if project.rate_limit_per_minute is not None
                  else settings.rate_limit_per_minute)
    allowed, retry_after = limiter.check(api_key.id, rate_limit)
    if not allowed:
        raise HTTPException(
            429,
            f"Rate limit exceeded: {rate_limit} requests "
            f"per minute for this API key. Retry in {retry_after:.0f}s.",
            headers={"Retry-After": str(max(1, round(retry_after)))})
    prompt = prompt.strip()
    if not prompt:
        raise HTTPException(422, "Prompt must not be empty.")
    if len(prompt) > settings.max_prompt_chars:
        raise HTTPException(422, f"Prompt exceeds {settings.max_prompt_chars} characters.")
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
    preview = " ".join(prompt.split())[:200]
    if forced_model is not None:
        if not forced_model.enabled:
            raise HTTPException(
                503, f"Model {forced_model.name} is disabled in the "
                     f"catalogue. Enable it or choose another model.")
        tier = forced_model.tier
        reason = f"{tier} model: {forced_model.name} requested by caller"
    elif tier_request == "auto":
        tier, reason = classify(prompt, get_routing_config(db))
    else:
        tier = tier_request
        reason = f"{tier} model: tier override requested by caller"
    cache_scope = forced_model.name if forced_model else tier_request
    # Similarity answers are scoped by resolved tier (or pinned model),
    # so a cheap-tier answer is never served to a strong-tier request.
    similarity_scope = f"model:{forced_model.name}" if forced_model else tier
    premium = premium_model(db)
    premium_pricing = latest_pricing(db, premium.id) if premium else None

    def serve_cached(cached, cache_type, similarity, note):
        latency = (time.perf_counter() - started) * 1000
        final_reason = reason + note
        log_request(db, project_id=project.id, model_id=cached["model_id"],
                    prompt_hash=prompt_hash, prompt_preview=preview,
                    prompt_text=prompt,
                    answer_text=cached["response"]["answer"],
                    cache_type=cache_type, similarity=similarity,
                    fallback_chain="[]",
                    routing_reason=final_reason,
                    status="cache_hit", cache_hit=True,
                    input_tokens=cached["input_tokens"],
                    output_tokens=cached["output_tokens"],
                    estimated_cost_usd=0.0, premium_cost_usd=0.0,
                    latency_ms=latency)
        return {**cached["response"], "cache_hit": True,
                "cache_type": cache_type, "similarity": similarity,
                "routing_reason": final_reason,
                "estimated_cost_usd": 0.0,
                "latency_ms": round(latency, 2)}

    cached = cache.get(cache_key(project.id, prompt, cache_scope))
    if cached:
        return serve_cached(cached, "exact", 1.0, "; exact-prompt cache hit")

    if settings.similarity_cache_enabled:
        similarity_cache.max_entries = max(
            1, settings.similarity_cache_max_entries)
        match = similarity_cache.find(
            project.id, similarity_scope, prompt,
            settings.similarity_cache_threshold)
        if match:
            payload, score = match
            return serve_cached(
                payload, "similarity", round(score, 4),
                f"; near-duplicate cache hit (similarity {score:.2f})")

    candidates = [forced_model] if forced_model else models_for_tier(db, tier)
    disabled = [] if forced_model else disabled_models_for_tier(db, tier)
    if disabled:
        reason += "; skipped disabled model(s): " + ", ".join(
            model.name for model in disabled)
    if not candidates:
        raise HTTPException(
            503, f"No enabled models available for tier {tier}." +
            (" Disabled: " + ", ".join(m.name for m in disabled) + "."
             if disabled else ""))
    input_estimate = estimate_tokens(prompt)
    worst_case = max(estimate_cost(latest_pricing(db, m.id), input_estimate,
                                   max_tokens) for m in candidates)
    ensure_alert_period(db, project)
    spent = project_spent(db, project)
    if spent + worst_case > project.budget_usd:
        period_note = (" this month" if is_monthly(project) else "")
        raise HTTPException(402, f"Project budget exceeded: spent ${spent:.6f} of "
                                 f"${project.budget_usd:.6f} budget{period_note}; this "
                                 f"request could cost up to ${worst_case:.6f} (estimated).")

    errors = []
    for attempt, model in enumerate(candidates):
        provider = db.query(Provider).filter_by(id=model.provider_id).first()
        allowed, skip_reason = breaker.allow(
            provider.name, settings.circuit_failure_threshold,
            settings.circuit_cooldown_seconds)
        if not allowed:
            errors.append(f"{model.name}: skipped, {skip_reason}")
            continue
        try:
            answer, input_tokens, output_tokens = call_model(
                provider.name, model.name, prompt, max_tokens, attempt=attempt)
        except ProviderError as exc:
            breaker.record_failure(
                provider.name, settings.circuit_failure_threshold,
                settings.circuit_cooldown_seconds)
            errors.append(f"{model.name}: {exc}")
            continue
        breaker.record_success(provider.name)
        latency = (time.perf_counter() - started) * 1000
        cost = estimate_cost(latest_pricing(db, model.id), input_tokens, output_tokens)
        premium_cost = estimate_cost(premium_pricing, input_tokens, output_tokens)
        final_reason = reason if not errors else (
            reason + "; fallback after " + "; ".join(errors))
        response = {"answer": answer, "model": model.name, "provider": provider.name,
                    "tier": tier, "routing_reason": final_reason, "cache_hit": False,
                    "cache_type": None, "similarity": None,
                    "input_tokens": input_tokens, "output_tokens": output_tokens,
                    "estimated_cost_usd": round(cost, 8), "latency_ms": round(latency, 2),
                    "mock": settings.mock_mode}
        log_request(db, project_id=project.id, model_id=model.id, prompt_hash=prompt_hash,
                    prompt_preview=preview, prompt_text=prompt,
                    answer_text=answer, cache_type="", similarity=None,
                    fallback_chain=json.dumps(errors + [f"{model.name}: ok"]),
                    routing_reason=final_reason, status="success",
                    cache_hit=False, input_tokens=input_tokens, output_tokens=output_tokens,
                    estimated_cost_usd=cost, premium_cost_usd=premium_cost,
                    latency_ms=latency, error="; ".join(errors) or None)
        payload = {"model_id": model.id, "input_tokens": input_tokens,
                   "output_tokens": output_tokens, "response": response}
        cache.set(cache_key(project.id, prompt, cache_scope), payload)
        if settings.similarity_cache_enabled:
            similarity_cache.max_entries = max(
                1, settings.similarity_cache_max_entries)
            similarity_cache.store(project.id, similarity_scope, prompt, payload)
        maybe_send_budget_alerts(db, project, spent, spent + cost)
        return response

    latency = (time.perf_counter() - started) * 1000
    log_request(db, project_id=project.id, model_id=None, prompt_hash=prompt_hash,
                prompt_preview=preview, prompt_text=prompt, answer_text="",
                cache_type="", similarity=None,
                fallback_chain=json.dumps(errors),
                routing_reason=reason, status="error",
                cache_hit=False, input_tokens=input_estimate, output_tokens=0,
                estimated_cost_usd=0.0, premium_cost_usd=0.0, latency_ms=latency,
                error="; ".join(errors))
    raise HTTPException(502, "All providers failed: " + "; ".join(errors))


@app.post("/v1/chat", response_model=ChatResponse, tags=["Chat"],
          summary="Send one prompt through the router")
def chat(payload: ChatRequest, authorization: str | None = Header(default=None),
         db: Session = Depends(get_db)):
    """Route one prompt to a cheap or strong model.

    Simple prompts go cheap, hard prompts go strong, repeats are
    served from cache for free, and the reply carries the routing
    reason and estimated cost. Send "tier": "cheap" or "strong" to
    override the complexity rules.
    """
    project, api_key = authenticate(db, authorization)
    return execute_chat(db, project, api_key, payload.prompt, payload.tier,
                        payload.max_tokens)


def _message_text(content):
    if isinstance(content, str):
        return content
    parts = [part.get("text", "") for part in content
             if isinstance(part, dict) and part.get("type") in (None, "text")]
    return " ".join(part for part in parts if part)


def _answer_chunks(answer, size=24):
    """Split an answer into word-boundary chunks that join back exactly."""
    chunks, current = [], ""
    for word in answer.split(" "):
        piece = word if not current else " " + word
        if current and len(current) + len(piece) > size:
            chunks.append(current)
            # Keep the separating space so chunks join back exactly.
            current = " " + word
        else:
            current += piece
    if current or not chunks:
        chunks.append(current)
    return chunks


def _stream_completion(result, requested):
    """Server-Sent Events in OpenAI chat.completion.chunk shape.

    Routing, auth, rate limiting, budget, cache, and logging already ran
    exactly once in execute_chat before this generator starts; this only
    frames the finished answer. Mock answers stream chunk by chunk, and
    real provider answers are streamed the same way once complete, so
    time-to-first-token is not improved for real providers yet.
    """
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())
    routewise = {
        "requested_model": requested,
        "provider": result["provider"],
        "tier": result["tier"],
        "routing_reason": result["routing_reason"],
        "cache_hit": result["cache_hit"],
        "estimated_cost_usd": result["estimated_cost_usd"],
        "latency_ms": result["latency_ms"],
        "mock": result["mock"],
    }

    def frame(delta, finish_reason=None, extra=None):
        chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": result["model"],
            "choices": [{"index": 0, "delta": delta,
                         "finish_reason": finish_reason}],
        }
        if extra:
            chunk.update(extra)
        return f"data: {json.dumps(chunk)}\n\n"

    yield frame({"role": "assistant", "content": ""})
    for piece in _answer_chunks(result["answer"]):
        yield frame({"content": piece})
    yield frame({}, finish_reason="stop", extra={
        "usage": {
            "prompt_tokens": result["input_tokens"],
            "completion_tokens": result["output_tokens"],
            "total_tokens": result["input_tokens"] + result["output_tokens"],
        },
        "routewise": routewise,
    })
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions", tags=["Chat"],
          summary="OpenAI-compatible chat completions, routed")
def chat_completions(payload: OpenAIChatRequest,
                     authorization: str | None = Header(default=None),
                     db: Session = Depends(get_db)):
    """OpenAI-compatible chat completions, routed by RouteWise.

    model="auto" lets the complexity rules decide, "cheap"/"strong" pin a
    tier, and a catalogue model name pins that model. The reply keeps the
    OpenAI shape; routing details ride along in a "routewise" field.
    """
    project, api_key = authenticate(db, authorization)
    turns = [(m.role, _message_text(m.content).strip()) for m in payload.messages]
    turns = [(role, text) for role, text in turns if text]
    if not turns:
        raise HTTPException(422, "messages must contain some text.")
    prompt = (turns[0][1] if len(turns) == 1
              else "\n".join(f"{role}: {text}" for role, text in turns))
    requested = payload.model.strip()
    forced_model = None
    tier_request = "auto"
    if requested in ("auto", "cheap", "strong"):
        tier_request = requested
    else:
        forced_model = db.query(Model).filter_by(name=requested).first()
        if forced_model is None:
            names = [m.name for m in db.query(Model).order_by(Model.name).all()]
            raise HTTPException(
                422, f"Unknown model '{requested}'. Use auto, cheap, strong, "
                     f"or one of: {', '.join(names)}.")
    result = execute_chat(db, project, api_key, prompt, tier_request,
                          payload.max_tokens or 256, forced_model=forced_model)
    if payload.stream:
        return StreamingResponse(
            _stream_completion(result, requested),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache",
                     "X-Accel-Buffering": "no"})
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": result["model"],
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": result["answer"]},
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens": result["input_tokens"],
            "completion_tokens": result["output_tokens"],
            "total_tokens": result["input_tokens"] + result["output_tokens"],
        },
        "routewise": {
            "requested_model": requested,
            "provider": result["provider"],
            "tier": result["tier"],
            "routing_reason": result["routing_reason"],
            "cache_hit": result["cache_hit"],
            "estimated_cost_usd": result["estimated_cost_usd"],
            "latency_ms": result["latency_ms"],
            "mock": result["mock"],
        },
    }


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


@app.get("/dashboard/summary", dependencies=ADMIN, tags=["Dashboard"],
         summary="Spend, savings, latency, and model mix")
def dashboard_summary(db: Session = Depends(get_db)):
    """Dashboard totals, computed in SQL.

    Estimated spend versus premium-only routing, cache hits, latency
    percentiles, model mix, and per-project budget usage (this
    month's spend for monthly projects).
    """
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

    # Token usage by model, aggregated in SQL. Only provider-answered
    # requests count: cache hits reuse an earlier answer and consume
    # no new tokens, so including them would double-count.
    tokens_by_model = []
    token_rows = (db.query(
                      Model.name, Model.tier,
                      func.coalesce(func.sum(RequestLog.input_tokens), 0),
                      func.coalesce(func.sum(RequestLog.output_tokens), 0),
                      func.count(RequestLog.id))
                  .join(RequestLog, RequestLog.model_id == Model.id)
                  .filter(RequestLog.status == "success")
                  .group_by(Model.name, Model.tier)
                  .order_by(Model.tier, Model.name).all())
    for name, tier, input_tokens, output_tokens, count in token_rows:
        tokens_by_model.append({
            "model": name, "tier": tier, "requests": int(count),
            "input_tokens": int(input_tokens),
            "output_tokens": int(output_tokens),
            "total_tokens": int(input_tokens) + int(output_tokens)})

    # Period spend in one aggregate: monthly projects count only rows
    # from the first of this UTC month, lifetime projects count all.
    period_spend = func.coalesce(func.sum(case(
        (or_(Project.budget_period != "monthly",
             RequestLog.created_at >= period_start()),
         RequestLog.estimated_cost_usd), else_=0.0)), 0.0)
    lifetime_spend = func.coalesce(
        func.sum(RequestLog.estimated_cost_usd), 0.0)
    spend_rows = (db.query(Project.id, Project.name, Project.budget_usd,
                           Project.budget_period,
                           Project.rate_limit_per_minute,
                           period_spend, lifetime_spend)
                  .outerjoin(RequestLog, RequestLog.project_id == Project.id)
                  .group_by(Project.id, Project.name, Project.budget_usd,
                            Project.budget_period,
                            Project.rate_limit_per_minute)
                  .order_by(Project.id).all())
    spend_by_project = [{
        "id": project_id, "name": name, "budget_usd": budget,
        "budget_period": period or "none",
        "rate_limit_per_minute": rate_limit,
        "spent_usd": round(float(spent), 8),
        "lifetime_spent_usd": round(float(lifetime), 8),
        "budget_period_start": (period_start().date().isoformat()
                                if period == "monthly" else None),
        "budget_used_pct": round(100 * float(spent) / budget, 2) if budget else 0.0,
    } for project_id, name, budget, period, rate_limit, spent, lifetime
       in spend_rows]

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
        "tokens_by_model": tokens_by_model,
        "spend_by_project": spend_by_project,
    }



@app.get("/dashboard/daily", dependencies=ADMIN, tags=["Dashboard"],
         summary="Per-day usage for the last N UTC days")
def dashboard_daily(days: int = Query(14, ge=1, le=90),
                    db: Session = Depends(get_db)):
    """Per-day usage for the last `days` UTC days, oldest first.

    One SQL aggregation grouped by calendar day (func.date works on both
    SQLite and PostgreSQL); days with no traffic are filled with zeros
    so the dashboard chart always has a full window.
    """
    today = datetime.now(timezone.utc).date()
    start_day = today - timedelta(days=days - 1)
    start = datetime(start_day.year, start_day.month, start_day.day,
                     tzinfo=timezone.utc)
    day = func.date(RequestLog.created_at)
    rows = (db.query(
                day,
                func.count(RequestLog.id),
                func.coalesce(func.sum(RequestLog.estimated_cost_usd), 0.0),
                func.coalesce(func.sum(case(
                    (RequestLog.cache_hit.is_(True), 1), else_=0)), 0),
                func.coalesce(func.sum(case(
                    (RequestLog.status == "error", 1), else_=0)), 0),
                func.coalesce(func.sum(case(
                    (Model.tier == "cheap", 1), else_=0)), 0),
                func.coalesce(func.sum(case(
                    (Model.tier == "strong", 1), else_=0)), 0),
            )
            .outerjoin(Model, RequestLog.model_id == Model.id)
            .filter(RequestLog.created_at >= start)
            .group_by(day)
            .all())
    by_day = {}
    for row in rows:
        key = row[0].isoformat() if hasattr(row[0], "isoformat") else str(row[0])
        by_day[key] = row
    result = []
    for offset in range(days):
        date = start_day + timedelta(days=offset)
        row = by_day.get(date.isoformat())
        result.append({
            "date": date.isoformat(),
            "requests": int(row[1]) if row else 0,
            "estimated_cost_usd": round(float(row[2]), 8) if row else 0.0,
            "cache_hits": int(row[3]) if row else 0,
            "errors": int(row[4]) if row else 0,
            "cheap_requests": int(row[5]) if row else 0,
            "strong_requests": int(row[6]) if row else 0,
        })
    return {"days": result}


def filtered_requests_query(db, q="", status="", model="", project_id=None):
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
    return query

@app.get("/requests", dependencies=ADMIN, tags=["Requests"],
         summary="Search and page through the request log")
def list_requests(q: str = "", status: str = "", model: str = "",
                  project_id: int | None = None,
                  page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  db: Session = Depends(get_db)):
    """Newest first, with search, status, model, and project filters."""
    query = filtered_requests_query(db, q, status, model, project_id)
    total = query.count()
    rows = (query.order_by(RequestLog.created_at.desc(), RequestLog.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    items = [{
        "id": r.id, "project": project_name, "model": model_name,
        "prompt_preview": r.prompt_preview, "routing_reason": r.routing_reason,
        "status": r.status, "cache_hit": r.cache_hit,
        "cache_type": r.cache_type or None, "similarity": r.similarity,
        "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
        "estimated_cost_usd": round(r.estimated_cost_usd, 8),
        "latency_ms": round(r.latency_ms, 2),
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r, model_name, project_name in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "pages": math.ceil(total / page_size) if total else 0}



CSV_COLUMNS = ["id", "created_at", "project", "model", "status", "cache_hit",
               "prompt_preview", "routing_reason", "input_tokens",
               "output_tokens", "estimated_cost_usd", "premium_cost_usd",
               "latency_ms", "error"]


def _csv_safe(value):
    """Neutralise spreadsheet formula injection in text cells."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@app.get("/requests/export.csv", dependencies=ADMIN, tags=["Requests"],
         summary="Download the request log as CSV")
def export_requests_csv(q: str = "", status: str = "", model: str = "",
                        project_id: int | None = None,
                        limit: int = Query(10000, ge=1, le=50000),
                        db: Session = Depends(get_db)):
    rows = (filtered_requests_query(db, q, status, model, project_id)
            .order_by(RequestLog.created_at.desc(), RequestLog.id.desc())
            .limit(limit).all())
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for r, model_name, project_name in rows:
        writer.writerow([
            r.id,
            r.created_at.isoformat() if r.created_at else "",
            _csv_safe(project_name), _csv_safe(model_name), r.status,
            str(r.cache_hit).lower(),
            # In privacy mode exports never carry prompt text, even for
            # rows logged before LOG_PROMPTS was turned off.
            _csv_safe(r.prompt_preview) if settings.log_prompts else "",
            _csv_safe(r.routing_reason), r.input_tokens, r.output_tokens,
            f"{r.estimated_cost_usd:.8f}", f"{r.premium_cost_usd:.8f}",
            f"{r.latency_ms:.2f}", _csv_safe(r.error),
        ])
    return StreamingResponse(
        iter([buffer.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition":
                 'attachment; filename="routewise-requests.csv"'})

@app.get("/requests/{request_id}", dependencies=ADMIN, tags=["Requests"],
         summary="One request in full")
def request_detail(request_id: int, db: Session = Depends(get_db)):
    """One request in full: prompt, answer, routing, fallback, cost."""
    row = (db.query(RequestLog, Model, Project)
           .outerjoin(Model, RequestLog.model_id == Model.id)
           .join(Project, RequestLog.project_id == Project.id)
           .filter(RequestLog.id == request_id).first())
    if row is None:
        raise HTTPException(404, f"No request with id {request_id}.")
    r, model, project = row
    provider = (db.query(Provider).filter_by(id=model.provider_id).first()
                if model else None)
    try:
        fallback_chain = json.loads(r.fallback_chain or "[]")
        if not isinstance(fallback_chain, list):
            fallback_chain = []
    except (ValueError, TypeError):
        fallback_chain = []
    if not fallback_chain and r.error:
        fallback_chain = [part.strip() for part in r.error.split(";")
                          if part.strip()]
    return {
        "id": r.id,
        "project": project.name,
        "project_id": project.id,
        "model": model.name if model else None,
        "provider": provider.name if provider else None,
        "tier": model.tier if model else None,
        "prompt": ((r.prompt_text or r.prompt_preview)
                   if r.prompt_text is not None else None),
        "answer": r.answer_text,
        "redacted": r.prompt_text is None and r.answer_text is None,
        "prompt_preview": r.prompt_preview,
        "routing_reason": r.routing_reason,
        "fallback_chain": fallback_chain,
        "status": r.status,
        "cache_hit": r.cache_hit,
        "cache_type": r.cache_type or None,
        "similarity": r.similarity,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "estimated_cost_usd": round(r.estimated_cost_usd, 8),
        "premium_cost_usd": round(r.premium_cost_usd, 8),
        "latency_ms": round(r.latency_ms, 2),
        "error": r.error,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@app.post("/evals/run", status_code=202, dependencies=ADMIN,
          tags=["Evaluations"],
          summary="Run routed versus premium-only evaluation")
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


@app.get("/evals", dependencies=ADMIN, tags=["Evaluations"],
         summary="Latest evaluation runs")
def list_evals(limit: int = Query(10, ge=1, le=50),
               db: Session = Depends(get_db)):
    runs = (db.query(EvalRun).order_by(EvalRun.created_at.desc(), EvalRun.id.desc())
            .limit(limit).all())
    return {"runs": [run_summary(db, run) for run in runs],
            "mock_mode": settings.mock_mode}


@app.get("/webhooks/deliveries", dependencies=ADMIN, tags=["Webhooks"],
         summary="Budget-alert webhook delivery log, newest first")
def list_webhook_deliveries(project_id: int | None = None,
                            page: int = Query(1, ge=1),
                            page_size: int = Query(20, ge=1, le=100),
                            db: Session = Depends(get_db)):
    """Every budget-alert attempt, delivered or not.

    Newest first, optionally filtered to one project. Each row says
    which threshold fired, which budget period it belonged to, and
    either the receiver's HTTP status code or the error that stopped
    delivery. Webhook URLs are not included; they can carry secrets.
    """
    query = (db.query(WebhookDelivery, Project.name)
             .join(Project, WebhookDelivery.project_id == Project.id))
    if project_id is not None:
        query = query.filter(WebhookDelivery.project_id == project_id)
    total = query.count()
    rows = (query.order_by(WebhookDelivery.attempted_at.desc(),
                           WebhookDelivery.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    items = [{
        "id": delivery.id,
        "project_id": delivery.project_id,
        "project": project_name,
        "threshold_pct": delivery.threshold_pct,
        "budget_period": delivery.budget_period,
        "period": delivery.period,
        "success": delivery.success,
        "status_code": delivery.status_code,
        "error": delivery.error,
        "attempted_at": (delivery.attempted_at.isoformat()
                         if delivery.attempted_at else None),
    } for delivery, project_name in rows]
    return {"items": items, "total": total, "page": page,
            "page_size": page_size,
            "pages": math.ceil(total / page_size) if total else 0}


@app.post("/admin/purge-requests", dependencies=ADMIN, tags=["Admin"],
          summary="Delete request-log rows older than N days")
def purge_requests(payload: PurgeRequests, db: Session = Depends(get_db)):
    """Retention purge: delete request-log rows older than the given age.

    Only the log rows go; projects, keys, budgets, and evaluations stay.
    Spend totals are computed from the log, so purging also removes
    that history from dashboard cost totals.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(
        days=payload.older_than_days)
    deleted = (db.query(RequestLog)
               .filter(RequestLog.created_at < cutoff)
               .delete(synchronize_session=False))
    db.commit()
    return {"deleted": int(deleted),
            "older_than_days": payload.older_than_days,
            "cutoff": cutoff.isoformat()}


def validate_routing_config(config):
    """Whole-config routing checks shared by PATCH and config import."""
    if config["medium_prompt_chars"] >= config["long_prompt_chars"]:
        raise HTTPException(
            422, "medium_prompt_chars must be below long_prompt_chars.")
    overlap = sorted(set(config["strong_keywords"])
                     & set(config["cheap_keywords"]))
    if overlap:
        raise HTTPException(
            422, "Keywords cannot be on both lists: " + ", ".join(overlap))


@app.get("/settings/routing", dependencies=ADMIN, tags=["Settings"],
         summary="Read the routing rules in effect")
def get_routing_settings(db: Session = Depends(get_db)):
    """The editable routing rules currently in effect."""
    return get_routing_config(db)


@app.patch("/settings/routing", dependencies=ADMIN, tags=["Settings"],
           summary="Update routing thresholds and keywords")
def update_routing_settings(payload: RoutingSettingsPatch,
                            db: Session = Depends(get_db)):
    """Update routing thresholds and/or keyword lists.

    The merged config is validated as a whole (medium below long, no
    keyword on both lists), persisted, and cached, so the next request
    in this process already routes by the new rules.
    """
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(
            422, "Nothing to update: send at least one routing setting.")
    config = {**get_routing_config(db), **updates}
    validate_routing_config(config)
    return save_routing_config(db, config)


@app.get("/evals/history", dependencies=ADMIN, tags=["Evaluations"],
         summary="Past evaluation runs, oldest first")
def eval_history(limit: int = Query(20, ge=2, le=100),
                 db: Session = Depends(get_db)):
    """Past evaluation runs, oldest first, for trend views.

    Returns the most recent `limit` runs in chronological order so the
    dashboard can chart routed versus premium-only quality and
    estimated cost over time.
    """
    runs = (db.query(EvalRun)
            .order_by(EvalRun.created_at.desc(), EvalRun.id.desc())
            .limit(limit).all())
    runs.reverse()
    return {"runs": [{
        "id": run.id,
        "mode": run.mode,
        "status": run.status,
        "quality_score": (round(run.quality_score, 4)
                          if run.quality_score is not None else None),
        "prompt_count": run.prompt_count,
        "passed_count": run.passed_count,
        "estimated_cost_usd": round(run.total_cost_usd, 8),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "completed_at": (run.completed_at.isoformat()
                         if run.completed_at else None),
    } for run in runs], "mock_mode": settings.mock_mode}



@app.get("/admin/config/export", dependencies=ADMIN, tags=["Admin"],
         summary="Export routing, catalogue, and project definitions")
def export_config(db: Session = Depends(get_db)):
    """Export the gateway configuration as JSON.

    Routing settings, the model catalogue with estimated pricing and
    enabled state, and project definitions (name, budget, period,
    rate limit). No API keys, no provider keys, no admin token, and
    no webhook URLs: those can carry secret tokens, so they stay out
    of a file meant to be copied between machines.
    """
    models = (db.query(Model).join(Provider)
              .order_by(Model.tier, Provider.name, Model.name).all())
    projects = db.query(Project).order_by(Project.id).all()
    return {
        "format": "routewise-config",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "routing": get_routing_config(db),
        "models": [{
            "name": info["name"],
            "provider": info["provider"],
            "tier": info["tier"],
            "is_premium_baseline": info["is_premium_baseline"],
            "enabled": info["enabled"],
            "input_usd_per_1m": info["input_usd_per_1m"],
            "output_usd_per_1m": info["output_usd_per_1m"],
            "prices_are_estimates": True,
        } for info in (model_out(db, model) for model in models)],
        "projects": [{
            "name": project.name,
            "budget_usd": project.budget_usd,
            "budget_period": project.budget_period or "none",
            "rate_limit_per_minute": project.rate_limit_per_minute,
            "has_webhook": bool(project.webhook_url),
        } for project in projects],
    }


@app.post("/admin/config/import", dependencies=ADMIN, tags=["Admin"],
          summary="Apply an exported configuration")
def import_config(payload: ConfigImport, db: Session = Depends(get_db)):
    """Apply routing settings and model pricing/enabled state.

    Models are matched by name; an unknown or repeated name rejects
    the whole import before anything changes. Price changes add a
    new pricing row, like PATCH /models/{id}, so past estimates keep
    their prices. The exported project list is reference only:
    projects and API keys are never imported, and any key-shaped
    fields in the file are ignored. The reply summarises exactly
    what changed, so importing the same file twice changes nothing
    the second time.
    """
    if payload.routing is None and not payload.models:
        raise HTTPException(
            422, "Nothing to import: send routing and/or models.")

    # Validate everything before applying anything.
    routing_updates = (payload.routing.model_dump(exclude_unset=True)
                       if payload.routing is not None else {})
    new_routing = None
    if routing_updates:
        new_routing = {**get_routing_config(db), **routing_updates}
        validate_routing_config(new_routing)

    catalogue = {model.name: model for model in db.query(Model).all()}
    model_updates = []
    if payload.models:
        names = [item.name for item in payload.models]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise HTTPException(
                422, "Each model may appear once in an import. "
                     "Repeated: " + ", ".join(repeated))
        unknown = sorted(set(names) - set(catalogue))
        if unknown:
            raise HTTPException(
                422, "Unknown model(s) in import: " + ", ".join(unknown) +
                     ". Known models: " + ", ".join(sorted(catalogue)))
        model_updates = payload.models

    summary = {"routing_updated": False, "routing_changes": [],
               "models_updated": [], "models_unchanged": 0,
               "projects_ignored": len(payload.projects or [])}

    if new_routing is not None:
        current = get_routing_config(db)
        changes = sorted(field for field in routing_updates
                         if current[field] != new_routing[field])
        if changes:
            save_routing_config(db, new_routing)
            summary["routing_updated"] = True
            summary["routing_changes"] = changes

    for item in model_updates:
        model = catalogue[item.name]
        changes = []
        pricing = latest_pricing(db, model.id)
        current_input = pricing.input_usd_per_1m if pricing else None
        current_output = pricing.output_usd_per_1m if pricing else None
        new_input = (item.input_usd_per_1m
                     if item.input_usd_per_1m is not None else current_input)
        new_output = (item.output_usd_per_1m
                      if item.output_usd_per_1m is not None
                      else current_output)
        if (new_input, new_output) != (current_input, current_output):
            db.add(ModelPricing(model_id=model.id,
                                input_usd_per_1m=new_input or 0.0,
                                output_usd_per_1m=new_output or 0.0))
            changes.append("pricing")
        if item.enabled is not None and item.enabled != model.enabled:
            model.enabled = item.enabled
            changes.append("enabled")
        if changes:
            summary["models_updated"].append(
                {"name": model.name, "changes": changes})
        else:
            summary["models_unchanged"] += 1
    db.commit()
    return summary
