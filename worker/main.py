"""RouteWise eval worker: a separate service from the gateway.

It polls the shared database for queued eval runs (created by
POST /evals/run with EVAL_INLINE=0 on the gateway), claims one at a time,
and executes it with the same eval core the gateway uses inline in
local/mock mode. Slow evaluation batches therefore never block live
routing requests. This is the microservice boundary: gateway = live
traffic, worker = batch quality proof, shared PostgreSQL between them.

Run modes:
  python main.py           poll forever (docker-compose / deploy)
  python main.py --once    process every currently queued run, then exit
"""
import argparse
import os
import sys
import time

# The worker reuses the backend package (models, eval core, providers).
# In Docker the backend code is copied next to this file; locally it is
# found relative to the repo root.
for candidate in (os.path.join(os.path.dirname(__file__), "backend"),
                  os.path.join(os.path.dirname(__file__), "..", "backend")):
    if os.path.isdir(os.path.join(candidate, "app")):
        sys.path.insert(0, os.path.abspath(candidate))
        break

from app.catalog import seed_catalog  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.evals import execute_run  # noqa: E402
from app.models import EvalRun  # noqa: E402

POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", "5"))


def claim_next_run(db):
    """Atomically claim the oldest queued run, or return None.

    The UPDATE ... WHERE status='queued' guard means two workers racing
    for the same run cannot both execute it: only the one whose update
    matched a row proceeds.
    """
    run = (db.query(EvalRun).filter_by(status="queued")
           .order_by(EvalRun.created_at, EvalRun.id).first())
    if run is None:
        return None
    claimed = (db.query(EvalRun)
               .filter_by(id=run.id, status="queued")
               .update({"status": "running"}))
    db.commit()
    if not claimed:
        return None
    db.refresh(run)
    return run


def process_queued(db):
    """Execute every queued run once. Returns how many were processed."""
    processed = 0
    while True:
        run = claim_next_run(db)
        if run is None:
            return processed
        print(f"[worker] eval run {run.id} ({run.mode}) started", flush=True)
        execute_run(db, run)
        print(f"[worker] eval run {run.id} {run.status}: "
              f"quality={run.quality_score} "
              f"passed={run.passed_count}/{run.prompt_count} "
              f"estimated_cost=${run.total_cost_usd:.6f}", flush=True)
        processed += 1


def main():
    parser = argparse.ArgumentParser(description="RouteWise eval worker")
    parser.add_argument("--once", action="store_true",
                        help="process queued runs once, then exit")
    args = parser.parse_args()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_catalog(db)
        if args.once:
            count = process_queued(db)
            print(f"[worker] processed {count} queued run(s)", flush=True)
            return
        print(f"[worker] polling for queued eval runs every {POLL_SECONDS}s",
              flush=True)
        while True:
            try:
                process_queued(db)
            except Exception as exc:  # keep polling; a bad run must not kill us
                db.rollback()
                print(f"[worker] error: {exc}", flush=True)
            time.sleep(POLL_SECONDS)
    finally:
        db.close()


if __name__ == "__main__":
    main()
