import json
import time
from datetime import datetime, timedelta, timezone

from app.circuit import ProviderCircuitBreaker
from app.config import settings
from app.db import SessionLocal
from app.models import Model, RequestLog
from conftest import auth


def parse_sse(text):
    frames = []
    for block in text.strip().split("\n\n"):
        assert block.startswith("data: "), block
        frames.append(block[len("data: "):])
    return frames


def stream_chat(client, project, prompt):
    return client.post(
        "/v1/chat/completions", headers=auth(project),
        json={"model": "auto", "stream": True,
              "messages": [{"role": "user", "content": prompt}]})


# --- Streaming -----------------------------------------------------------

def test_streaming_sse_framing_and_single_log(client, project):
    response = stream_chat(client, project, "Say hello in one line please.")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = parse_sse(response.text)
    assert frames[-1] == "[DONE]"
    chunks = [json.loads(frame) for frame in frames[:-1]]
    assert all(c["object"] == "chat.completion.chunk" for c in chunks)
    assert len({c["id"] for c in chunks}) == 1
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    answer = "".join(c["choices"][0]["delta"].get("content", "")
                     for c in chunks)
    assert answer.startswith("[mock:")
    # Chunks join back with their spaces intact.
    assert "] Deterministic mock answer" in answer
    final = chunks[-1]
    assert final["choices"][0]["finish_reason"] == "stop"
    assert final["usage"]["total_tokens"] > 0
    assert final["routewise"]["cache_hit"] is False
    # Auth, budget, cache, and logging ran exactly once for the stream.
    assert client.get("/requests").json()["total"] == 1


def test_streaming_repeat_prompt_is_cache_hit(client, project):
    stream_chat(client, project, "Repeat this exact prompt.")
    response = stream_chat(client, project, "Repeat this exact prompt.")
    chunks = [json.loads(f) for f in parse_sse(response.text)[:-1]]
    assert chunks[-1]["routewise"]["cache_hit"] is True
    assert chunks[-1]["routewise"]["estimated_cost_usd"] == 0.0
    assert client.get("/requests").json()["total"] == 2


def test_streaming_requires_api_key(client, project):
    response = client.post(
        "/v1/chat/completions",
        json={"model": "auto", "stream": True,
              "messages": [{"role": "user", "content": "Hello."}]})
    assert response.status_code == 401


def test_streaming_rate_limit_still_applies(client, project, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1)
    assert stream_chat(client, project, "First streamed prompt.").status_code == 200
    assert stream_chat(client, project, "Second streamed prompt.").status_code == 429


# --- Admin token ---------------------------------------------------------

def test_admin_endpoints_open_when_token_unset(client, project):
    assert client.get("/dashboard/summary").status_code == 200
    assert client.get("/dashboard/daily").status_code == 200
    assert client.get("/projects").status_code == 200
    assert client.get("/requests").status_code == 200
    assert client.get("/evals").status_code == 200


def test_admin_token_guards_management_not_chat(client, project, monkeypatch):
    monkeypatch.setattr(settings, "admin_token", "test-admin-token")
    for path in ("/dashboard/summary", "/dashboard/daily", "/projects",
                 "/requests", "/requests/export.csv", "/evals",
                 f"/projects/{project['id']}/keys"):
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers={"X-Admin-Token": "wrong"}).status_code == 401
        assert client.get(
            path, headers={"X-Admin-Token": "test-admin-token"}).status_code == 200
    assert client.post("/projects", json={"name": "x"}).status_code == 401
    assert client.post("/evals/run").status_code == 401
    # Bearer form works too.
    assert client.get("/dashboard/summary", headers={
        "Authorization": "Bearer test-admin-token"}).status_code == 200
    # Chat keeps API-key auth and needs no admin token.
    chat = client.post("/v1/chat", headers=auth(project),
                       json={"prompt": "Say hello in one line."})
    assert chat.status_code == 200
    # The admin token is not an API key.
    chat = client.post("/v1/chat",
                       headers={"Authorization": "Bearer test-admin-token"},
                       json={"prompt": "Say hello in one line."})
    assert chat.status_code == 401


# --- Daily analytics -----------------------------------------------------

def seed_log(db, project_id, model_id, status, cost, when, cache_hit=False):
    db.add(RequestLog(
        project_id=project_id, model_id=model_id, prompt_hash="x" * 64,
        prompt_preview="seeded", routing_reason="seeded", status=status,
        cache_hit=cache_hit, input_tokens=10, output_tokens=10,
        estimated_cost_usd=cost, premium_cost_usd=cost, latency_ms=5.0,
        created_at=when))


def test_daily_analytics_aggregates_and_fills_gaps(client, project):
    db = SessionLocal()
    cheap = db.query(Model).filter_by(tier="cheap").first()
    strong = db.query(Model).filter_by(tier="strong").first()
    now = datetime.now(timezone.utc)
    seed_log(db, project["id"], cheap.id, "success", 0.001, now)
    seed_log(db, project["id"], cheap.id, "cache_hit", 0.0, now,
             cache_hit=True)
    seed_log(db, project["id"], strong.id, "success", 0.004, now)
    seed_log(db, project["id"], None, "error", 0.0, now)
    seed_log(db, project["id"], strong.id, "success", 0.002,
             now - timedelta(days=1))
    seed_log(db, project["id"], cheap.id, "success", 0.009,
             now - timedelta(days=10))
    db.commit()
    db.close()

    days = client.get("/dashboard/daily?days=7").json()["days"]
    assert len(days) == 7
    assert days[-1]["date"] == now.date().isoformat()
    today, yesterday = days[-1], days[-2]
    assert today["requests"] == 4
    assert today["estimated_cost_usd"] == 0.005
    assert today["cache_hits"] == 1
    assert today["errors"] == 1
    assert today["cheap_requests"] == 2
    assert today["strong_requests"] == 1
    assert yesterday["requests"] == 1
    assert yesterday["strong_requests"] == 1
    # The 10-day-old row is outside the window; empty days are zero-filled.
    assert sum(day["requests"] for day in days) == 5
    assert days[0]["requests"] == 0


def test_daily_analytics_window_validation(client, project):
    assert len(client.get("/dashboard/daily").json()["days"]) == 14
    assert client.get("/dashboard/daily?days=0").status_code == 422
    assert client.get("/dashboard/daily?days=91").status_code == 422


# --- Circuit breaker -----------------------------------------------------

def test_circuit_breaker_opens_half_opens_and_closes():
    now = [1000.0]
    breaker = ProviderCircuitBreaker(clock=lambda: now[0])
    assert breaker.allow("groq", 2, 60)[0]
    breaker.record_failure("groq", 2, 60)
    assert breaker.allow("groq", 2, 60)[0]
    breaker.record_failure("groq", 2, 60)
    allowed, reason = breaker.allow("groq", 2, 60)
    assert not allowed and "circuit open" in reason
    # Other providers are unaffected.
    assert breaker.allow("gemini", 2, 60)[0]
    # After the cooldown one trial goes through; a second is held back.
    now[0] += 61
    assert breaker.allow("groq", 2, 60)[0]
    allowed, reason = breaker.allow("groq", 2, 60)
    assert not allowed and "half-open" in reason
    # Trial failure re-opens for another cooldown.
    breaker.record_failure("groq", 2, 60)
    assert not breaker.allow("groq", 2, 60)[0]
    # Trial success closes and resets the failure count.
    now[0] += 61
    assert breaker.allow("groq", 2, 60)[0]
    breaker.record_success("groq")
    breaker.record_failure("groq", 2, 60)
    assert breaker.allow("groq", 2, 60)[0]


def test_circuit_breaker_threshold_zero_disables():
    breaker = ProviderCircuitBreaker(clock=lambda: 0.0)
    for _ in range(5):
        breaker.record_failure("groq", 0, 60)
    assert breaker.allow("groq", 0, 60)[0]


def test_circuit_breaker_skips_failing_provider_and_logs_reason(
        client, project, monkeypatch):
    monkeypatch.setattr(settings, "circuit_failure_threshold", 1)
    monkeypatch.setattr(settings, "circuit_cooldown_seconds", 60)
    first = client.post("/v1/chat", headers=auth(project),
                        json={"prompt": "[[fail-primary]] Hello one."})
    assert first.status_code == 200
    assert first.json()["provider"] == "gemini"
    second = client.post("/v1/chat", headers=auth(project),
                         json={"prompt": "Hello two, a different prompt."})
    assert second.status_code == 200
    assert second.json()["provider"] == "gemini"
    assert "skipped" in second.json()["routing_reason"]
    assert "circuit open" in second.json()["routing_reason"]
    logged = client.get("/requests").json()["items"][0]
    assert "circuit open" in logged["routing_reason"]


def test_circuit_breaker_trial_after_cooldown(client, project, monkeypatch):
    monkeypatch.setattr(settings, "circuit_failure_threshold", 1)
    monkeypatch.setattr(settings, "circuit_cooldown_seconds", 0.05)
    client.post("/v1/chat", headers=auth(project),
                json={"prompt": "[[fail-primary]] Hello one."})
    time.sleep(0.07)
    response = client.post("/v1/chat", headers=auth(project),
                           json={"prompt": "Hello again after cooldown."})
    assert response.status_code == 200
    assert response.json()["provider"] == "groq"


def test_circuit_open_pinned_model_returns_502(client, project, monkeypatch):
    monkeypatch.setattr(settings, "circuit_failure_threshold", 1)
    monkeypatch.setattr(settings, "circuit_cooldown_seconds", 60)
    client.post("/v1/chat", headers=auth(project),
                json={"prompt": "[[fail-primary]] Hello one."})
    response = client.post(
        "/v1/chat/completions", headers=auth(project),
        json={"model": "llama-3.1-8b-instant",
              "messages": [{"role": "user", "content": "Pinned hello."}]})
    assert response.status_code == 502
    assert "circuit open" in response.json()["detail"]
