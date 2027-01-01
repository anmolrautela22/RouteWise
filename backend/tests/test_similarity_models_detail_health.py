"""Near-duplicate cache, model catalogue, request detail, readiness."""
from app.config import settings
from app.similarity import SimilarityCache
from tests.conftest import auth

ORIGINAL = "Please summarise the quarterly sales report in one short line"
PARAPHRASE = "Summarise the quarterly sales report in one short line please"


def chat(client, project, prompt, **extra):
    return client.post("/v1/chat", headers=auth(project),
                       json={"prompt": prompt, **extra})


def test_paraphrase_served_from_similarity_cache(client, project):
    first = chat(client, project, ORIGINAL)
    assert first.status_code == 200
    assert first.json()["cache_hit"] is False

    second = chat(client, project, PARAPHRASE)
    body = second.json()
    assert second.status_code == 200
    assert body["cache_hit"] is True
    assert body["cache_type"] == "similarity"
    assert body["similarity"] >= settings.similarity_cache_threshold
    assert body["answer"] == first.json()["answer"]
    assert body["estimated_cost_usd"] == 0.0
    assert "near-duplicate cache hit" in body["routing_reason"]

    logged = client.get("/requests", params={"status": "cache_hit"}).json()
    assert logged["total"] == 1
    assert logged["items"][0]["cache_type"] == "similarity"
    assert logged["items"][0]["similarity"] == body["similarity"]


def test_exact_cache_still_checked_first(client, project):
    chat(client, project, ORIGINAL)
    again = chat(client, project, ORIGINAL).json()
    assert again["cache_type"] == "exact"
    assert again["similarity"] == 1.0


def test_unrelated_prompt_misses_similarity_cache(client, project):
    chat(client, project, ORIGINAL)
    other = chat(client, project,
                 "What is the capital city of France and why is it famous?")
    assert other.json()["cache_hit"] is False
    assert other.json()["cache_type"] is None


def test_similarity_cache_isolated_per_project(client, project):
    chat(client, project, ORIGINAL)
    other_project = client.post(
        "/projects", json={"name": "other", "budget_usd": 1.0}).json()
    reply = chat(client, other_project, PARAPHRASE)
    assert reply.json()["cache_hit"] is False


def test_similarity_cache_isolated_per_tier(client, project):
    chat(client, project, ORIGINAL, tier="cheap")
    reply = chat(client, project, PARAPHRASE, tier="strong")
    assert reply.json()["cache_hit"] is False
    assert reply.json()["tier"] == "strong"


def test_similarity_cache_can_be_turned_off(client, project, monkeypatch):
    chat(client, project, ORIGINAL)
    monkeypatch.setattr(settings, "similarity_cache_enabled", False)
    reply = chat(client, project, PARAPHRASE)
    assert reply.json()["cache_hit"] is False


def test_similarity_threshold_above_one_never_hits(client, project,
                                                   monkeypatch):
    chat(client, project, ORIGINAL)
    monkeypatch.setattr(settings, "similarity_cache_threshold", 1.01)
    reply = chat(client, project, PARAPHRASE)
    assert reply.json()["cache_hit"] is False


def test_similarity_cache_evicts_oldest_beyond_cap():
    cache = SimilarityCache(max_entries=3)
    for index in range(5):
        cache.store(1, "cheap", f"unique prompt number {index} about topic",
                    {"answer": str(index)})
    assert len(cache) == 3
    # The two oldest prompts are gone; the newest still matches itself
    # paraphrased by word order.
    assert cache.find(1, "cheap", "topic about number 0 unique prompt", 0.9) is None
    assert cache.find(1, "cheap", "topic about number 4 unique prompt", 0.9) is not None


def test_models_listing_shows_catalogue(client, project):
    body = client.get("/models").json()
    names = {model["name"]: model for model in body["models"]}
    assert set(names) == {
        "llama-3.1-8b-instant", "gemini-2.0-flash-lite",
        "llama-3.3-70b-versatile", "gemini-2.5-flash"}
    cheap = names["llama-3.1-8b-instant"]
    assert cheap["provider"] == "groq"
    assert cheap["tier"] == "cheap"
    assert cheap["enabled"] is True
    assert cheap["input_usd_per_1m"] == 0.05
    assert cheap["prices_are_estimates"] is True
    assert names["gemini-2.5-flash"]["is_premium_baseline"] is True


def test_patch_model_pricing_keeps_history_and_applies(client, project):
    models = client.get("/models").json()["models"]
    cheap = next(m for m in models if m["name"] == "llama-3.1-8b-instant")
    updated = client.patch(f"/models/{cheap['id']}",
                           json={"output_usd_per_1m": 0.5})
    assert updated.status_code == 200
    assert updated.json()["output_usd_per_1m"] == 0.5
    # The price that was not sent carries over from the previous row.
    assert updated.json()["input_usd_per_1m"] == cheap["input_usd_per_1m"]


def test_patch_model_validation(client, project):
    models = client.get("/models").json()["models"]
    model_id = models[0]["id"]
    assert client.patch(f"/models/{model_id}", json={}).status_code == 422
    assert client.patch(
        f"/models/{model_id}",
        json={"input_usd_per_1m": -1}).status_code == 422
    assert client.patch("/models/99999",
                        json={"enabled": False}).status_code == 404


def test_disabled_model_skipped_by_routing_with_reason(client, project):
    models = client.get("/models").json()["models"]
    cheap = next(m for m in models if m["name"] == "llama-3.1-8b-instant")
    client.patch(f"/models/{cheap['id']}", json={"enabled": False})
    reply = chat(client, project, "Say hello in one line.", tier="cheap")
    body = reply.json()
    assert reply.status_code == 200
    assert body["model"] == "gemini-2.0-flash-lite"
    assert "skipped disabled model(s): llama-3.1-8b-instant" in \
        body["routing_reason"]


def test_all_models_disabled_in_tier_is_clear_error(client, project):
    for model in client.get("/models").json()["models"]:
        if model["tier"] == "cheap":
            client.patch(f"/models/{model['id']}", json={"enabled": False})
    reply = chat(client, project, "Say hello in one line.", tier="cheap")
    assert reply.status_code == 503
    assert "No enabled models" in reply.json()["detail"]


def test_pinned_disabled_model_rejected(client, project):
    models = client.get("/models").json()["models"]
    cheap = next(m for m in models if m["name"] == "llama-3.1-8b-instant")
    client.patch(f"/models/{cheap['id']}", json={"enabled": False})
    reply = client.post(
        "/v1/chat/completions", headers=auth(project),
        json={"model": "llama-3.1-8b-instant",
              "messages": [{"role": "user", "content": "Say hello."}]})
    assert reply.status_code == 503
    assert "disabled" in reply.json()["detail"]


def test_models_and_detail_respect_admin_token(client, project, monkeypatch):
    monkeypatch.setattr(settings, "admin_token", "test-admin-token")
    assert client.get("/models").status_code == 401
    assert client.patch("/models/1", json={"enabled": False}).status_code == 401
    assert client.get("/requests/1").status_code == 401
    headers = {"X-Admin-Token": "test-admin-token"}
    assert client.get("/models", headers=headers).status_code == 200


def test_request_detail_shows_full_exchange(client, project):
    prompt = "[[fail-primary]] Summarise the sales report in one line"
    reply = chat(client, project, prompt, tier="cheap")
    assert reply.status_code == 200
    request_id = client.get("/requests").json()["items"][0]["id"]

    detail = client.get(f"/requests/{request_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["prompt"] == prompt
    assert body["answer"] == reply.json()["answer"]
    assert body["model"] == reply.json()["model"]
    assert body["provider"] == reply.json()["provider"]
    assert body["tier"] == "cheap"
    assert body["routing_reason"] == reply.json()["routing_reason"]
    assert body["input_tokens"] == reply.json()["input_tokens"]
    assert body["estimated_cost_usd"] == reply.json()["estimated_cost_usd"]
    assert body["cache_hit"] is False
    assert body["cache_type"] is None
    # First cheap model failed, second answered: both steps are visible.
    assert len(body["fallback_chain"]) == 2
    assert body["fallback_chain"][-1].endswith(": ok")


def test_request_detail_for_cache_hit_and_missing(client, project):
    chat(client, project, ORIGINAL)
    chat(client, project, PARAPHRASE)
    request_id = client.get("/requests").json()["items"][0]["id"]
    body = client.get(f"/requests/{request_id}").json()
    assert body["cache_type"] == "similarity"
    assert body["similarity"] >= 0.92
    assert body["prompt"] == PARAPHRASE
    assert client.get("/requests/99999").status_code == 404


def test_health_ready_reports_state_without_secrets(client, project):
    chat(client, project, ORIGINAL)
    body = client.get("/health/ready").json()
    assert body["status"] == "ready"
    assert body["database"]["reachable"] is True
    assert body["cache"]["mode"] == "memory"
    assert body["cache"]["similarity_enabled"] is True
    assert body["cache"]["similarity_threshold"] == 0.92
    assert body["cache"]["similarity_entries"] >= 1
    assert body["provider_circuits"]["groq"]["state"] == "closed"
    assert "gemini" in body["provider_circuits"]
    text = str(body).lower()
    assert "api_key" not in text and "token" not in text


def test_health_stays_light(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"] == "1.0.0"
