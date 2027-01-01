# Changelog

All releases so far landed on 1 January 2027, built and checked the
same day. Costs mentioned anywhere in this project are estimates
from stored prices, and mock mode is the default throughout.

## 1.0.0

The tidy-up release. The README gained an architecture diagram, a
plain-words explanation of how routing decides, a step-by-step
Render deploy guide, and security notes. This changelog, an MIT
licence, and a contributing guide joined the repo, and the whole
thing got a final verification sweep: fresh migrations, demo seed,
an evaluation run, the full test suite, and the frontend build.

## 0.9.0

Config export and import: routing settings, the model catalogue,
and project definitions as JSON, with keys, tokens, and webhook
URLs deliberately left out, validated as a whole before anything
changes. The dashboard also gained per-model input/output token
totals beside the model mix.

## 0.8.0

Budget alert deliveries are now logged and viewable, filterable by
project, with the receiver's status code or the error recorded and
webhook URLs kept out of the log. Rate limits became per-project:
a project can carry its own limit, or none, instead of only the
global default.

## 0.7.0

Dependency-free Python and JavaScript client examples, monthly
budgets that follow the UTC calendar month and re-arm their alerts,
and a standard-library load test that reports latency percentiles,
error rate, and cache hit rate against a running gateway.

## 0.6.0

Prompt-log privacy with `LOG_PROMPTS=0`, a retention purge for old
request rows, an editable routing rules panel backed by the
database, and evaluation history with quality charts across runs.

## 0.5.0

A near-duplicate cache using local TF-IDF similarity, a model
catalogue you can reprice or disable from the dashboard, a request
detail view with the full fallback chain, and a readiness check
that reports database, cache, and circuit state.

## 0.4.0

Streaming replies over Server-Sent Events in the OpenAI chunk shape,
an optional admin token guarding the dashboard endpoints, daily
usage aggregation with a bar chart, and a provider circuit breaker
that skips a failing provider and trials it again after a cooldown.

## 0.3.0

An OpenAI-compatible chat completions endpoint, so existing tools
can point at RouteWise unchanged. Key management joined it: list
keys masked, revoke, and rotate with the old key stopping at once.
The request log became exportable as CSV, and real provider calls
gained timeouts with one retry on transient failures.

## 0.2.0

Evaluations end to end: fifty fixed prompts run routed and
premium-only, comparing quality against estimated cost, in the
dashboard and through the API. Per-API-key rate limiting, an
optional cheap/strong tier override per request, and budget alert
webhooks at 80% and 100% of a project's budget.

## 0.1.0

The first release. A FastAPI gateway with projects, hashed API keys,
and budget caps; transparent routing rules that send simple work to
a cheap model and hard work to a strong one, logging the reason
every time; provider fallback; an exact-prompt cache; and a black
React TypeScript dashboard showing estimated savings, latency,
model mix, budget usage, and a searchable request explorer.
PostgreSQL and Redis in Docker Compose, SQLite fallback locally,
mock providers by default so it runs with no keys at all.
