# RouteWise

Simple requests to cheap models. Hard requests to strong models. Every
decision logged, priced, and visible.

Apps that call AI models usually send every request to one expensive model,
even simple ones like "summarise this in one line". RouteWise is a gateway
that sits between an app and the model providers: it reads each request,
routes simple work to a cheap fast model and hard work to a strong model,
falls back automatically when a provider errors, caches repeat and
near-duplicate prompts,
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
- **Near-duplicate cache.** The same question asked again with the words
  shuffled or a filler word added is also served free, when it is similar
  enough to a recent prompt from the same project and tier. Similarity is
  local TF-IDF cosine over recent prompts, no embeddings service and no
  prompt leaving the gateway. The threshold defaults to a conservative
  0.92 (`SIMILARITY_CACHE_THRESHOLD`), memory is capped
  (`SIMILARITY_CACHE_MAX_ENTRIES`, oldest evicted first), and
  `SIMILARITY_CACHE_ENABLED=0` turns it off. Hits are logged as
  near-duplicate with their similarity score, so they are easy to audit.
- **Model catalogue.** `GET /models` lists providers, tiers, estimated
  prices, and which models are enabled. `PATCH /models/{id}` updates
  prices (stored as a new pricing row, so past estimates keep the prices
  they were made with) or disables a model; routing then skips it and
  logs the skip. The dashboard has a Models panel for both.
- **Request detail.** Click any request in the dashboard, or call
  `GET /requests/{id}`, to see the full prompt and answer, the routing
  reason, the fallback chain step by step, tokens, estimated cost, and
  whether a cache served it.
- **Readiness check.** `GET /health` stays light for uptime pings.
  `GET /health/ready` also checks the database and reports the cache
  mode and each provider's circuit state, without any secrets.
- **Dashboard.** Estimated cost versus premium-only routing, latency
  p50/p95, model mix with input/output token totals per model beside
  it, budget usage, and a searchable, filterable, paginated request
  explorer. Token totals count provider-answered requests only;
  cache hits reuse an earlier answer and consume no new tokens, so
  counting them would double-count.
- **Mock providers by default.** The whole system runs with deterministic
  mock answers and no API keys. Real Groq/Gemini calls happen only when
  `ROUTEWISE_MOCK=0` and the matching key is in the environment.
- **Quality checks.** A built-in evaluation set runs the same prompts
  through routed mode and premium-only mode and compares answer quality
  against estimated cost, so cheaper never quietly means worse.
- **Rate limiting.** Each API key gets a request budget per minute
  (60 by default, `RATE_LIMIT_PER_MINUTE` to change, 0 to disable).
  Over the limit, the gateway answers 429 with a `Retry-After` header
  instead of spending money. A project can carry its own limit:
  create it with `"rate_limit_per_minute": 120` and that project's
  keys use 120 instead of the global default, or `0` for unlimited
  even when a global limit is set. Leaving it out keeps the global
  default. The dashboard shows each project's limit next to its
  budget, and the demo project form takes one too.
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
- **Streaming.** `POST /v1/chat/completions` with `"stream": true`
  replies with Server-Sent Events in the OpenAI chunk shape, ending in
  `[DONE]`. Routing, auth, rate limits, budgets, cache, and logging run
  exactly once, before the first chunk.
- **Admin token.** Set `ADMIN_TOKEN` and the dashboard, project,
  key-management, request-log, and evaluation endpoints require it in
  the `X-Admin-Token` header. The dashboard asks for it once and keeps
  it only in that browser tab's session storage. Chat endpoints keep
  per-project API keys either way, and leaving the token unset keeps
  the open local behaviour.
- **Daily usage.** `GET /dashboard/daily?days=14` aggregates requests,
  estimated cost, cache hits, errors, and the cheap/strong split per
  UTC day in one SQL query. The dashboard draws it as a bar chart.
- **Provider circuit breaker.** After `CIRCUIT_FAILURE_THRESHOLD`
  consecutive failures from one provider (3 by default, 0 disables),
  the gateway skips it for `CIRCUIT_COOLDOWN_SECONDS` (60 by default)
  and falls back instead, logging the skip. One trial request is let
  through after the cooldown; success closes the circuit, failure
  opens it again.
- **Budget alerts.** Give a project a `webhook_url` and RouteWise POSTs
  a small JSON alert when estimated spend crosses 80% and 100% of its
  budget, once per threshold. A failing webhook never breaks a chat
  response. Every attempt is written to a delivery log
  (`GET /webhooks/deliveries`, filterable by project and paginated,
  plus a Budget alert deliveries panel on the dashboard): project,
  threshold, budget period, and either the receiver's HTTP status
  code or the error that stopped delivery. Webhook URLs are not
  stored in the log, since they can carry secret tokens.
- **Monthly budgets.** Create a project with
  `"budget_period": "monthly"` and its budget applies to the current
  UTC calendar month instead of all time: last month's spend stops
  blocking requests, budget alerts re-arm for the new month, and the
  dashboard shows this month's spend next to the lifetime total. The
  default `"none"` keeps the lifetime budget.
- **Client examples.** `examples/python_client.py` and
  `examples/javascript_client.mjs` use only the standard library and
  built-in `fetch`: project creation, chat, completions, streaming,
  and error handling, with the base URL and key read from the
  environment. No packages to install and no real keys in the code.
- **Load test.** `scripts/load_test.py` (standard library only) drives
  a running gateway at a chosen request count and concurrency and
  reports p50/p95/p99 latency, error rate, and cache hit rate.
- **API docs.** `/docs` groups every endpoint by area with summaries
  and request examples, so the API reads like a product, not a pile
  of routes.
- **Prompt-log privacy.** Set `LOG_PROMPTS=0` and the request log keeps
  only a prompt hash: prompt and answer are stored as NULL, list
  previews show a short hash marker, the detail view says the text was
  not stored, and CSV exports leave prompt text blank (including rows
  logged before the switch). Routing, budgets, and both caches keep
  working; the caches still hold answers, and near-duplicate matching
  still holds recent prompts, in memory or Redis.
- **Retention purge.** `POST /admin/purge-requests` with
  `{"older_than_days": 90}` deletes request-log rows older than that
  and returns how many went. The dashboard's Requests panel has the
  same control behind a confirm step. Projects, keys, and evaluations
  are untouched, but dashboard cost totals are computed from the log,
  so purged history leaves those totals too.
- **Routing rules editor.** The complexity thresholds (medium and long
  prompt lengths, question count, strong score threshold) and the
  strong/cheap keyword lists live in the database, not the code.
  `GET`/`PATCH /settings/routing` reads and updates them with
  validation, the dashboard has a Routing rules panel, and changes
  apply to new requests right away. Defaults reproduce the original
  built-in rules, and every decision still logs its reason.
- **Config export and import.** `GET /admin/config/export` downloads
  the routing settings, the model catalogue with estimated pricing
  and enabled state, and project definitions (name, budget, period,
  rate limit) as JSON. It contains no API keys, no provider keys, no
  admin token, and no webhook URLs, since those can carry secrets.
  `POST /admin/config/import` applies routing settings and model
  pricing/enabled state from such a file, matched by model name,
  validated as a whole before anything changes, and replies with a
  summary of exactly what changed; importing the same file twice
  changes nothing the second time. The exported project list is
  reference only: projects and keys are never imported, whatever the
  file says. The dashboard's Configuration panel does both.
- **Evaluation history.** `GET /evals/history` returns past runs oldest
  first. The dashboard charts routed versus premium-only quality per
  run pair with estimated costs in a table, so a routing-rule change
  can be checked against earlier runs instead of memory.

## Architecture

```mermaid
flowchart LR
    App[Your app] -->|API key| Gateway[RouteWise gateway<br/>FastAPI]
    Dashboard[Dashboard<br/>React + TypeScript] -->|admin token, if set| Gateway
    Gateway --> Auth[Auth, rate limit,<br/>budget check]
    Auth --> Cache{Exact or<br/>near-duplicate cache}
    Cache -->|hit, free| App
    Cache -->|miss| Router[Routing rules<br/>cheap or strong tier]
    Router --> Cheap[Cheap model]
    Router --> Strong[Strong model]
    Cheap -.->|error or rate limit| Fallback[Fallback model<br/>in the same tier]
    Strong -.->|error or rate limit| Fallback
    Gateway --> DB[(PostgreSQL<br/>projects, keys, pricing,<br/>request log, evaluations)]
    Gateway -.-> Redis[(Redis cache,<br/>optional)]
    Worker[Evaluation worker] --> DB
    Gateway -->|budget alerts| Webhook[Your webhook]
```

- `frontend/` — React + TypeScript (strict) dashboard built with Vite.
- `backend/` — FastAPI gateway: auth, validation, routing, provider calls,
  caching, request logging, dashboard aggregates.
- PostgreSQL for projects, API keys, providers, models, pricing, and the
  request log (SQLite fallback for local runs and tests). Alembic
  migrations live in `backend/alembic/`.
- Redis for the exact-prompt cache when `REDIS_URL` is set.

- `worker/` — a small separate service that runs evaluation batches in
  the background so slow quality checks never block live requests.
- `scripts/` — seed demo traffic, seed large request volumes,
  benchmark the dashboard queries, and load test a running gateway.
- `examples/` — dependency-free Python and JavaScript clients.

## How routing decides

Routing is a small set of transparent rules, not a black box. Each
prompt earns points: a long prompt (over 600 characters by default)
scores 2, a medium one (over 240) scores 1, three or more questions
score 1, and each strong signal — words like "prove", "debug",
"algorithm", or "step by step", a code block, or code content —
scores 2. At 2 points or more the request goes to the strong tier;
below that it goes to the cheap tier. Words on the cheap list pull
points back, so borderline prompts can be nudged down.

Every decision is logged with its reason in plain words, for example
"strong model: long prompt, strong keyword 'debug'". The thresholds
and keyword lists are editable from the dashboard's Routing rules
panel (or `GET`/`PATCH /settings/routing`) and apply to new requests
right away. Callers can also skip the rules entirely with
`"tier": "cheap"` or `"tier": "strong"`, and the OpenAI-compatible
endpoint accepts a catalogue model name to pin one model.

Before routing even runs, the gateway checks the API key, the rate
limit, and the project budget, then looks in the exact-prompt and
near-duplicate caches. A cache hit answers free and never reaches a
provider. If the chosen provider errors, the next model in the tier
answers and the log records the fallback chain.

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

## Deploy on Render

`render.yaml` describes the whole setup: a PostgreSQL database, the
backend web service, the static frontend, and an optional evaluation
worker. The backend runs its database migrations on every start, so
there is no separate migration step.

1. Push this repo to GitHub, then in Render choose **New → Blueprint**
   and select the repository. Render reads `render.yaml` and shows
   the services it will create.
2. For a fully free demo, delete the `routewise-worker` service from
   the list before applying (background workers are not on Render's
   free tier). The backend already sets `EVAL_INLINE=1`, so
   evaluations run inside the gateway instead. Keep the worker only
   if you want it on a paid plan.
3. Apply the blueprint and wait for the first deploy. The demo runs
   in mock mode (`ROUTEWISE_MOCK=1`): deterministic placeholder
   answers, no provider keys, nothing billed.
4. Set the two URLs Render could not know in advance. On the backend
   service, set `CORS_ORIGINS` to the frontend URL (for example
   `https://routewise-frontend.onrender.com`). On the frontend
   service, set `VITE_API_URL` to the backend URL (for example
   `https://routewise-backend.onrender.com`) and redeploy the
   frontend, because that value is baked in at build time.
5. Set `ADMIN_TOKEN` on the backend to a long random value before
   sharing the link. Without it, anyone who finds the URL can open
   the dashboard, create projects, and read the request log. The
   dashboard asks for the token once per browser tab.
6. Open the frontend URL, enter the admin token, and create a demo
   project. `GET /health` on the backend confirms it is up, and
   `GET /health/ready` checks the database too.

To answer with real models instead of mocks, set `GROQ_API_KEY`
and/or `GEMINI_API_KEY` in the Render dashboard (backend, and the
worker too if you kept it), then set `ROUTEWISE_MOCK=0` and redeploy.
Keys belong only in Render's environment settings, never in the repo.
Keep the admin token set and the per-project budgets small: a public
gateway with real keys spends real money, and free web services
sleep when idle, so the first request after a quiet spell is slow.
Render's free PostgreSQL also has size and expiry limits; check the
current terms before trusting it with anything beyond a demo.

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

Stream a reply, and check daily usage:

```powershell
curl -N -X POST http://localhost:8000/v1/chat/completions -H "Authorization: Bearer <your-key>" -H "Content-Type: application/json" -d "{\"model\":\"auto\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"Say hello in one line.\"}]}"
curl "http://localhost:8000/dashboard/daily?days=14"
```

If `ADMIN_TOKEN` is set, dashboard calls need the header too:
`-H "X-Admin-Token: <your-admin-token>"`.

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

Load test over real HTTP on the same sandbox, fresh SQLite database
in WAL mode, mock providers, rate limit disabled for the run
(`RATE_LIMIT_PER_MINUTE=0`), prompts cycling through a pool of 10 so
repeats hit the cache:

| Requests | Concurrency | Throughput | p50 | p95 | p99 | Errors | Cache hits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 200 | 10 | 168.5 req/s | 52.41 ms | 110.76 ms | 173.53 ms | 0% | 95% |

Reproduce with the gateway running, then
`python scripts/load_test.py --requests 200 --concurrency 10`.
Mock answers return instantly, so this measures gateway overhead,
caching, and request logging, not provider latency. SQLite runs in
WAL mode with a busy timeout; a busy production deploy belongs on
PostgreSQL.

## Tests

```powershell
cd backend
python -m pytest tests -q
cd ..\frontend
npm run build
```

## Security notes

- Project API keys are shown once at creation or rotation and stored
  only as hashes. Revoking or rotating a key stops the old one
  immediately. Treat a leaked key like a leaked password: rotate it.
- Set `ADMIN_TOKEN` on any deploy other people can reach. It guards
  the dashboard, project and key management, the request log, and
  evaluations. Chat endpoints always need a project API key, and
  budgets plus rate limits bound what a leaked key can spend.
- Provider keys (`GROQ_API_KEY`, `GEMINI_API_KEY`) belong only in
  your local `.env` or your host's secret settings. Never commit
  them, paste them into issues, or show them in screenshots. Use a
  separate key for this project so it can be revoked on its own.
- By default the request log stores full prompts and answers so the
  detail view can show them. Set `LOG_PROMPTS=0` to keep text out of
  the log, and protect database backups either way. Config export
  deliberately leaves out keys, tokens, and webhook URLs.
- Webhook URLs can carry secret tokens, so they are never written to
  the delivery log or config exports. Only point budget alerts at
  endpoints you control.
- Costs are estimates from stored prices, and budget enforcement
  works on those estimates. It is a guardrail, not a billing system;
  set hard spending limits with your providers too.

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
  estimate caveat above. Delivery is best-effort with no retries: a
  failed attempt is recorded in the delivery log and the threshold
  stays unmarked, so the next request that crosses it tries again,
  but nothing queues alerts while the gateway is down.
- Monthly budgets follow the UTC calendar month, and the alert flags
  re-arm lazily on the first request of the new month rather than on
  a timer. A project near a timezone boundary can see its budget
  reset in the middle of its local evening.
- The OpenAI-compatible endpoint covers chat completions only: no
  tools or embeddings, and `temperature` is accepted but ignored.
  Multi-turn messages are flattened into one prompt. Streaming frames
  the finished answer into chunks, so for real providers it does not
  improve time-to-first-token yet; true upstream streaming is future
  work.
- The admin token is a single shared secret, not user accounts. It is
  enough to keep a deployed dashboard private, but a team deployment
  would want real logins and per-user permissions. Leaving
  `ADMIN_TOKEN` unset means anyone who can reach the gateway can use
  the dashboard endpoints, which is fine on your own machine only.
- The circuit breaker and rate limiter keep state in memory per
  gateway process. A multi-instance deploy would move both to Redis,
  where the prompt cache already lives.
- Daily usage groups by UTC calendar day, so late-evening local
  traffic can land on the next day's bar.
- The near-duplicate cache can, by design, return the answer to a
  slightly different question. The 0.92 default only matches prompts
  that are nearly the same words, but numbers, names, or a flipped
  "not" can hide inside a high score. Keep the threshold high, audit
  the logged similarity hits, or set `SIMILARITY_CACHE_ENABLED=0` for
  traffic where a near answer is worse than a paid one. It is also
  in-memory per gateway process, so it starts empty on restart and is
  not shared between instances.
- By default full prompts and answers are stored in the request log so
  the detail view can show them. Treat the database as containing your
  users' text, and protect it (and the admin token) accordingly.
  `LOG_PROMPTS=0` keeps text out of the log, but it is not a full
  privacy mode: the exact-prompt cache holds answers (in Redis when
  configured), near-duplicate matching holds recent prompts in memory,
  and the prompt hash can still confirm a guessed prompt. Turn the
  caches off too if none of that is acceptable.
- Routing-rule edits are cached per gateway process. With several
  instances, an edit refreshes the instance that served it; the others
  pick it up on restart. The same in-memory caveat as the rate limiter
  and circuit breaker applies.
- Config import is deliberately narrow: it cannot create projects,
  keys, models, or providers, and it will not touch webhook URLs.
  Moving to a fresh gateway still means recreating projects and
  keys there, then importing routing and catalogue settings.
- Purging is permanent and also removes the purged rows from spend and
  savings totals, since those are computed from the log. Export a CSV
  first if the history matters.

## Licence and contributing

RouteWise is MIT licensed; see [LICENSE](LICENSE). To work on it,
see [CONTRIBUTING.md](CONTRIBUTING.md), and [CHANGELOG.md](CHANGELOG.md)
for what changed in each release.
