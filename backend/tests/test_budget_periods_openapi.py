import hashlib
import importlib.util
import os
import py_compile
from datetime import timedelta

from app import main as main_module
from app.budgets import period_key, period_start, utcnow
from app.db import SessionLocal
from app.models import Project, RequestLog
from conftest import auth

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


def _seed_spend(project_id, cost, created_at):
    db = SessionLocal()
    try:
        db.add(RequestLog(
            project_id=project_id, model_id=None,
            prompt_hash=hashlib.sha256(
                f"seed-{project_id}-{created_at}".encode()).hexdigest(),
            prompt_preview="seeded spend", routing_reason="seed",
            status="success", cache_hit=False, input_tokens=1,
            output_tokens=1, estimated_cost_usd=cost,
            premium_cost_usd=cost, latency_ms=1.0,
            created_at=created_at))
        db.commit()
    finally:
        db.close()


def _monthly_project(client, budget=0.001, **extra):
    response = client.post("/projects", json={
        "name": "monthly", "budget_usd": budget,
        "budget_period": "monthly", **extra})
    assert response.status_code == 201
    return response.json()


def test_monthly_project_reports_period_fields(client):
    project = _monthly_project(client, budget=25.0)
    assert project["budget_period"] == "monthly"
    assert project["budget_period_start"] == period_start().date().isoformat()
    assert project["spent_usd"] == 0
    assert project["lifetime_spent_usd"] == 0

    lifetime = client.post("/projects", json={
        "name": "lifetime", "budget_usd": 25.0}).json()
    assert lifetime["budget_period"] == "none"
    assert lifetime["budget_period_start"] is None


def test_budget_period_validation(client):
    response = client.post("/projects", json={
        "name": "bad", "budget_usd": 1.0, "budget_period": "weekly"})
    assert response.status_code == 422


def test_prior_month_spend_does_not_block_monthly_project(client):
    project = _monthly_project(client)
    # Twice the whole budget, but spent last month.
    _seed_spend(project["id"], 0.002, period_start() - timedelta(days=1))
    response = client.post("/v1/chat", json={"prompt": "Say hello."},
                           headers=auth(project))
    assert response.status_code == 200

    listed = client.get("/projects").json()
    row = next(p for p in listed if p["id"] == project["id"])
    assert row["spent_usd"] < 0.001  # this month only
    assert row["lifetime_spent_usd"] >= 0.002

    summary = client.get("/dashboard/summary").json()
    spend = next(p for p in summary["spend_by_project"]
                 if p["id"] == project["id"])
    assert spend["budget_period"] == "monthly"
    assert spend["budget_period_start"] == period_start().date().isoformat()
    assert spend["spent_usd"] < 0.001
    assert spend["lifetime_spent_usd"] >= 0.002
    assert spend["budget_used_pct"] < 100


def test_current_month_spend_still_blocks_monthly_project(client):
    project = _monthly_project(client)
    _seed_spend(project["id"], 0.002, utcnow())
    response = client.post("/v1/chat", json={"prompt": "Say hello."},
                           headers=auth(project))
    assert response.status_code == 402
    assert "this month" in response.json()["detail"]


def test_lifetime_project_counts_prior_month_spend(client):
    project = client.post("/projects", json={
        "name": "lifetime", "budget_usd": 0.001}).json()
    _seed_spend(project["id"], 0.002, period_start() - timedelta(days=1))
    response = client.post("/v1/chat", json={"prompt": "Say hello."},
                           headers=auth(project))
    assert response.status_code == 402


def test_monthly_alerts_rearm_when_month_rolls_over(client, monkeypatch):
    sent = []
    monkeypatch.setattr(main_module, "send_budget_alert",
                        lambda url, payload: sent.append(payload) or True)
    project = _monthly_project(
        client, webhook_url="https://example.test/hook")
    # Last month both alerts already fired; this month is at 79%.
    db = SessionLocal()
    try:
        stored = db.query(Project).filter_by(id=project["id"]).first()
        stored.budget_alert_80_sent = True
        stored.budget_alert_100_sent = True
        stored.budget_alert_period = "2000-01"
        db.commit()
    finally:
        db.close()
    _seed_spend(project["id"], 0.00079, utcnow())

    response = client.post(
        "/v1/chat",
        json={"prompt": "Prove step by step the integral trade-offs here.",
              "tier": "strong", "max_tokens": 16},
        headers=auth(project))
    assert response.status_code == 200
    assert len(sent) == 1
    assert sent[0]["threshold_pct"] == 80
    assert sent[0]["budget_period"] == "monthly"
    assert sent[0]["budget_period_start"] == \
        period_start().date().isoformat()

    db = SessionLocal()
    try:
        stored = db.query(Project).filter_by(id=project["id"]).first()
        assert stored.budget_alert_period == period_key()
        assert stored.budget_alert_80_sent is True
        # Re-armed, so the 100% flag from last month was cleared.
        assert stored.budget_alert_100_sent is False
    finally:
        db.close()

    # Same month, same threshold: no second alert.
    client.post("/v1/chat", json={"prompt": "Say hello again."},
                headers=auth(project))
    assert len(sent) == 1


def test_openapi_has_tags_summaries_and_examples(client):
    spec = client.get("/openapi.json").json()
    assert spec["info"]["version"] == "0.9.0"
    tag_names = {tag["name"] for tag in spec["tags"]}
    assert {"Chat", "Projects", "Models", "Dashboard", "Requests",
            "Evaluations", "Settings", "Admin", "Health"} <= tag_names
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            assert operation.get("tags"), f"{method} {path} has no tag"
            assert operation.get("summary"), \
                f"{method} {path} has no summary"
    schemas = spec["components"]["schemas"]
    assert schemas["ProjectCreate"]["examples"][0]["budget_period"] == \
        "monthly"
    assert schemas["ChatRequest"]["examples"]
    assert schemas["OpenAIChatRequest"]["examples"]


def test_example_and_load_test_scripts_compile():
    for relative in ("examples/python_client.py", "scripts/load_test.py"):
        py_compile.compile(os.path.join(REPO_ROOT, relative),
                           doraise=True)


def test_load_test_percentile():
    path = os.path.join(REPO_ROOT, "scripts", "load_test.py")
    spec = importlib.util.spec_from_file_location("load_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    values = list(range(1, 101))
    assert module.percentile(values, 50) == 50
    assert module.percentile(values, 95) == 95
    assert module.percentile(values, 99) == 99
    assert module.percentile([], 95) == 0.0
