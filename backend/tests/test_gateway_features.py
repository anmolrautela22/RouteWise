"""Rate limiting, tier override, and budget webhook behaviour."""
import hashlib

from conftest import auth

import app.main as main_module
from app.config import settings
from app.db import SessionLocal
from app.models import Project, RequestLog
from app.ratelimit import SlidingWindowLimiter
from app.webhooks import crossed_thresholds


def test_rate_limit_returns_429_with_retry_after(client, project, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 3)
    payload = {"prompt": "Say hello in one line."}
    for _ in range(3):
        assert client.post("/v1/chat", json=payload,
                           headers=auth(project)).status_code == 200
    blocked = client.post("/v1/chat", json=payload, headers=auth(project))
    assert blocked.status_code == 429
    assert "Rate limit exceeded" in blocked.json()["detail"]
    assert int(blocked.headers["Retry-After"]) >= 1


def test_rate_limit_is_per_api_key(client, project, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1)
    other = client.post("/projects", json={"name": "other", "budget_usd": 1.0}).json()
    payload = {"prompt": "Say hello in one line."}
    assert client.post("/v1/chat", json=payload, headers=auth(project)).status_code == 200
    assert client.post("/v1/chat", json=payload, headers=auth(project)).status_code == 429
    # A different project's key has its own window.
    assert client.post("/v1/chat", json=payload, headers=auth(other)).status_code == 200


def test_rate_limit_zero_disables(client, project, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 0)
    for _ in range(5):
        response = client.post("/v1/chat", json={"prompt": "Say hello."},
                               headers=auth(project))
        assert response.status_code == 200


def test_sliding_window_recovers_after_window():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert limiter.check(1, 2, now=1000.0)[0]
    assert limiter.check(1, 2, now=1001.0)[0]
    allowed, retry_after = limiter.check(1, 2, now=1002.0)
    assert not allowed
    assert 0 < retry_after <= 60
    assert limiter.check(1, 2, now=1061.0)[0]


def test_tier_override_forces_strong_for_simple_prompt(client, project):
    body = client.post("/v1/chat",
                       json={"prompt": "Say hello in one line.", "tier": "strong", "max_tokens": 16},
                       headers=auth(project)).json()
    assert body["tier"] == "strong"
    assert "tier override" in body["routing_reason"]


def test_tier_override_forces_cheap_for_hard_prompt(client, project):
    prompt = ("Prove step by step why this algorithm is optimal and analyse "
              "the trade-offs of the recursive approach in detail.")
    body = client.post("/v1/chat", json={"prompt": prompt, "tier": "cheap"},
                       headers=auth(project)).json()
    assert body["tier"] == "cheap"
    assert "tier override" in body["routing_reason"]


def test_tier_override_validation(client, project):
    response = client.post("/v1/chat",
                           json={"prompt": "hi", "tier": "premium"},
                           headers=auth(project))
    assert response.status_code == 422


def test_tier_override_bypasses_other_tiers_cache(client, project):
    payload = {"prompt": "What is the capital of France?"}
    cheap = client.post("/v1/chat", json=payload, headers=auth(project)).json()
    strong = client.post("/v1/chat", json={**payload, "tier": "strong", "max_tokens": 16},
                         headers=auth(project)).json()
    assert cheap["tier"] == "cheap"
    assert strong["tier"] == "strong"
    assert strong["cache_hit"] is False


def test_crossed_thresholds():
    assert crossed_thresholds(50, 79) == []
    assert crossed_thresholds(79, 80) == [80]
    assert crossed_thresholds(79, 100) == [80, 100]
    assert crossed_thresholds(85, 99) == []
    assert crossed_thresholds(99, 100) == [100]
    assert crossed_thresholds(100, 100) == []


def _seed_spend(project_id, cost):
    db = SessionLocal()
    try:
        db.add(RequestLog(
            project_id=project_id, model_id=None,
            prompt_hash=hashlib.sha256(b"seed").hexdigest(),
            prompt_preview="seeded spend", routing_reason="seed",
            status="success", cache_hit=False, input_tokens=1,
            output_tokens=1, estimated_cost_usd=cost,
            premium_cost_usd=cost, latency_ms=1.0))
        db.commit()
    finally:
        db.close()


def test_budget_webhook_fires_once_at_80_percent(client, monkeypatch):
    sent = []
    monkeypatch.setattr(main_module, "send_budget_alert",
                        lambda url, payload: sent.append((url, payload)) or True)
    project = client.post("/projects", json={
        "name": "alerts", "budget_usd": 0.001,
        "webhook_url": "https://example.test/hook"}).json()
    assert project["webhook_url"] == "https://example.test/hook"
    _seed_spend(project["id"], 0.00079)  # 79% of budget already spent
    response = client.post(
        "/v1/chat",
        json={"prompt": "Prove step by step the integral trade-offs here.",
              "tier": "strong", "max_tokens": 16},
        headers=auth(project))
    assert response.status_code == 200
    assert len(sent) == 1
    url, payload = sent[0]
    assert url == "https://example.test/hook"
    assert payload["event"] == "budget_threshold_crossed"
    assert payload["threshold_pct"] == 80
    assert payload["budget_used_pct"] >= 80
    # A later request does not re-alert for the same threshold.
    client.post("/v1/chat", json={"prompt": "Say hello again."},
                headers=auth(project))
    assert len(sent) == 1


def test_budget_webhook_failure_never_breaks_chat(client, monkeypatch):
    def boom(url, payload):
        raise RuntimeError("webhook down")

    monkeypatch.setattr(main_module, "send_budget_alert", boom)
    project = client.post("/projects", json={
        "name": "alerts-fail", "budget_usd": 0.001,
        "webhook_url": "https://example.test/down"}).json()
    _seed_spend(project["id"], 0.00079)
    response = client.post(
        "/v1/chat",
        json={"prompt": "Prove step by step the integral trade-offs here.",
              "tier": "strong", "max_tokens": 16},
        headers=auth(project))
    assert response.status_code == 200
    assert response.json()["answer"]


def test_no_webhook_configured_no_alert_attempt(client, project, monkeypatch):
    sent = []
    monkeypatch.setattr(main_module, "send_budget_alert",
                        lambda url, payload: sent.append(url) or True)
    _seed_spend(project["id"], 0.9)  # 90% of the $1 demo budget
    response = client.post("/v1/chat", json={"prompt": "Say hello."},
                           headers=auth(project))
    assert response.status_code == 200
    assert sent == []


def test_webhook_url_validation(client):
    response = client.post("/projects", json={
        "name": "bad-hook", "budget_usd": 1.0, "webhook_url": "ftp://x.test"})
    assert response.status_code == 422


def test_budget_alert_flags_persist(client, monkeypatch):
    monkeypatch.setattr(main_module, "send_budget_alert",
                        lambda url, payload: True)
    project = client.post("/projects", json={
        "name": "flags", "budget_usd": 0.001,
        "webhook_url": "https://example.test/hook"}).json()
    _seed_spend(project["id"], 0.00079)
    client.post("/v1/chat",
                json={"prompt": "Prove step by step the integral trade-offs.",
                      "tier": "strong", "max_tokens": 16},
                headers=auth(project))
    db = SessionLocal()
    try:
        stored = db.query(Project).filter_by(id=project["id"]).first()
        assert stored.budget_alert_80_sent is True
        assert stored.budget_alert_100_sent is False
    finally:
        db.close()
