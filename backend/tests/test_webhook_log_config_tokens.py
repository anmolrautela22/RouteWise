"""Webhook delivery log, per-project rate limits, config
export/import, and token usage by model."""
import hashlib
import json

from conftest import auth

import app.main as main_module
from app.config import settings
from app.db import SessionLocal
from app.models import Project, RequestLog, WebhookDelivery
from app.webhooks import send_budget_alert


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


def _alert_project(client, name="alerts"):
    project = client.post("/projects", json={
        "name": name, "budget_usd": 0.001,
        "webhook_url": "https://example.test/hook?token=shh"}).json()
    _seed_spend(project["id"], 0.00079)  # 79% of budget already spent
    return project


def _cross_80(client, project):
    response = client.post(
        "/v1/chat",
        json={"prompt": "Prove step by step the integral trade-offs here.",
              "tier": "strong", "max_tokens": 16},
        headers=auth(project))
    assert response.status_code == 200
    return response


def test_webhook_success_is_logged_with_status_code(client, monkeypatch):
    monkeypatch.setattr(main_module, "send_budget_alert",
                        lambda url, payload: (True, 204, None))
    project = _alert_project(client)
    _cross_80(client, project)

    body = client.get("/webhooks/deliveries").json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["project_id"] == project["id"]
    assert item["project"] == "alerts"
    assert item["threshold_pct"] == 80
    assert item["budget_period"] == "none"
    assert item["period"] is None
    assert item["success"] is True
    assert item["status_code"] == 204
    assert item["error"] is None
    assert item["attempted_at"]
    # The webhook URL (and its token) never appears in the log.
    assert "shh" not in json.dumps(body)


def test_webhook_http_failure_is_logged_and_chat_survives(client, monkeypatch):
    monkeypatch.setattr(
        main_module, "send_budget_alert",
        lambda url, payload: (False, 500, "receiver answered HTTP 500"))
    project = _alert_project(client, name="alerts-500")
    _cross_80(client, project)

    item = client.get("/webhooks/deliveries").json()["items"][0]
    assert item["success"] is False
    assert item["status_code"] == 500
    assert "500" in item["error"]
    # A failed delivery does not mark the alert as sent.
    db = SessionLocal()
    try:
        stored = db.query(Project).filter_by(id=project["id"]).first()
        assert stored.budget_alert_80_sent is False
    finally:
        db.close()


def test_webhook_sender_exception_is_logged(client, monkeypatch):
    def boom(url, payload):
        raise RuntimeError("webhook down")

    monkeypatch.setattr(main_module, "send_budget_alert", boom)
    project = _alert_project(client, name="alerts-boom")
    _cross_80(client, project)

    item = client.get("/webhooks/deliveries").json()["items"][0]
    assert item["success"] is False
    assert item["status_code"] is None
    assert "webhook down" in item["error"]


def test_real_sender_reports_status_and_errors(monkeypatch):
    import app.webhooks as webhooks_module

    class FakeResponse:
        status_code = 503

    monkeypatch.setattr(webhooks_module.httpx, "post",
                        lambda url, json, timeout: FakeResponse())
    delivered, status_code, error = send_budget_alert(
        "https://example.test/hook", {})
    assert delivered is False
    assert status_code == 503
    assert "503" in error

    def refuse(url, json, timeout):
        raise ConnectionError("no route")

    monkeypatch.setattr(webhooks_module.httpx, "post", refuse)
    delivered, status_code, error = send_budget_alert(
        "https://example.test/hook", {})
    assert delivered is False
    assert status_code is None
    assert "no route" in error


def test_deliveries_filter_and_pagination(client):
    first = client.post("/projects", json={"name": "one"}).json()
    second = client.post("/projects", json={"name": "two"}).json()
    db = SessionLocal()
    try:
        for project, threshold in ((first, 80), (first, 100), (second, 80)):
            db.add(WebhookDelivery(
                project_id=project["id"], threshold_pct=threshold,
                budget_period="monthly", period="2027-01",
                success=True, status_code=200))
        db.commit()
    finally:
        db.close()

    body = client.get("/webhooks/deliveries",
                      params={"project_id": first["id"],
                              "page": 1, "page_size": 1}).json()
    assert body["total"] == 2
    assert body["pages"] == 2
    assert len(body["items"]) == 1
    assert body["items"][0]["period"] == "2027-01"
    page_two = client.get("/webhooks/deliveries",
                          params={"project_id": first["id"],
                                  "page": 2, "page_size": 1}).json()
    assert page_two["items"][0]["id"] != body["items"][0]["id"]


def test_deliveries_and_config_respect_admin_token(client, monkeypatch):
    monkeypatch.setattr(settings, "admin_token", "test-admin-token")
    assert client.get("/webhooks/deliveries").status_code == 401
    assert client.get("/admin/config/export").status_code == 401
    assert client.post("/admin/config/import",
                       json={"routing": {}}).status_code == 401
    headers = {"X-Admin-Token": "test-admin-token"}
    assert client.get("/webhooks/deliveries",
                      headers=headers).status_code == 200
    assert client.get("/admin/config/export",
                      headers=headers).status_code == 200


def test_project_rate_limit_override_beats_global(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 100)
    project = client.post("/projects", json={
        "name": "tight", "budget_usd": 1.0,
        "rate_limit_per_minute": 2}).json()
    assert project["rate_limit_per_minute"] == 2
    listed = client.get("/projects").json()
    assert listed[0]["rate_limit_per_minute"] == 2

    payload = {"prompt": "Say hello in one line."}
    assert client.post("/v1/chat", json=payload,
                       headers=auth(project)).status_code == 200
    assert client.post("/v1/chat", json=payload,
                       headers=auth(project)).status_code == 200
    blocked = client.post("/v1/chat", json=payload, headers=auth(project))
    assert blocked.status_code == 429
    assert "2 requests per minute" in blocked.json()["detail"]


def test_project_rate_limit_zero_means_unlimited(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1)
    project = client.post("/projects", json={
        "name": "unlimited", "budget_usd": 1.0,
        "rate_limit_per_minute": 0}).json()
    assert project["rate_limit_per_minute"] == 0
    for _ in range(4):
        response = client.post("/v1/chat",
                               json={"prompt": "Say hello."},
                               headers=auth(project))
        assert response.status_code == 200


def test_project_rate_limit_null_uses_global(client, project, monkeypatch):
    assert project["rate_limit_per_minute"] is None
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1)
    payload = {"prompt": "Say hello in one line."}
    assert client.post("/v1/chat", json=payload,
                       headers=auth(project)).status_code == 200
    assert client.post("/v1/chat", json=payload,
                       headers=auth(project)).status_code == 429


def test_project_rate_limit_validation(client):
    response = client.post("/projects", json={
        "name": "bad-limit", "rate_limit_per_minute": -1})
    assert response.status_code == 422


def test_config_export_has_no_secrets(client, project):
    client.post("/projects", json={
        "name": "hooked", "budget_usd": 5.0, "budget_period": "monthly",
        "rate_limit_per_minute": 30,
        "webhook_url": "https://example.test/hook?token=shh"})
    body = client.get("/admin/config/export").json()
    assert body["format"] == "routewise-config"
    assert body["routing"]["long_prompt_chars"] == 600
    assert body["models"]
    assert all("input_usd_per_1m" in m for m in body["models"])
    names = {p["name"]: p for p in body["projects"]}
    assert names["hooked"]["rate_limit_per_minute"] == 30
    assert names["hooked"]["has_webhook"] is True
    dumped = json.dumps(body)
    assert project["api_key"] not in dumped
    assert "api_key" not in dumped
    assert "shh" not in dumped
    assert "webhook_url" not in dumped


def test_config_import_round_trip(client, project):
    exported = client.get("/admin/config/export").json()
    target = exported["models"][0]
    target["input_usd_per_1m"] = 9.99
    target["enabled"] = False
    exported["routing"]["strong_score_threshold"] = 5

    summary = client.post("/admin/config/import", json=exported).json()
    assert summary["routing_updated"] is True
    assert summary["routing_changes"] == ["strong_score_threshold"]
    assert summary["models_updated"] == [
        {"name": target["name"], "changes": ["pricing", "enabled"]}]
    assert summary["models_unchanged"] == len(exported["models"]) - 1
    assert summary["projects_ignored"] == 1

    routing = client.get("/settings/routing").json()
    assert routing["strong_score_threshold"] == 5
    models = {m["name"]: m
              for m in client.get("/models").json()["models"]}
    assert models[target["name"]]["input_usd_per_1m"] == 9.99
    assert models[target["name"]]["enabled"] is False

    # Importing the same file again changes nothing.
    again = client.post("/admin/config/import", json=exported).json()
    assert again["routing_updated"] is False
    assert again["models_updated"] == []
    assert again["models_unchanged"] == len(exported["models"])

    # A fresh export now matches what was imported.
    reexported = client.get("/admin/config/export").json()
    assert reexported["routing"] == exported["routing"]
    by_name = {m["name"]: m for m in reexported["models"]}
    assert by_name[target["name"]]["input_usd_per_1m"] == 9.99
    assert by_name[target["name"]]["enabled"] is False


def test_config_import_never_imports_projects_or_keys(client, project):
    before = client.get("/projects").json()
    summary = client.post("/admin/config/import", json={
        "routing": {"strong_score_threshold": 3},
        "projects": [{"name": "smuggled", "budget_usd": 999.0,
                      "api_key": "rw_live_smuggled"}],
        "api_key": "rw_live_smuggled",
    }).json()
    assert summary["projects_ignored"] == 1
    after = client.get("/projects").json()
    assert [p["name"] for p in after] == [p["name"] for p in before]
    # The smuggled key does not authenticate.
    response = client.post(
        "/v1/chat", json={"prompt": "hi"},
        headers={"Authorization": "Bearer rw_live_smuggled"})
    assert response.status_code == 401


def test_config_import_validation_rejects_before_applying(client):
    routing_before = client.get("/settings/routing").json()
    unknown = client.post("/admin/config/import", json={
        "routing": {"strong_score_threshold": 7},
        "models": [{"name": "no-such-model", "enabled": False}]})
    assert unknown.status_code == 422
    assert "no-such-model" in unknown.json()["detail"]
    # The routing change in the same file was not applied either.
    assert client.get("/settings/routing").json() == routing_before

    repeated = client.post("/admin/config/import", json={
        "models": [{"name": "llama-3.1-8b-instant", "enabled": False},
                   {"name": "llama-3.1-8b-instant", "enabled": True}]})
    assert repeated.status_code == 422

    bad_routing = client.post("/admin/config/import", json={
        "routing": {"medium_prompt_chars": 900, "long_prompt_chars": 600}})
    assert bad_routing.status_code == 422

    bad_price = client.post("/admin/config/import", json={
        "models": [{"name": "llama-3.1-8b-instant",
                    "input_usd_per_1m": -1}]})
    assert bad_price.status_code == 422

    empty = client.post("/admin/config/import", json={})
    assert empty.status_code == 422


def test_tokens_by_model_counts_provider_answers_only(client, project):
    payload = {"prompt": "Say hello in one line."}
    first = client.post("/v1/chat", json=payload,
                        headers=auth(project)).json()
    assert first["cache_hit"] is False
    second = client.post("/v1/chat", json=payload,
                         headers=auth(project)).json()
    assert second["cache_hit"] is True
    strong = client.post(
        "/v1/chat",
        json={"prompt": "Prove step by step the integral trade-offs.",
              "tier": "strong", "max_tokens": 16},
        headers=auth(project)).json()

    summary = client.get("/dashboard/summary").json()
    by_model = {row["model"]: row for row in summary["tokens_by_model"]}
    cheap = by_model[first["model"]]
    # The cache hit consumed no new tokens, so it is not counted.
    assert cheap["requests"] == 1
    assert cheap["input_tokens"] == first["input_tokens"]
    assert cheap["output_tokens"] == first["output_tokens"]
    assert cheap["total_tokens"] == (
        first["input_tokens"] + first["output_tokens"])
    strong_row = by_model[strong["model"]]
    assert strong_row["tier"] == "strong"
    assert strong_row["input_tokens"] == strong["input_tokens"]
    # Project rows in the summary carry the rate limit field too.
    assert summary["spend_by_project"][0]["rate_limit_per_minute"] is None
