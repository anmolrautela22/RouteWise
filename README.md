# RouteWise

Simple requests to cheap models. Hard requests to strong models. Every
decision logged, priced, and visible.

Apps that call AI models usually send every request to one expensive model,
even simple ones like "summarise this in one line". RouteWise is a gateway
that sits between an app and the model providers: it reads each request,
routes simple work to a cheap fast model and hard work to a strong model,
falls back automatically when a provider errors, caches repeat prompts,
enforces a budget per project, and shows a dashboard of estimated cost
saved, latency, model mix, and budget usage.

## What it does

- **Projects with API keys and budgets.** Keys are shown once and stored
  hashed. A request that could push a project over its budget is rejected
  with a clear error, not silently billed.
- **Explainable routing.** Transparent complexity rules pick the cheap or
  strong tier, and every request logs the human-readable reason.
- **Provider fallback.** If the primary model errors or rate-limits, the
  next model in the tier answers, and the log says why.
- **Exact-prompt cache.** Repeat prompts are served free from Redis (or an
  in-memory cache when Redis is not configured).
- **Dashboard.** Estimated cost versus premium-only routing, latency
  p50/p95, model mix, budget usage, and a searchable, filterable,
  paginated request explorer.
- **Mock providers by default.** The whole system runs with deterministic
  mock answers and no API keys. Real Groq/Gemini calls happen only when
  `ROUTEWISE_MOCK=0` and the matching key is in the environment.
- **Quality checks.** A built-in evaluation set runs the same prompts
  through routed mode and premium-only mode and compares answer quality
  against estimated cost, so cheaper never quietly means worse.

## Architecture

- `frontend/` — React + TypeScript (strict) dashboard built with Vite.
- `backend/` — FastAPI gateway: auth, validation, routing, provider calls,
  caching, request logging, dashboard aggregates.
- PostgreSQL for projects, API keys, providers, models, pricing, and the
  request log (SQLite fallback for local runs and tests). Alembic
  migrations live in `backend/alembic/`.
- Redis for the exact-prompt cache when `REDIS_URL` is set.

- `worker/` — a small separate service that runs evaluation batches in
  the background so slow quality checks never block live requests.
- `scripts/` — seed demo traffic, seed large request volumes, and
  benchmark the dashboard queries.

## Run with Docker

```powershell
docker compose up --build
```

Then open http://localhost:5173 and create a demo project from the
dashboard. The API is at http://localhost:8000 (docs at `/docs`).

## Run locally without Docker (Windows PowerShell)

Backend, from the repo root:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Frontend, in a second terminal from the repo root:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Without Docker the backend uses a local SQLite
file and an in-memory cache, in mock mode, so no keys are needed.

## Use the API

Create a project (the API key is returned once):

```powershell
curl -X POST http://localhost:8000/projects -H "Content-Type: application/json" -d "{\"name\":\"demo\",\"budget_usd\":1.0}"
```

Send a chat request through the router:

```powershell
curl -X POST http://localhost:8000/v1/chat -H "Authorization: Bearer <your-key>" -H "Content-Type: application/json" -d "{\"prompt\":\"Say hello in one line.\"}"
```

## Tests

```powershell
cd backend
python -m pytest tests -q
cd ..\frontend
npm run build
```

## Honest limitations

- Costs are **estimates** from stored list prices, not billing data. Free
  tiers and provider pricing change; review `backend/app/catalog.py`
  before trusting the numbers.
- Mock mode answers are deterministic placeholders, clearly labelled
  `[mock:<model>]`. They prove routing, caching, budgets, and logging, not
  answer quality.
- Routing rules are transparent heuristics, not a learned classifier. The
  evaluation set exists to measure where they choose wrong.
- API keys for real providers belong only in your local `.env` or deploy
  secrets, never in commits or screenshots.
