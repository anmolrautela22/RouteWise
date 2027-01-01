"""Provider calls. Mock mode is the default and is deterministic.

Real Groq/Gemini calls happen only when ROUTEWISE_MOCK=0 and the matching
key is present in the environment. Keys are never read from files or code.
"""
import hashlib
import time

import httpx

from .config import settings
from .routing import estimate_tokens


class ProviderError(Exception):
    pass


def _mock_answer(model_name, prompt):
    digest = hashlib.sha256(prompt.encode()).hexdigest()[:8]
    snippet = " ".join(prompt.split())[:80]
    return (f"[mock:{model_name}] Deterministic mock answer ({digest}) "
            f"for: {snippet}")


def _post_json(provider_name, url, headers, payload):
    """POST with a timeout and one retry after a short backoff.

    Retries only failures that can plausibly succeed a moment later:
    timeouts, network errors, rate limits (429), and provider 5xx.
    A 4xx such as a bad request or bad key fails immediately.
    """
    last_error = None
    for try_number in range(2):
        if try_number:
            time.sleep(settings.provider_retry_backoff_seconds)
        try:
            response = httpx.post(url, headers=headers, json=payload,
                                  timeout=settings.provider_timeout_seconds)
        except httpx.TimeoutException:
            last_error = ProviderError(
                f"{provider_name} timed out after "
                f"{settings.provider_timeout_seconds:g}s")
            continue
        except httpx.TransportError as exc:
            last_error = ProviderError(f"{provider_name} network error: {exc}")
            continue
        if response.status_code == 200:
            return response
        last_error = ProviderError(f"{provider_name} returned {response.status_code}")
        if response.status_code != 429 and response.status_code < 500:
            break
    raise last_error


def call_model(provider_name, model_name, prompt, max_tokens, attempt=0):
    """Return (answer_text, input_tokens, output_tokens)."""
    # Test hook: [[fail-primary]] makes the first attempt fail so the
    # fallback path can be exercised deterministically in mock mode.
    if attempt == 0 and "[[fail-primary]]" in prompt:
        raise ProviderError(f"{provider_name} forced failure (test hook)")

    if settings.mock_mode:
        answer = _mock_answer(model_name, prompt)
        return answer, estimate_tokens(prompt), estimate_tokens(answer)

    if provider_name == "groq":
        if not settings.groq_api_key:
            raise ProviderError("GROQ_API_KEY is not set")
        response = _post_json(
            "groq", "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            payload={"model": model_name, "max_tokens": max_tokens,
                     "messages": [{"role": "user", "content": prompt}]})
        data = response.json()
        usage = data.get("usage", {})
        return (data["choices"][0]["message"]["content"],
                usage.get("prompt_tokens", estimate_tokens(prompt)),
                usage.get("completion_tokens", 0))

    if provider_name == "gemini":
        if not settings.gemini_api_key:
            raise ProviderError("GEMINI_API_KEY is not set")
        response = _post_json(
            "gemini",
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
            headers={"x-goog-api-key": settings.gemini_api_key},
            payload={"contents": [{"parts": [{"text": prompt}]}],
                     "generationConfig": {"maxOutputTokens": max_tokens}})
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        return (text, usage.get("promptTokenCount", estimate_tokens(prompt)),
                usage.get("candidatesTokenCount", estimate_tokens(text)))

    raise ProviderError(f"unknown provider {provider_name}")
