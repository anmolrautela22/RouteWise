import csv
import io
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db import SessionLocal
from app.models import RequestLog
from tests.conftest import auth


def _chat(client, project, prompt):
    response = client.post("/v1/chat", headers=auth(project),
                           json={"prompt": prompt})
    assert response.status_code == 200, response.text
    return response.json()


def test_log_prompts_off_redacts_log_detail_and_csv(client, project,
                                                    monkeypatch):
    monkeypatch.setattr(settings, "log_prompts", False)
    secret_prompt = "My private question about quarterly revenue numbers"
    _chat(client, project, secret_prompt)

    listing = client.get("/requests").json()
    assert listing["total"] == 1
    preview = listing["items"][0]["prompt_preview"]
    assert preview.startswith("[redacted sha256:")
    assert "private" not in preview

    detail = client.get(f"/requests/{listing['items'][0]['id']}").json()
    assert detail["redacted"] is True
    assert detail["prompt"] is None
    assert detail["answer"] is None

    db = SessionLocal()
    try:
        row = db.query(RequestLog).one()
        assert row.prompt_text is None
        assert row.answer_text is None
        assert len(row.prompt_hash) == 64
    finally:
        db.close()

    export = client.get("/requests/export.csv").text
    assert "private" not in export
    rows = list(csv.DictReader(io.StringIO(export)))
    assert rows[0]["prompt_preview"] == ""


def test_log_prompts_off_similarity_cache_still_works(client, project,
                                                       monkeypatch):
    monkeypatch.setattr(settings, "log_prompts", False)
    first = _chat(client, project,
                  "Please summarise the quarterly revenue report for me")
    assert first["cache_hit"] is False
    # Near-duplicate: same words, shuffled with a filler word.
    second = _chat(client, project,
                   "Please summarise the quarterly revenue report for me please")
    assert second["cache_hit"] is True
    assert second["cache_type"] == "similarity"
    # Both log rows stay redacted even though the cache held the text.
    db = SessionLocal()
    try:
        rows = db.query(RequestLog).all()
        assert len(rows) == 2
        assert all(row.prompt_text is None for row in rows)
        assert all(row.answer_text is None for row in rows)
    finally:
        db.close()


def test_log_prompts_on_keeps_text_by_default(client, project):
    _chat(client, project, "Say hello in one line.")
    detail_id = client.get("/requests").json()["items"][0]["id"]
    detail = client.get(f"/requests/{detail_id}").json()
    assert detail["redacted"] is False
    assert detail["prompt"] == "Say hello in one line."
    assert detail["answer"]


def _seed_request(project_id, created_at, preview):
    db = SessionLocal()
    try:
        db.add(RequestLog(
            project_id=project_id, prompt_hash="a" * 64,
            prompt_preview=preview, prompt_text=preview,
            answer_text="ok", routing_reason="test", status="success",
            created_at=created_at))
        db.commit()
    finally:
        db.close()


def test_purge_deletes_only_old_requests(client, project):
    now = datetime.now(timezone.utc)
    _seed_request(project["id"], now - timedelta(days=120), "old one")
    _seed_request(project["id"], now - timedelta(days=91), "also old")
    _seed_request(project["id"], now - timedelta(days=10), "recent")
    _seed_request(project["id"], now, "today")

    response = client.post("/admin/purge-requests",
                           json={"older_than_days": 90})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == 2
    assert body["older_than_days"] == 90

    remaining = client.get("/requests").json()
    assert remaining["total"] == 2
    previews = {item["prompt_preview"] for item in remaining["items"]}
    assert previews == {"recent", "today"}


def test_purge_validation(client):
    assert client.post("/admin/purge-requests",
                       json={"older_than_days": -1}).status_code == 422
    assert client.post("/admin/purge-requests",
                       json={"older_than_days": 99999}).status_code == 422
    assert client.post("/admin/purge-requests",
                       json={}).status_code == 422


def test_purge_and_settings_are_admin_guarded(client, monkeypatch):
    monkeypatch.setattr(settings, "admin_token", "s3cret-token")
    assert client.post("/admin/purge-requests",
                       json={"older_than_days": 90}).status_code == 401
    assert client.get("/settings/routing").status_code == 401
    assert client.patch("/settings/routing",
                        json={"strong_score_threshold": 1}).status_code == 401
    headers = {"X-Admin-Token": "s3cret-token"}
    assert client.get("/settings/routing", headers=headers).status_code == 200
    assert client.post("/admin/purge-requests", headers=headers,
                       json={"older_than_days": 90}).status_code == 200


def test_routing_settings_defaults_match_builtin_rules(client):
    body = client.get("/settings/routing").json()
    assert body["long_prompt_chars"] == 600
    assert body["medium_prompt_chars"] == 240
    assert body["multi_question_count"] == 3
    assert body["strong_score_threshold"] == 2
    assert "debug" in body["strong_keywords"]
    assert body["cheap_keywords"] == []


def test_threshold_change_flips_borderline_prompt(client, project):
    # ~300 chars, no keywords, one question: medium length scores 1,
    # below the default strong threshold of 2, so it routes cheap.
    borderline = ("Tell me about the history of railways in India and "
                  "how the network grew over the decades. " * 3).strip()
    assert 240 < len(borderline) < 600
    first = _chat(client, project, borderline)
    assert first["tier"] == "cheap"

    response = client.patch("/settings/routing",
                            json={"strong_score_threshold": 1})
    assert response.status_code == 200, response.text
    assert response.json()["strong_score_threshold"] == 1

    # A different prompt of the same shape, so the cache cannot mask it.
    other = ("Tell me about the history of canals in Britain and "
             "how the network grew over the decades. " * 3).strip()
    second = _chat(client, project, other)
    assert second["tier"] == "strong"
    assert "medium-length prompt" in second["routing_reason"]


def test_keyword_lists_change_routing(client, project):
    prompt = "Please frobnicate the widget for me."
    assert _chat(client, project, prompt)["tier"] == "cheap"

    response = client.patch(
        "/settings/routing",
        json={"strong_keywords": ["frobnicate"]})
    assert response.status_code == 200
    # Same prompt would hit the cheap-tier cache; vary it slightly.
    second = _chat(client, project, "Please frobnicate the gadget for me.")
    assert second["tier"] == "strong"
    assert "frobnicate" in second["routing_reason"]

    # A cheap keyword pulls a strong-keyword prompt back down.
    client.patch("/settings/routing",
                 json={"cheap_keywords": ["widget"]})
    third = _chat(client, project, "Frobnicate the widget quickly please.")
    assert third["tier"] == "cheap"


def test_routing_settings_validation(client):
    assert client.patch("/settings/routing", json={}).status_code == 422
    assert client.patch(
        "/settings/routing",
        json={"medium_prompt_chars": 700}).status_code == 422
    assert client.patch(
        "/settings/routing",
        json={"strong_keywords": ["debug"],
              "cheap_keywords": ["Debug"]}).status_code == 422
    assert client.patch(
        "/settings/routing",
        json={"strong_score_threshold": 0}).status_code == 422
    assert client.patch(
        "/settings/routing",
        json={"strong_keywords": ["  "]}).status_code == 422
    # Keywords are normalised: trimmed, lowercased, de-duplicated.
    response = client.patch(
        "/settings/routing",
        json={"strong_keywords": [" Debug ", "debug", "Prove"]})
    assert response.status_code == 200
    assert response.json()["strong_keywords"] == ["debug", "prove"]


def test_eval_history_chronological(client):
    assert client.get("/evals/history").json()["runs"] == []
    client.post("/evals/run")
    client.post("/evals/run")
    body = client.get("/evals/history").json()
    runs = body["runs"]
    assert len(runs) == 4
    assert [run["mode"] for run in runs] == [
        "routed", "premium_only", "routed", "premium_only"]
    assert [run["id"] for run in runs] == sorted(run["id"] for run in runs)
    for run in runs:
        assert run["status"] == "completed"
        assert run["quality_score"] is not None
        assert run["estimated_cost_usd"] >= 0
        assert run["created_at"]
    # Limit keeps the most recent runs, still oldest first.
    limited = client.get("/evals/history", params={"limit": 2}).json()["runs"]
    assert [run["id"] for run in limited] == [runs[2]["id"], runs[3]["id"]]
    assert client.get("/evals/history",
                      params={"limit": 1}).status_code == 422
