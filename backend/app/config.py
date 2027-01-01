import os


def _normalise_database_url(url):
    # Hosts like Render hand out postgres:// or postgresql:// URLs;
    # SQLAlchemy with the psycopg driver needs the explicit dialect.
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Settings:
    database_url = _normalise_database_url(
        os.getenv("DATABASE_URL", "sqlite:///./routewise.db"))
    redis_url = os.getenv("REDIS_URL", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")
    # Mock providers are the default. Real provider calls happen only when
    # ROUTEWISE_MOCK=0 AND the matching provider key is present in the env.
    mock_mode = os.getenv("ROUTEWISE_MOCK", "1") != "0"
    max_prompt_chars = int(os.getenv("MAX_PROMPT_CHARS", "8000"))
    max_output_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "1024"))
    # Evals run inline in the gateway by default so a local mock run works
    # end to end with no extra service. Set EVAL_INLINE=0 when the separate
    # worker service is running; it polls for queued eval runs instead.
    eval_inline = os.getenv("EVAL_INLINE", "1") != "0"
    # Per-API-key chat rate limit, requests per rolling minute.
    # Set RATE_LIMIT_PER_MINUTE=0 to disable.
    rate_limit_per_minute = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
    # Real-provider calls: per-attempt timeout and one retry after a
    # short backoff on timeouts, network errors, 429s, and 5xx replies.
    provider_timeout_seconds = float(os.getenv("PROVIDER_TIMEOUT_SECONDS", "30"))
    provider_retry_backoff_seconds = float(
        os.getenv("PROVIDER_RETRY_BACKOFF_SECONDS", "0.5"))
    # Optional admin token. When ADMIN_TOKEN is set, dashboard, project,
    # key-management, request-log, and eval endpoints require it in the
    # X-Admin-Token header (or as a Bearer token). Chat endpoints keep
    # using per-project API keys either way. Unset keeps the open local
    # behaviour.
    admin_token = os.getenv("ADMIN_TOKEN", "")
    # Provider circuit breaker: skip a provider after this many
    # consecutive failures, for the cooldown window, then trial it again.
    # Set CIRCUIT_FAILURE_THRESHOLD=0 to disable.
    circuit_failure_threshold = int(os.getenv("CIRCUIT_FAILURE_THRESHOLD", "3"))
    circuit_cooldown_seconds = float(os.getenv("CIRCUIT_COOLDOWN_SECONDS", "60"))
    # Near-duplicate cache: serve a stored answer when a new prompt is
    # similar enough to a recent one from the same project and tier.
    # The default threshold is deliberately conservative; lower it only
    # if near-duplicate answers are acceptable for your traffic.
    # Set SIMILARITY_CACHE_ENABLED=0 to turn it off entirely.
    similarity_cache_enabled = os.getenv("SIMILARITY_CACHE_ENABLED", "1") != "0"
    similarity_cache_threshold = float(
        os.getenv("SIMILARITY_CACHE_THRESHOLD", "0.92"))
    similarity_cache_max_entries = int(
        os.getenv("SIMILARITY_CACHE_MAX_ENTRIES", "500"))
    # Prompt/answer logging. Default keeps full text in the request log
    # for the detail view. LOG_PROMPTS=0 stores NULL prompt/answer and a
    # short-hash preview instead; caches still hold answers (and, for
    # near-duplicate matching, prompts) in memory or Redis.
    log_prompts = os.getenv("LOG_PROMPTS", "1").strip().lower() not in (
        "0", "false", "no", "off")
    cors_origins = [origin.strip() for origin in
                    os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
                    if origin.strip()]


settings = Settings()
