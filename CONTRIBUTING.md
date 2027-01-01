# Contributing to RouteWise

Thanks for looking. RouteWise is a small, readable codebase on
purpose: a FastAPI gateway in `backend/`, a React TypeScript
dashboard in `frontend/`, an evaluation worker in `worker/`, helper
scripts in `scripts/`, and dependency-free clients in `examples/`.
It runs in mock mode by default, so you can develop everything
without provider keys or spending anything.

## The one hard rule

Keys never go in commits. No provider keys, no admin tokens, no
real project API keys, no webhook URLs with secret tokens — not in
code, tests, docs, screenshots, or issue text. Configuration comes
from environment variables only; `.env.example` lists the names and
`.env` itself is gitignored. If a key ever lands in a commit, treat
it as leaked: revoke it at the provider first, then clean up.

## Local setup

Windows PowerShell, from the repo root:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Then the frontend in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

macOS or Linux, from the repo root:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Without Docker the backend uses a local
SQLite file and an in-memory cache, in mock mode, so no keys are
needed. `docker compose up --build` runs the full stack with
PostgreSQL and Redis instead. To see a dashboard with data in it,
run `python scripts/seed_demo.py` from the repo root.

## Tests

Backend tests and the frontend build must both pass before a change
is done. Windows PowerShell:

```powershell
cd backend
python -m pytest tests -q
cd ..\frontend
npm run build
```

macOS or Linux:

```bash
cd backend
python -m pytest tests -q
cd ../frontend
npm run build
```

New behaviour needs a test beside it in `backend/tests/`. Schema
changes need an Alembic migration in `backend/alembic/versions/`,
checked against a fresh database with `alembic upgrade head`.

## Making changes

- Keep the routing rules explainable. Every routing decision logs a
  human-readable reason, and that stays true for anything new.
- Costs are estimates from stored prices. Label them as estimates
  wherever they are shown, and never invent a metric: numbers in
  the README come from a run you can reproduce, with its conditions
  stated.
- Mock mode is the default and must keep working with no keys.
  Real provider calls happen only when `ROUTEWISE_MOCK=0` and the
  matching key is in the environment.
- The dashboard stays minimal and dark: tools and data, no filler
  sections, no developer-status text. Limitations belong in the
  README, not hidden and not in the UI.
- Small, focused commits with plain messages describing what
  changed.

## Reporting problems

Say what you ran, what you expected, and what happened, with the
relevant log lines or response body. Leave keys and tokens out of
the report; a masked key prefix is plenty.
