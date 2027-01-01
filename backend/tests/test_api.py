from conftest import auth


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["mock_mode"] is True


def test_project_creation_returns_key_once_and_lists(client, project):
    assert project["api_key"].startswith("rw_")
    assert project["spent_usd"] == 0
    listed = client.get("/projects").json()
    assert len(listed) == 1
    assert "api_key" not in listed[0]


def test_project_validation(client):
    assert client.post("/projects", json={"name": "", "budget_usd": 1}).status_code == 422
    assert client.post("/projects", json={"name": "x", "budget_usd": 0}).status_code == 422


def test_chat_requires_valid_key(client, project):
    assert client.post("/v1/chat", json={"prompt": "hi"}).status_code == 401
    bad = client.post("/v1/chat", json={"prompt": "hi"},
                      headers={"Authorization": "Bearer rw_wrong"})
    assert bad.status_code == 401


def test_simple_prompt_routes_cheap(client, project):
    response = client.post("/v1/chat", json={"prompt": "Say hello in one line."},
                           headers=auth(project))
    assert response.status_code == 200
    body = response.json()
    assert body["tier"] == "cheap"
    assert body["mock"] is True
    assert body["cache_hit"] is False
    assert "cheap model" in body["routing_reason"]


def test_hard_prompt_routes_strong(client, project):
    prompt = ("Prove step by step why this algorithm is optimal and analyse "
              "the trade-offs of the recursive approach in detail.")
    body = client.post("/v1/chat", json={"prompt": prompt}, headers=auth(project)).json()
    assert body["tier"] == "strong"
    assert "strong model" in body["routing_reason"]


def test_fallback_after_primary_failure(client, project):
    body = client.post("/v1/chat",
                       json={"prompt": "[[fail-primary]] Say hello."},
                       headers=auth(project)).json()
    assert body["model"] == "gemini-2.0-flash-lite"
    assert "fallback" in body["routing_reason"]


def test_exact_prompt_cache_hit_is_free(client, project):
    payload = {"prompt": "What is the capital of France?"}
    first = client.post("/v1/chat", json=payload, headers=auth(project)).json()
    second = client.post("/v1/chat", json=payload, headers=auth(project)).json()
    assert first["cache_hit"] is False
    assert second["cache_hit"] is True
    assert second["estimated_cost_usd"] == 0
    assert second["answer"] == first["answer"]


def test_budget_rejection(client):
    tiny = client.post("/projects", json={"name": "tiny", "budget_usd": 0.0000001}).json()
    response = client.post("/v1/chat", json={"prompt": "Hello there, summarise this."},
                           headers=auth(tiny))
    assert response.status_code == 402
    assert "budget exceeded" in response.json()["detail"]


def test_prompt_validation(client, project):
    assert client.post("/v1/chat", json={"prompt": ""},
                       headers=auth(project)).status_code == 422
    assert client.post("/v1/chat", json={"prompt": "hi", "max_tokens": 5000},
                       headers=auth(project)).status_code == 422


def test_dashboard_aggregates(client, project):
    client.post("/v1/chat", json={"prompt": "Say hello."}, headers=auth(project))
    client.post("/v1/chat", json={"prompt": "Say hello."}, headers=auth(project))
    client.post("/v1/chat", json={"prompt": "Prove step by step that sorting "
                                         "networks work and derive the complexity."},
                headers=auth(project))
    summary = client.get("/dashboard/summary").json()
    assert summary["total_requests"] == 3
    assert summary["cache_hits"] == 1
    assert summary["successful_requests"] == 2
    assert summary["estimated_cost_saved_usd"] >= 0
    assert summary["latency_p95_ms"] >= summary["latency_p50_ms"] >= 0
    assert len(summary["model_mix"]) >= 2
    assert summary["spend_by_project"][0]["name"] == "demo"


def test_requests_pagination_and_filter(client, project):
    for i in range(5):
        client.post("/v1/chat", json={"prompt": f"Unique question number {i}?"},
                    headers=auth(project))
    page1 = client.get("/requests", params={"page": 1, "page_size": 2}).json()
    assert page1["total"] == 5
    assert len(page1["items"]) == 2
    assert page1["pages"] == 3
    filtered = client.get("/requests", params={"q": "number 3"}).json()
    assert filtered["total"] == 1
    by_status = client.get("/requests", params={"status": "success"}).json()
    assert by_status["total"] == 5
    by_model = client.get("/requests", params={"model": "llama-3.1-8b-instant"}).json()
    assert by_model["total"] == 5
