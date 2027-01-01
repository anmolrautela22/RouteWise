"""Time the dashboard aggregate queries against the current database.

Usage (from repo root):
  python scripts/seed_requests.py --count 20000
  python scripts/benchmark.py --repeat 20

Reports p50/p95 wall-clock milliseconds per query, the request-row count,
and the database kind. Numbers are only meaningful with their conditions:
a local SQLite run does not predict PostgreSQL on a laptop or a deploy.
Record the exact output (with conditions) wherever the numbers are quoted.
"""
import argparse
import math
import time

from _bootstrap import database_kind, open_db

from app.main import dashboard_summary, latency_percentile, list_requests
from app.models import RequestLog


def percentile(values, pct):
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[index]


def time_query(label, fn, repeat):
    samples = []
    for _ in range(repeat):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000)
    print(f"{label:<34} p50 {percentile(samples, 50):8.2f} ms   "
          f"p95 {percentile(samples, 95):8.2f} ms   "
          f"min {min(samples):8.2f} ms")
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=20)
    args = parser.parse_args()

    db = open_db()
    rows = db.query(RequestLog).count()
    print(f"Database: {database_kind()}   request rows: {rows}   "
          f"repeats per query: {args.repeat}")
    if rows == 0:
        print("No request rows yet. Run scripts/seed_requests.py first.")
        return
    time_query("GET /dashboard/summary (all aggregates)",
               lambda: dashboard_summary(db), args.repeat)
    time_query("latency p95 percentile query",
               lambda: latency_percentile(db, 95), args.repeat)
    time_query("GET /requests page 1 (newest first)",
               lambda: list_requests(page=1, page_size=20, db=db), args.repeat)
    time_query("GET /requests search filter",
               lambda: list_requests(q="capital", page=1, page_size=20, db=db),
               args.repeat)
    db.close()


if __name__ == "__main__":
    main()
