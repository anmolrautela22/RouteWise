from app.evals import load_prompts, score_answer
from app.routing import classify


def test_eval_prompt_set_shape():
    prompts = load_prompts()
    assert len(prompts) == 50
    simple = [p for p in prompts if p["difficulty"] == "simple"]
    hard = [p for p in prompts if p["difficulty"] == "hard"]
    assert len(simple) == 25
    assert len(hard) == 25
    assert len({p["id"] for p in prompts}) == 50
    for item in prompts:
        assert item["expected"], item["id"]
        tier, _ = classify(item["prompt"])
        # The set is designed so routing sends simple work cheap and
        # hard work strong; a mismatch means the set or rules drifted.
        assert tier == ("cheap" if item["difficulty"] == "simple" else "strong"), item["id"]


def test_score_answer_requires_every_keyword():
    assert score_answer("The answer is Paris, France.", ["paris"])
    assert score_answer("PARIS", ["paris"])
    assert not score_answer("The answer is London.", ["paris"])
    assert not score_answer("Paris only.", ["paris", "france"])
    assert not score_answer("", ["paris"])


def test_eval_run_completes_both_modes_in_mock(client):
    response = client.post("/evals/run")
    assert response.status_code == 202
    runs = {run["mode"]: run for run in response.json()["runs"]}
    assert set(runs) == {"routed", "premium_only"}
    for run in runs.values():
        assert run["status"] == "completed"
        assert run["prompt_count"] == 50
        assert run["quality_score"] is not None
        assert 0 <= run["quality_score"] <= 1
        assert run["estimated_cost_usd"] > 0
        assert {c["category"] for c in run["categories"]} == {
            "extraction", "formatting", "classification",
            "reasoning", "maths", "coding"}
        assert sum(c["total"] for c in run["categories"]) == 50
    # Routing must be cheaper than premium-only on estimated prices.
    assert runs["routed"]["estimated_cost_usd"] < runs["premium_only"]["estimated_cost_usd"]
    # Mock answers are placeholders: simple extraction/formatting prompts
    # pass, hard reasoning prompts do not. Both modes see the same mock,
    # so quality is equal and only cost differs. This proves the harness,
    # not model quality.
    assert runs["routed"]["quality_score"] == runs["premium_only"]["quality_score"]
    categories = {c["category"]: c for c in runs["routed"]["categories"]}
    assert categories["extraction"]["passed"] == categories["extraction"]["total"]
    assert categories["reasoning"]["passed"] == 0


def test_list_evals_returns_latest_runs(client):
    assert client.get("/evals").json()["runs"] == []
    client.post("/evals/run")
    body = client.get("/evals").json()
    assert body["mock_mode"] is True
    assert len(body["runs"]) == 2
    assert {run["mode"] for run in body["runs"]} == {"routed", "premium_only"}
