from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship

from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    budget_usd = Column(Float, nullable=False, default=1.0)
    # none = lifetime budget; monthly = budget resets each UTC month.
    budget_period = Column(String(20), nullable=False, default="none")
    # "YYYY-MM" the alert flags below belong to (monthly projects only),
    # so they can re-arm when the month rolls over.
    budget_alert_period = Column(String(7), nullable=True)
    webhook_url = Column(String(500), nullable=True)
    # Set once each budget alert has been delivered, so crossing a
    # threshold alerts once instead of on every later request.
    budget_alert_80_sent = Column(Boolean, default=False, nullable=False)
    budget_alert_100_sent = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    api_keys = relationship("ApiKey", back_populates="project")


class ApiKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    key_hash = Column(String(64), unique=True, nullable=False, index=True)
    key_prefix = Column(String(16), nullable=False)
    revoked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="api_keys")


class Provider(Base):
    __tablename__ = "providers"
    id = Column(Integer, primary_key=True)
    name = Column(String(60), unique=True, nullable=False)


class Model(Base):
    __tablename__ = "models"
    id = Column(Integer, primary_key=True)
    provider_id = Column(Integer, ForeignKey("providers.id"), nullable=False, index=True)
    name = Column(String(120), unique=True, nullable=False)
    tier = Column(String(20), nullable=False, index=True)  # cheap | strong
    is_premium_baseline = Column(Boolean, default=False, nullable=False)
    # Disabled models stay in the catalogue (history and pricing intact)
    # but routing skips them until they are enabled again.
    enabled = Column(Boolean, default=True, nullable=False)
    provider = relationship("Provider")


class ModelPricing(Base):
    __tablename__ = "model_pricing"
    id = Column(Integer, primary_key=True)
    model_id = Column(Integer, ForeignKey("models.id"), nullable=False, index=True)
    # Estimated list prices, USD per 1M tokens. Estimates only: free tiers
    # and provider pricing change, so these are labelled as estimates.
    input_usd_per_1m = Column(Float, nullable=False)
    output_usd_per_1m = Column(Float, nullable=False)
    effective_at = Column(DateTime(timezone=True), default=utcnow)


class RequestLog(Base):
    __tablename__ = "requests"
    __table_args__ = (
        # Composite indexes for the dashboard and request-explorer queries:
        # spend/budget per project over time, status filtering, model mix,
        # and newest-first pagination.
        Index("ix_requests_project_created", "project_id", "created_at"),
        Index("ix_requests_status_created", "status", "created_at"),
        Index("ix_requests_model_created", "model_id", "created_at"),
        Index("ix_requests_created_id", "created_at", "id"),
        Index("ix_requests_status_latency", "status", "latency_ms"),
    )
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    model_id = Column(Integer, ForeignKey("models.id"), nullable=True, index=True)
    prompt_hash = Column(String(64), nullable=False, index=True)
    prompt_preview = Column(String(200), nullable=False, default="")
    # Full prompt and answer, kept so the request detail view can show
    # exactly what was asked and answered. Older rows may leave these
    # empty; the preview still covers those. With LOG_PROMPTS=0 both are
    # stored as NULL and the preview carries only a short prompt hash.
    prompt_text = Column(Text, nullable=True)
    answer_text = Column(Text, nullable=True)
    # exact | similarity | "" when no cache served the request.
    cache_type = Column(String(20), nullable=False, default="")
    similarity = Column(Float, nullable=True)
    # JSON list of fallback steps, e.g. ["model-a: timeout", "model-b: ok"].
    fallback_chain = Column(Text, nullable=False, default="")
    routing_reason = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, index=True)  # success | error | cache_hit
    cache_hit = Column(Boolean, default=False, nullable=False)
    input_tokens = Column(Integer, default=0, nullable=False)
    output_tokens = Column(Integer, default=0, nullable=False)
    estimated_cost_usd = Column(Float, default=0.0, nullable=False)
    premium_cost_usd = Column(Float, default=0.0, nullable=False)
    latency_ms = Column(Float, default=0.0, nullable=False)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id = Column(Integer, primary_key=True)
    mode = Column(String(30), nullable=False)  # routed | premium_only
    status = Column(String(20), nullable=False, default="queued", index=True)
    # queued | running | completed | failed
    quality_score = Column(Float, nullable=True)  # fraction passed, 0..1
    prompt_count = Column(Integer, default=0, nullable=False)
    passed_count = Column(Integer, default=0, nullable=False)
    total_cost_usd = Column(Float, default=0.0, nullable=False)  # estimated
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class EvalResult(Base):
    __tablename__ = "eval_results"
    id = Column(Integer, primary_key=True)
    eval_run_id = Column(Integer, ForeignKey("eval_runs.id"), nullable=False, index=True)
    prompt_id = Column(String(40), nullable=False, default="")
    category = Column(String(40), nullable=False, default="", index=True)
    difficulty = Column(String(20), nullable=False, default="")
    prompt = Column(Text, nullable=False)
    expected = Column(Text, nullable=False, default="")
    answer = Column(Text, nullable=False, default="")
    passed = Column(Boolean, default=False, nullable=False)
    tier = Column(String(20), nullable=False, default="")
    estimated_cost_usd = Column(Float, default=0.0, nullable=False)
    model_id = Column(Integer, ForeignKey("models.id"), nullable=True)


class RoutingSettings(Base):
    """Singleton row (id=1) with the editable routing rules.

    Keyword lists are stored as JSON text. Defaults come from
    app.routing.DEFAULT_ROUTING_CONFIG and reproduce the original
    built-in complexity rules.
    """
    __tablename__ = "routing_settings"
    id = Column(Integer, primary_key=True)
    long_prompt_chars = Column(Integer, nullable=False, default=600)
    medium_prompt_chars = Column(Integer, nullable=False, default=240)
    multi_question_count = Column(Integer, nullable=False, default=3)
    strong_score_threshold = Column(Integer, nullable=False, default=2)
    strong_keywords = Column(Text, nullable=False, default="[]")
    cheap_keywords = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime(timezone=True), default=utcnow,
                        onupdate=utcnow)
