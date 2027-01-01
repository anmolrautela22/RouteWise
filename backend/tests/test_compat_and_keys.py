import csv
import io

import httpx
import pytest

from app import providers
from app.config import settings
from conftest import auth


def completions(client, project, payload):
    return client.post("/v1/chat/completions", json=payload, headers=auth(project))


# --- OpenAI-compatible endpoint ---

def test_completions_auto_returns_openai_shape(client, project):
    response = completions(client, project, {
        "model": "auto",
        "messages": [{"role": "user", "content": "Say hello in one line."}],
        "max_tokens": 64,
    })
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["id"].startswith("chatcmpl-")
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert body["choices"][0]["message"]["content"]
    assert body["choices"][0]["finish_reason"] == "stop"
    usage = body["usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
    assert body["routewise"]["requested_model"] == "auto"
    assert body["routewise"]["tier"] in ("cheap", "strong")
    assert body["routewise"]["routing_reason"]


def test_completions_tier_and_named_model(client, project):
    strong = completions(client, project, {
        "model": "strong",
        "messages": [{"role": "user", "content": "hello there"}],
    }).json()
    assert strong["routewise"]["tier"] == "strong"

    pinned = completions(client, project, {
        "model": "gemini-2.5-flash",
        "messages": [{"role": "user", "content": "hello again"}],
    }).json()
    assert pinned["model"] == "gemini-2.5-flash"
    assert pinned["routewise"]["provider"] == "gemini"
    assert "requested by caller" in pinned["routewise"]["routing_reason"]


def test_completions_unknown_model_and_validation(client, project):
    unknown = completions(client, project, {
        "model": "gpt-9-ultra",
        "messages": [{"role": "user", "content": "hi"}],
    })
    assert unknown.status_code == 422
    assert "llama-3.1-8b-instant" in unknown.json()["detail"]

    empty = completions(client, project, {"model": "auto", "messages": []})
    assert empty.status_code == 422

    no_key = client.post("/v1/chat/completions", json={
        "model": "auto",
        "messages": [{"role": "user", "content": "hi"}],
    })
    assert no_key.status_code == 401


def test_completions_system_and_content_parts(client, project):
    response = completions(client, project, {
        "model": "cheap",
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": [{"type": "text", "text": "Say hi."}]},
        ],
    })
    assert response.status_code == 200
    assert response.json()["routewise"]["tier"] == "cheap"


# --- API key management ---

def test_list_keys_masked(client, project):
    response = client.get(f"/projects/{project['id']}/keys")
    assert response.status_code == 200
    keys = response.json()
    assert len(keys) == 1
    assert keys[0]["masked_key"].endswith("…")
    assert project["api_key"] not in response.text
    assert keys[0]["revoked"] is False
    assert client.get("/projects/9999/keys").status_code == 404


def test_revoke_key_stops_auth(client, project):
    key_id = client.get(f"/projects/{project['id']}/keys").json()[0]["id"]
    revoked = client.post(f"/projects/{project['id']}/keys/{key_id}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
    chat = client.post("/v1/chat", json={"prompt": "hello"}, headers=auth(project))
    assert chat.status_code == 401


def test_rotate_key_old_dies_new_works(client, project):
    key_id = client.get(f"/projects/{project['id']}/keys").json()[0]["id"]
    rotated = client.post(f"/projects/{project['id']}/keys/{key_id}/rotate")
    assert rotated.status_code == 200
    body = rotated.json()
    new_key = body["api_key"]
    assert new_key != project["api_key"]
    assert body["revoked_key_id"] == key_id

    old_chat = client.post("/v1/chat", json={"prompt": "hello"}, headers=auth(project))
    assert old_chat.status_code == 401
    new_chat = client.post(
        "/v1/chat", json={"prompt": "hello"},
        headers={"Authorization": f"Bearer {new_key}"})
    assert new_chat.status_code == 200

    keys = client.get(f"/projects/{project['id']}/keys").json()
    assert len(keys) == 2
    assert new_key not in str(keys)


# --- CSV export ---

def test_csv_export_headers_rows_and_filters(client, project):
    client.post("/v1/chat", json={"prompt": 'Hello, "quoted" world'},
                headers=auth(project))
    client.post("/v1/chat", json={"prompt": "Another prompt entirely"},
                headers=auth(project))

    response = client.get("/requests/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "routewise-requests.csv" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 2
    assert rows[0]["status"] == "success"
    assert rows[0]["project"] == "demo"
    previews = {row["prompt_preview"] for row in rows}
    assert 'Hello, "quoted" world' in previews  # comma/quote escaping round-trips

    filtered = client.get("/requests/export.csv", params={"q": "quoted"})
    filtered_rows = list(csv.DictReader(io.StringIO(filtered.text)))
    assert len(filtered_rows) == 1

    none = client.get("/requests/export.csv", params={"status": "error"})
    assert list(csv.DictReader(io.StringIO(none.text))) == []


def test_csv_export_formula_injection_escaped(client, project):
    client.post("/v1/chat", json={"prompt": "=2+2 is a formula"},
                headers=auth(project))
    rows = list(csv.DictReader(io.StringIO(client.get("/requests/export.csv").text)))
    assert rows[0]["prompt_preview"].startswith("'=")


# --- Provider timeout and retry ---

class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


@pytest.fixture()
def real_groq(monkeypatch):
    monkeypatch.setattr(settings, "mock_mode", False)
    monkeypatch.setattr(settings, "groq_api_key", "test-key-not-real")
    monkeypatch.setattr(settings, "provider_retry_backoff_seconds", 0)
    monkeypatch.setattr(settings, "provider_timeout_seconds", 7)


def test_provider_retries_once_on_500_then_succeeds(monkeypatch, real_groq):
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            return FakeResponse(500)
        return FakeResponse(200, {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        })

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    answer, tokens_in, tokens_out = providers.call_model(
        "groq", "llama-3.1-8b-instant", "hi", 16)
    assert answer == "ok"
    assert (tokens_in, tokens_out) == (3, 1)
    assert calls == [7, 7]  # configured timeout used on both attempts


def test_provider_timeout_becomes_provider_error_after_retry(monkeypatch, real_groq):
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=httpx.Request("POST", url))

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    with pytest.raises(providers.ProviderError, match="timed out"):
        providers.call_model("groq", "llama-3.1-8b-instant", "hi", 16)
    assert len(calls) == 2  # first try plus exactly one retry


def test_provider_4xx_not_retried(monkeypatch, real_groq):
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(1)
        return FakeResponse(400)

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    with pytest.raises(providers.ProviderError, match="400"):
        providers.call_model("groq", "llama-3.1-8b-instant", "hi", 16)
    assert len(calls) == 1
