"""Load test the gateway over HTTP, standard library only.

Point it at a running server (mock mode is fine):

    python scripts/load_test.py --requests 200 --concurrency 10

Without ROUTEWISE_API_KEY it creates its own load-test project first
(ROUTEWISE_ADMIN_TOKEN is sent if set). Prompts cycle through a small
pool, so repeats exercise the exact-prompt cache and the report shows
the cache hit rate alongside latency percentiles and the error rate.

The per-key rate limit (60/minute by default) will throttle a load
test on purpose. For a clean run, start the gateway with
RATE_LIMIT_PER_MINUTE=0, or expect honest 429s in the report.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PROMPTS = [
    "Say hello in one line.",
    "Summarise this ticket in one line.",
    "What is the capital of France?",
    "Translate 'thank you' to Hindi.",
    "Give a one-line definition of caching.",
    "Prove step by step why caching saves money here.",
    "Design a retry policy and explain the trade-offs in detail.",
    "Analyse the complexity of this routing approach step by step.",
    "Write a haiku about monsoon rain.",
    "List three benefits of connection pooling.",
]


def http_json(base_url, method, path, body=None, headers=None):
    req = urllib.request.Request(
        base_url + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except (ValueError, UnicodeDecodeError):
            return exc.code, {}


def percentile(sorted_values, pct):
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1,
                max(0, math.ceil(pct / 100 * len(sorted_values)) - 1))
    return sorted_values[index]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",
                        default=os.environ.get("ROUTEWISE_BASE_URL",
                                               "http://localhost:8000"))
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--budget-usd", type=float, default=100.0,
                        help="budget for the auto-created project")
    args = parser.parse_args()
    if args.requests < 1 or args.concurrency < 1:
        parser.error("--requests and --concurrency must be at least 1")

    api_key = os.environ.get("ROUTEWISE_API_KEY", "")
    if not api_key:
        headers = {}
        if os.environ.get("ROUTEWISE_ADMIN_TOKEN"):
            headers["X-Admin-Token"] = os.environ["ROUTEWISE_ADMIN_TOKEN"]
        status, project = http_json(
            args.base_url, "POST", "/projects",
            {"name": "load-test", "budget_usd": args.budget_usd}, headers)
        if status != 201:
            print(f"Could not create load-test project: HTTP {status} "
                  f"{project.get('detail', '')}", file=sys.stderr)
            return 1
        api_key = project["api_key"]

    def one_request(index):
        prompt = PROMPTS[index % len(PROMPTS)]
        started = time.perf_counter()
        status, payload = http_json(
            args.base_url, "POST", "/v1/chat",
            {"prompt": prompt, "max_tokens": 64},
            {"Authorization": f"Bearer {api_key}"})
        latency_ms = (time.perf_counter() - started) * 1000
        return status, latency_ms, bool(payload.get("cache_hit"))

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(pool.map(one_request, range(args.requests)))
    elapsed = time.perf_counter() - started

    latencies = sorted(latency for _, latency, _ in results)
    errors = sum(1 for status, _, _ in results if status != 200)
    cache_hits = sum(1 for status, _, hit in results
                     if status == 200 and hit)
    statuses = {}
    for status, _, _ in results:
        statuses[status] = statuses.get(status, 0) + 1

    print(f"Load test: {args.requests} requests, "
          f"concurrency {args.concurrency}, against {args.base_url}")
    print(f"Elapsed: {elapsed:.2f}s "
          f"({args.requests / elapsed:.1f} requests/second)")
    print(f"Latency p50 {percentile(latencies, 50):.2f} ms, "
          f"p95 {percentile(latencies, 95):.2f} ms, "
          f"p99 {percentile(latencies, 99):.2f} ms")
    print(f"Errors: {errors}/{args.requests} "
          f"({100 * errors / args.requests:.1f}%), "
          f"statuses {dict(sorted(statuses.items()))}")
    print(f"Cache hits: {cache_hits}/{args.requests} "
          f"({100 * cache_hits / args.requests:.1f}%)")
    if statuses.get(429):
        print("Note: 429s are the per-key rate limit doing its job. "
              "Restart the gateway with RATE_LIMIT_PER_MINUTE=0 for "
              "an unthrottled run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
