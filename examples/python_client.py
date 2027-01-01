"""RouteWise from Python, standard library only.

Start the gateway first (mock mode needs no provider keys), then:

    python examples/python_client.py

Environment:
    ROUTEWISE_BASE_URL    default http://localhost:8000
    ROUTEWISE_API_KEY     optional; without it a demo project is
                          created and its one-time key is used
    ROUTEWISE_ADMIN_TOKEN optional; sent when creating the project
                          if the gateway has ADMIN_TOKEN set
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("ROUTEWISE_BASE_URL", "http://localhost:8000")
API_KEY = os.environ.get("ROUTEWISE_API_KEY", "")
ADMIN_TOKEN = os.environ.get("ROUTEWISE_ADMIN_TOKEN", "")


class RouteWiseError(Exception):
    """The gateway answered with an error status."""

    def __init__(self, status, detail):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


def request(method, path, body=None, api_key=None, admin=False):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if admin and ADMIN_TOKEN:
        headers["X-Admin-Token"] = ADMIN_TOKEN
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        # Errors come back as {"detail": "..."} with a useful message:
        # 401 bad key, 402 budget exceeded, 429 rate limited.
        try:
            detail = json.loads(exc.read().decode()).get("detail", exc.reason)
        except (ValueError, UnicodeDecodeError):
            detail = exc.reason
        raise RouteWiseError(exc.code, detail) from exc
    except urllib.error.URLError as exc:
        raise RouteWiseError(0, f"cannot reach {BASE_URL} ({exc.reason}); "
                                "is the gateway running?") from exc


def create_project(name="python-example", budget_usd=1.0,
                   budget_period="monthly"):
    """Create a project; the returned api_key is shown only once."""
    return request("POST", "/projects",
                   {"name": name, "budget_usd": budget_usd,
                    "budget_period": budget_period},
                   admin=True)


def chat(api_key, prompt, tier="auto", max_tokens=256):
    """One prompt through the router, with the routing reason back."""
    return request("POST", "/v1/chat",
                   {"prompt": prompt, "tier": tier,
                    "max_tokens": max_tokens},
                   api_key=api_key)


def completions(api_key, prompt, model="auto"):
    """OpenAI-shaped chat completions; routing details ride along."""
    return request("POST", "/v1/chat/completions",
                   {"model": model,
                    "messages": [{"role": "user", "content": prompt}]},
                   api_key=api_key)


def stream_completions(api_key, prompt, model="auto"):
    """Yield answer pieces from the Server-Sent Events stream."""
    body = {"model": model, "stream": True,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(
        BASE_URL + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
        method="POST")
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        raise RouteWiseError(exc.code, exc.reason) from exc
    with response:
        for raw_line in response:
            line = raw_line.decode().strip()
            if not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                break
            chunk = json.loads(data)
            piece = chunk["choices"][0]["delta"].get("content", "")
            if piece:
                yield piece


def main():
    api_key = API_KEY
    if not api_key:
        project = create_project()
        api_key = project["api_key"]
        print(f"Created project {project['name']} "
              f"(budget ${project['budget_usd']:.2f} "
              f"{project['budget_period']}); key shown once, "
              "set ROUTEWISE_API_KEY to reuse it.")

    result = chat(api_key, "Say hello in one line.")
    print(f"\nChat ({result['model']}, {result['tier']} tier): "
          f"{result['answer']}")
    print(f"Why: {result['routing_reason']}")
    print(f"Estimated cost: ${result['estimated_cost_usd']:.6f}")

    reply = completions(
        api_key, "Prove step by step why caching saves money here.")
    print(f"\nCompletions ({reply['model']}): "
          f"{reply['choices'][0]['message']['content']}")
    print(f"Routed as: {reply['routewise']['tier']} tier, "
          f"cache hit: {reply['routewise']['cache_hit']}")

    print("\nStreaming: ", end="")
    for piece in stream_completions(api_key, "Count to three, briefly."):
        print(piece, end="", flush=True)
    print()

    # Error handling: a bad key is a clean 401 with a readable detail.
    try:
        chat("not-a-real-key", "Say hello.")
    except RouteWiseError as exc:
        print(f"\nExpected error demo: {exc}")


if __name__ == "__main__":
    try:
        main()
    except RouteWiseError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
