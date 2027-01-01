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
- **Rate limiting.** Each API key gets a request budget per minute
  (60 by default, `RATE_LIMIT_PER_MINUTE` to change, 0 to disable).
  Over the limit, the gateway answers 429 with a `Retry-After` header
  instead of spending money.
- **Tier override.** Callers who already know what a request needs can
  send `"tier": "cheap"` or `"tier": "strong"`; the default `"auto"`
  lets the complexity rules decide. The override is logged as the
  routing reason, and cached answers are kept per tier.
- **OpenAI-compatible endpoint.** `POST /v1/chat/completions` accepts
  the usual `model`/`messages`/`max_tokens` payload, so tools built for
  the OpenAI API can point at RouteWise. `model` can be `"auto"`,
  `"cheap"`, `"strong"`, or a catalogue model name to pin that model.
  Replies keep the OpenAI shape, with routing details in a `routewise`
  field.
- **Key management.** List a project's keys masked, revoke one, or
  rotate one: rotation issues a replacement shown once and stops the
  old key immediately. The dashboard has controls for all three.
- **CSV export.** Download the request log with the current search and
  status filters from the dashboard, or `GET /requests/export.csv`.
- **Provider retries.** Real provider calls time out after
  `PROVIDER_TIMEOUT_SECONDS` (30 by default) and retry once after
  `PROVIDER_RETRY_BACKOFF_SECONDS` on timeouts, network errors, rate
  limits, and provider 5xx replies. Bad requests fail immediately, and
  tier fallback still applies after that.
- **Budget alerts.** Give a project a `webhook_url` and RouteWise POSTs
  a small JSON alert when estimated spend crosses 80% and 100% of its
  budget, once per threshold. A failing webhook never breaks a chat
  response.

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

Or use the OpenAI-compatible endpoint. `model` accepts `auto`, `cheap`,
`strong`, or a catalogue model name such as `llama-3.3-70b-versatile`:

```powershell
curl -X POST http://localhost:8000/v1/chat/completions -H "Authorization: Bearer <your-key>" -H "Content-Type: application/json" -d "{\"model\":\"auto\",\"messages\":[{\"role\":\"user\",\"content\":\"Say hello in one line.\"}]}"
```

Manage keys and export the log:

```powershell
curl http://localhost:8000/projects/1/keys
curl -X POST http://localhost:8000/projects/1/keys/1/rotate
curl -X POST http://localhost:8000/projects/1/keys/1/revoke
curl "http://localhost:8000/requests/export.csv?status=success" -o routewise-requests.csv
```

## Evaluations

Run one from the dashboard's Evaluations section, or directly:

```powershell
curl -X POST http://localhost:8000/evals/run
curl http://localhost:8000/evals
```

Fifty fixed prompts (25 simple, 25 hard) run twice: once routed, once
premium-only. An answer passes when it contains every expected keyword.
`python scripts/seed_demo.py` also seeds demo traffic and one evaluation
run so a fresh dashboard has data.

## Results

Measured locally on 1 January 2027, mock providers, SQLite, Python
3.12.3 on a 4-core Linux sandbox. These numbers describe this setup,
not a production deploy.

Evaluation, 50 prompts, mock answers:

| Mode | Passed | Quality | Estimated cost |
| --- | --- | --- | --- |
| Routed | 25/50 | 50% | $0.001245 |
| Premium-only | 25/50 | 50% | $0.004311 |

Routing cost about 71% less on estimated prices at the same mock
quality. Mock answers are placeholders, so this proves the harness,
routing, and cost accounting. A real quality claim needs real
provider keys.

Dashboard queries over 20,048 request rows (20,000 seeded synthetic
rows plus 48 demo requests), 20 repeats each:

| Query | p50 | p95 |
| --- | --- | --- |
| `GET /dashboard/summary` (all aggregates) | 58.26 ms | 80.06 ms |
| Latency p95 percentile query | 12.88 ms | 19.17 ms |
| `GET /requests` page 1, newest first | 5.66 ms | 6.31 ms |
| `GET /requests` search filter | 10.83 ms | 14.72 ms |

Reproduce with `python scripts/seed_requests.py --count 20000` then
`python scripts/benchmark.py --repeat 20`. SQLite numbers do not
predict PostgreSQL; they show the aggregate queries stay in SQL
instead of loading the table into Python.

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
- Rate limiting is in-memory and per gateway process. A multi-instance
  deploy would move it to Redis, where the prompt cache already lives.
- Budget alerts fire on estimated spend, so they inherit the pricing
  estimate caveat above.
- The OpenAI-compatible endpoint covers chat completions only: no
  streaming, tools, or embeddings, and `temperature` is accepted but
  ignored. Multi-turn messages are flattened into one prompt.
- Dashboard and key-management endpoints have no login of their own;
  they are built for local use. Put real authentication in front before
  exposing them beyond your own machine.
